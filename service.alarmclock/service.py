"""Background service entry point: builds the alarm engine and runs the one-second loop."""
from __future__ import annotations

import errno
import json
import os
import secrets
import socket
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional, Tuple

try:
    from typing import Protocol
except ImportError:  # Python 3.7
    Protocol = object  # type: ignore

import xbmc
import xbmcaddon
import xbmcvfs

from resources.lib import calendar_cache, config, ipc, log
from resources.lib.api import ApiDeps, register_routes
from resources.lib.api_uploads import register_upload_routes
from resources.lib.aod.auto_open import AutoOpener, RingingOpener
from resources.lib.aod.music_settings import MusicSettingsReader
from resources.lib.claude_poller import ClaudePoller
from resources.lib.config import ConfigStore
from resources.lib.engine import AlarmEngine, UiPort
from resources.lib.httpcore import MAX_EXTRA_HOSTS, Router, parse_host_list
from resources.lib.ical_poller import CalendarPoller
from resources.lib.kodi_ui import KodiAodPort, KodiUi
from resources.lib.media import Media
from resources.lib.playback import Playback
from resources.lib.server import ApiServer
from resources.lib.sounds import Sounds

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SOUND_PATH = os.path.join(ADDON_DIR, "resources", "sounds", "default_alarm.wav")
WEB_ROOT = os.path.join(ADDON_DIR, "resources", "web")
BUILTIN_ROOT = os.path.join(ADDON_DIR, "resources", "media")

WEB_HOST = "0.0.0.0"          # all interfaces; the server drops every non-LAN client at accept time, without a reply
DEFAULT_WEB_PORT = 8099
MIN_WEB_PORT, MAX_WEB_PORT = 1024, 65535
WEB_BODY_DEADLINE = 300       # seconds: a 20 MB sound over wifi (see api_uploads); the core default is 60
SHORT_PASSWORD = 8
PASSWORD_NOTICE = "Web UI password created. See add-on settings."   # short: Kodi toasts scroll past ~45 characters
SHORT_PASSWORD_NOTICE = "Web UI password is short: use 8+ characters"   # never the password itself
STOP_TIMEOUT = 2.0            # longest the service waits for a web server to stop
PASSWORD_KEY, ENABLED_KEY, PORT_KEY = "web_ui_password", "web_ui_enabled", "web_ui_port"
ALLOWED_HOSTS_KEY = "web_ui_allowed_hosts"


class FileTickStore:
    """LastTickStore backed by state.json: `{"last_tick": ISO local time, "ring": {...}}` (the ring record only while
    an alarm rings or is snoozed, see AlarmEngine._ring_record). Every write carries both, so the one-minute tick write
    never drops the ring record. No method ever raises."""

    def __init__(self, path: str):
        self._path = path
        self._lock = threading.Lock()
        self._primed = False
        self._last_tick: Optional[str] = None
        self._ring: Optional[dict] = None

    def _read(self) -> dict:
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # missing, unreadable or bad JSON
            return {}
        return data if isinstance(data, dict) else {}

    def _prime(self) -> None:
        """Adopt what the file holds before the first write, so a write of one part keeps the other (lock held)."""
        if self._primed:
            return
        self._primed = True
        data = self._read()
        last_tick, ring = data.get("last_tick"), data.get("ring")
        self._last_tick = last_tick if isinstance(last_tick, str) else None
        self._ring = ring if isinstance(ring, dict) else None

    def _write(self) -> None:
        payload: dict = {}
        if self._last_tick is not None:
            payload["last_tick"] = self._last_tick
        if self._ring is not None:
            payload["ring"] = self._ring
        try:
            config.atomic_write_json(self._path, payload)
        except Exception as exc:
            log.warning("cannot save the state to %s: %r", self._path, exc)

    def load(self) -> Optional[datetime]:
        try:
            when = datetime.fromisoformat(self._read()["last_tick"])
        except Exception:  # missing, unreadable, bad JSON, wrong shape or bad timestamp
            return None
        return when if when.tzinfo is None else None  # the engine compares against naive local time

    def save(self, when: datetime) -> None:
        with self._lock:
            self._prime()
            self._last_tick = when.isoformat()
            self._write()

    def load_ring(self) -> Optional[dict]:
        """The ring record in the file, as stored (the engine validates it); None when there is none."""
        ring = self._read().get("ring")
        return ring if isinstance(ring, dict) else None

    def save_ring(self, record: Optional[dict]) -> None:
        with self._lock:
            self._prime()
            self._ring = record if isinstance(record, dict) else None
            self._write()


@dataclass
class Services:
    store: ConfigStore
    sounds: Sounds
    engine: AlarmEngine
    playback: Playback
    ui: Optional[UiPort] = None
    notified_error: Optional[str] = field(default=None, repr=False)  # the last config problem shown
    auto_opener: Optional[AutoOpener] = None
    ringing_opener: Optional[RingingOpener] = None
    media: Optional[Media] = None    # uploaded images; the one Media object the web server serves and stores through
    calendar: Optional[CalendarPoller] = None    # the iCal feed poller (its own thread, started by run())
    calendar_revision: int = field(default=-1, repr=False)   # the config revision the poller was last told about
    claude: Optional[ClaudePoller] = None        # the Claude status poller (its own thread, started by run())
    claude_revision: int = field(default=-1, repr=False)     # the config revision that poller was last told about

    def _notify(self, message: str) -> None:
        try:
            if self.ui is not None:
                self.ui.notify(message)
        except Exception:
            log.error("cannot show the notice %r: %s", message, traceback.format_exc())

    def _notice_config_problem(self) -> None:
        """Tell the user once per distinct problem; a good file adopted later re-arms the notice."""
        try:
            error = self.store.last_error
            if error is None:
                self.notified_error = None
            elif error != self.notified_error:
                self.notified_error = error
                self._notify("config.json changed but is invalid: keeping the last good settings")
        except Exception:
            log.error("config notice failed: %s", traceback.format_exc())

    def poll(self) -> None:
        """Once per second: pick up hand edits of config.json, then tick the engine.

        The two steps are independent so a failing reload can never stop alarms from ticking. They are
        never nested: the engine calls into the store while holding its own lock (order engine -> store),
        so the store lock must never be held while the engine runs.
        """
        try:
            if self.store.reload_if_changed():
                log.info("config reloaded: %d alarms", len(self.store.get()["alarms"]))
        except Exception:
            log.error("config reload failed: %s", traceback.format_exc())
        self._notice_config_problem()
        self._calendar_tick()
        self._claude_tick()
        try:
            self.engine.tick()
        except Exception:
            log.error("engine tick failed: %s", traceback.format_exc())
        if self.auto_opener is not None:
            try:
                self.auto_opener.tick()
            except Exception:
                log.error("auto-open tick failed: %s", traceback.format_exc())
        if self.ringing_opener is not None:
            try:
                self.ringing_opener.tick()
            except Exception:
                log.error("ringing-open tick failed: %s", traceback.format_exc())

    def _calendar_tick(self) -> None:
        """Tell the calendar poller when the config changed (an integer compare; the poller does the work on its own
        thread). Never raises, never blocks."""
        try:
            if self.calendar is not None and self.store.revision != self.calendar_revision:
                self.calendar_revision = self.store.revision
                self.calendar.config_changed()
        except Exception:
            log.error("calendar config notice failed: %s", traceback.format_exc())


    def _claude_tick(self) -> None:
        """Tell the Claude status poller when the config changed (an integer compare; the poller reads the new section on its
        own thread). Never raises, never blocks."""
        try:
            if self.claude is not None and self.store.revision != self.claude_revision:
                self.claude_revision = self.store.revision
                self.claude.config_changed()
        except Exception:
            log.error("claude config notice failed: %s", traceback.format_exc())


def read_auto_open_minutes() -> int:
    """The auto-open setting, read through a fresh Addon object (a long-lived one may cache)."""
    return xbmcaddon.Addon().getSettingInt("auto_open_idle_minutes")


def build(data_dir: str, kodi_port=None, now: Optional[Callable[[], datetime]] = None,
          ui: Optional[UiPort] = None, auto_opener: Optional[AutoOpener] = None,
          ringing_opener: Optional[RingingOpener] = None,
          mono: Optional[Callable[[], float]] = None) -> Services:
    wall_injected = now is not None          # a test's fake wall clock: the steady clock is derived from it
    if now is None:
        now = datetime.now
    store = ConfigStore(os.path.join(data_dir, "config.json"))
    store.load()
    ui = ui if ui is not None else KodiUi()
    sounds = Sounds(data_dir, DEFAULT_SOUND_PATH)
    playback = Playback(kodi_port)

    def disable_one_shot(alarm_id: str) -> None:
        def mutator(cfg: dict) -> None:
            for alarm in cfg["alarms"]:
                if alarm.get("id") == alarm_id:
                    alarm["enabled"] = False

        try:
            store.update(mutator)
        except Exception:
            log.error("cannot disable the finished one-shot alarm %s: %s", alarm_id,
                      traceback.format_exc())

    engine = AlarmEngine(
        get_config=store.get,
        playback=playback,
        ui=ui,
        resolve_sound=sounds.resolve,
        default_sound_path=DEFAULT_SOUND_PATH,
        last_tick_store=FileTickStore(os.path.join(data_dir, "state.json")),
        on_one_shot_done=disable_one_shot,
        now=now,
        # snooze and auto-stop run on the steady clock; a test that injects the wall clock gets one derived from it
        mono=mono if mono is not None else (time.monotonic if not wall_injected else None),
    )
    if auto_opener is None:
        auto_opener = AutoOpener(
            read_setting=read_auto_open_minutes, idle_seconds=xbmc.getGlobalIdleTime,
            is_playing=playback.is_playing, window_open=ipc.is_aod_open,
            open_window=lambda: ipc.open_aod(auto=True), now=now,
            read_music=MusicSettingsReader().read, playing_kind=playback.playing_kind)
    if ringing_opener is None:
        ringing_opener = RingingOpener(
            read_ringing=ipc.read_ringing, window_open=ipc.is_aod_open,
            open_window=lambda: ipc.open_aod(auto=True), now=now)
    media = Media(data_dir)
    for blobs in (sounds.list, media.list):  # first index load: removes leftover temp files and orphans
        try:
            blobs()
        except Exception:
            log.error("cannot load an upload store at start: %s", traceback.format_exc())
    calendar = CalendarPoller(lambda: store.get()["aod"]["calendar"]["feeds"], calendar_cache.cache_path(data_dir),
                              publish=ipc.publish_calendar_polled)
    # polls the bridge only while an AOD window is up and beating; publishes the summary the TV shows (never the token)
    claude = ClaudePoller(lambda: store.get()["claude_bridge"], ipc.is_aod_window_alive, ipc.publish_claude_status)
    services = Services(store=store, sounds=sounds, engine=engine, playback=playback, ui=ui,
                        auto_opener=auto_opener, ringing_opener=ringing_opener, media=media, calendar=calendar,
                        claude=claude)
    if store.last_error is not None:  # the file was already invalid at startup
        services.notified_error = store.last_error
        services._notify("config.json is invalid: using the last saved copy" if store.using_last_good
                         else "config.json is invalid: no alarms are active")
    return services


# --- web server: settings, generated password, lifecycle ------------------------------------------------------
#
# Alarms come first. Nothing below is called from `Services.poll()`; the server runs on its own daemon threads,
# `start_web` and `WebController` never raise, and a settings-change restart runs on a worker thread so the
# one-second loop is never held up by binding or stopping a socket. The password is never logged, never put in an
# exception message and never shown in a notification.

class SettingsPort(Protocol):
    """The add-on settings the web server needs. `default` is what a missing, empty or garbage value reads as."""

    def get_bool(self, key: str, default: bool = False) -> bool: ...

    def get_int(self, key: str, default: int = 0) -> int: ...

    def get_str(self, key: str, default: str = "") -> str: ...

    def set_str(self, key: str, value: str) -> None: ...

    def set_bool(self, key: str, value: bool) -> None: ...


class KodiSettings:
    """SettingsPort over `xbmcaddon.Addon()`. Every call makes a fresh Addon: a long-lived one caches its values."""

    @staticmethod
    def _raw(key: str) -> Optional[str]:
        try:
            return xbmcaddon.Addon().getSetting(key)
        except Exception as exc:
            log.error("cannot read the setting %s: %r", key, exc)
            return None

    def get_bool(self, key: str, default: bool = False) -> bool:
        raw = self._raw(key)
        text = raw.strip().lower() if isinstance(raw, str) else ""
        return True if text == "true" else False if text == "false" else default

    def get_int(self, key: str, default: int = 0) -> int:
        raw = self._raw(key)
        try:
            return int(raw.strip()) if isinstance(raw, str) else default
        except ValueError:
            return default

    def get_str(self, key: str, default: str = "") -> str:
        raw = self._raw(key)
        return raw if isinstance(raw, str) and raw != "" else default

    def set_str(self, key: str, value: str) -> None:
        try:
            stored = xbmcaddon.Addon().setSettingString(key, value)
        except Exception:
            stored = False
        if not stored:
            raise RuntimeError("cannot store the setting %s" % key)  # never the value, never the cause

    def set_bool(self, key: str, value: bool) -> None:
        try:
            stored = xbmcaddon.Addon().setSettingBool(key, bool(value))
        except Exception:
            stored = False
        if not stored:
            raise RuntimeError("cannot store the setting %s" % key)


def _safe_notify(notify: Optional[Callable[[str], None]], message: str) -> None:
    if notify is None:
        return
    try:
        notify(message)
    except Exception:
        log.error("cannot show the notice %r: %s", message, traceback.format_exc())


def _clean_password(raw: Optional[str]) -> str:
    """The password as the server will use it: surrounding whitespace removed (the server strips the Bearer token,
    so a stored "abc " could never authenticate). Empty means blank: a new one is generated."""
    return raw.strip() if isinstance(raw, str) else ""


def ensure_password(settings: SettingsPort, notify: Optional[Callable[[str], None]] = None) -> str:
    """The web UI password: the stored one, or a new random one stored first and announced once.

    The notification says where to read the password, never the password itself (it is shown on the TV).
    Raises RuntimeError (without the value) when a generated password could not be stored: nobody could ever
    read it, so the server must not run with it.
    """
    current = _clean_password(settings.get_str(PASSWORD_KEY))
    if current:
        if len(current) < SHORT_PASSWORD:
            log.warning("the web UI password is shorter than %d characters: consider a longer one", SHORT_PASSWORD)
            _safe_notify(notify, SHORT_PASSWORD_NOTICE)
        return current
    fresh = secrets.token_urlsafe(12)
    try:
        settings.set_str(PASSWORD_KEY, fresh)
        stored = _clean_password(settings.get_str(PASSWORD_KEY)) == fresh
    except Exception:
        stored = False
    if not stored:
        raise RuntimeError("cannot store the generated web UI password") from None
    log.info("generated a web UI password; it is shown in the add-on settings")
    _safe_notify(notify, PASSWORD_NOTICE)
    return fresh


def _port_valid(port: int) -> bool:
    return MIN_WEB_PORT <= port <= MAX_WEB_PORT


def _lan_ip() -> Optional[str]:
    """This device's LAN address, or None. A UDP connect only picks a route; nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            ip = probe.getsockname()[0]
        return ip if ip and not ip.startswith(("0.", "127.")) else None
    except Exception:
        return None


def api_deps(services: Services, settings: SettingsPort) -> ApiDeps:
    """What the web API may use. Its player access is a read-only `PlaybackReader`, never the `Playback` that
    owns take_over, restore and stop_alarm_sound."""
    return ApiDeps(store=services.store, engine=services.engine, aod=KodiAodPort(),
                   reader=services.playback.reader(), settings=settings, calendar=services.calendar,
                   claude=services.claude)


def _start_web(services: Services, settings: SettingsPort,
               notify: Callable[[str], None]) -> Tuple[Optional[ApiServer], Optional[tuple]]:
    """Start the web server; returns (server or None, the settings it was started with). Never raises.

    The second value is what a later settings change is compared against: None when the settings could not even
    be read (any change then retries), `(False,)` when disabled, else `(True, configured port, password)`.
    """
    used = None
    try:
        if not settings.get_bool(ENABLED_KEY, True):
            log.info("the web UI is disabled in the add-on settings")
            return None, (False,)
        port = configured_port = settings.get_int(PORT_KEY, DEFAULT_WEB_PORT)
        if not _port_valid(port):
            log.warning("web UI port %d is outside %d-%d: using %d", port, MIN_WEB_PORT, MAX_WEB_PORT,
                        DEFAULT_WEB_PORT)
            _safe_notify(notify, "Alarm Clock web UI port %d is not allowed (use %d-%d): using %d"
                         % (port, MIN_WEB_PORT, MAX_WEB_PORT, DEFAULT_WEB_PORT))
            port = DEFAULT_WEB_PORT
        password = ensure_password(settings, notify)
        used = (True, configured_port, password)
        if services.sounds is None or services.media is None:
            raise RuntimeError("the sound and media stores are missing")
        router = Router()
        register_routes(router, api_deps(services, settings))
        register_upload_routes(router, services.sounds, services.media)
        server = ApiServer(host=WEB_HOST, port=port, password=password, web_root=WEB_ROOT,
                           builtin_root=BUILTIN_ROOT, router=router, body_deadline=WEB_BODY_DEADLINE,
                           allowed_hosts=lambda: parse_host_list(settings.get_str(ALLOWED_HOSTS_KEY), MAX_EXTRA_HOSTS + 1))
        try:
            server.start()
        except OSError as exc:
            log.error("the web UI cannot listen on port %d: %s", port, exc)
            if exc.errno == errno.EADDRINUSE:
                _safe_notify(notify, "Alarm Clock web UI could not start: port %d is in use" % port)
            else:
                _safe_notify(notify, "Alarm Clock web UI could not start on port %d (see the Kodi log)" % port)
            return None, used
        ip = _lan_ip()
        if ip:
            log.info("web UI listening: http://%s:%d/", ip, port)
        else:
            log.info("web UI listening on port %d", port)
        return server, used
    except Exception:
        log.error("the web UI failed to start: %s", traceback.format_exc())
        _safe_notify(notify, "Alarm Clock web UI could not start (see the Kodi log)")
        return None, used


def start_web(services: Services, settings: SettingsPort, notify: Callable[[str], None]) -> Optional[ApiServer]:
    """Start the web server from the current settings; None when disabled or it cannot start. Never raises."""
    return _start_web(services, settings, notify)[0]


class WebController:
    """Owns the web server for the life of the service and restarts it when its settings change.

    `on_settings_changed()` only marks work and starts a worker thread (the Kodi Monitor calls it on the service
    thread, which is also the alarm loop); the worker stops the old server before the new one binds. Neither
    `start`, `stop` nor `on_settings_changed` ever raises, and stopping waits at most `stop_timeout` per server.
    """

    def __init__(self, services: Services, settings: SettingsPort, notify: Callable[[str], None],
                 stop_timeout: float = STOP_TIMEOUT):
        self._services = services
        self._settings = settings
        self._notify = notify
        self._stop_timeout = stop_timeout
        self._state = threading.Lock()   # guards the fields below
        self._ops = threading.Lock()     # one start/stop/restart of the server at a time
        self._server: Optional[ApiServer] = None
        self._used: Optional[tuple] = None
        self._closed = False
        self._busy = False               # a restart worker is running
        self._dirty = False              # settings changed since the worker last looked
        self._thread: Optional[threading.Thread] = None
        self._seen: set = set()          # problems announced or suppressed during the current attempt
        self._prev: set = set()          # problems of the previous attempt: an identical one is not announced again

    @property
    def server(self) -> Optional[ApiServer]:
        return self._server

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def start(self) -> None:
        try:
            with self._ops:
                with self._state:
                    if self._closed or self._server is not None:
                        return
                self._bring_up()
        except Exception:
            log.error("the web UI failed to start: %s", traceback.format_exc())

    def stop(self) -> None:
        try:
            with self._state:
                self._closed = True
                server, self._server = self._server, None
            if server is not None:
                self._halt(server)
            with self._state:
                worker = self._thread
            if worker is not None and worker is not threading.current_thread():
                worker.join(self._stop_timeout)
        except Exception:
            log.error("the web UI failed to stop: %s", traceback.format_exc())

    def start_async(self) -> None:
        """Start the server on the worker thread: binding must never delay the alarm loop (a bind can block, for
        example on a slow name lookup). Returns at once; `stop()` still halts whatever the start brings up."""
        with self._state:
            if self._closed or self._server is not None:
                return
            self._used = None               # nothing is running: the worker brings it up from the settings
        self._schedule("start")

    def on_settings_changed(self) -> None:
        with self._state:
            if self._closed:
                return
        self._schedule("restart")

    def _schedule(self, what: str) -> None:
        """Flag work for the worker and start it if it is not running. Never raises."""
        try:
            with self._state:
                if self._closed:
                    return
                self._dirty = True
                if self._busy:
                    return                  # the running worker looks again before it exits
                self._busy = True
                try:
                    # created and started under the lock: stop() and wait_idle() never see an unstarted thread
                    self._thread = threading.Thread(target=self._work, name="alarmclock-web-" + what, daemon=True)
                    self._thread.start()
                except BaseException:
                    self._busy = False
                    raise
        except Exception:
            log.error("cannot schedule the web UI %s: %s", what, traceback.format_exc())

    def wait_idle(self, timeout: float) -> bool:
        """Wait until no restart is running (tests, shutdown)."""
        end = time.monotonic() + timeout
        while True:
            with self._state:
                thread = self._thread
            if thread is None or not thread.is_alive():
                return True
            remaining = end - time.monotonic()
            if remaining <= 0:
                return False
            thread.join(remaining)

    # -- internals ---------------------------------------------------------------------------------------------

    def _bring_up(self) -> None:
        """Start from the current settings (holding `_ops`). A server that finishes starting after stop() is stopped."""
        with self._state:
            if self._closed:
                return
        self._begin_attempt()
        try:
            server, used = _start_web(self._services, self._settings, self._announce)
        finally:
            self._end_attempt()
        with self._state:
            closed = self._closed
            if not closed:
                self._server, self._used = server, used
        if closed and server is not None:
            self._halt(server)

    def _begin_attempt(self) -> None:
        with self._state:
            self._seen = set()

    def _end_attempt(self) -> None:
        with self._state:
            self._prev = self._seen

    def _announce(self, message: str) -> None:
        """Notify, except for a problem the previous attempt already announced (a still-busy or still-invalid
        port). A problem that does not recur drops out of the memory, so it is announced again if it returns."""
        with self._state:
            self._seen.add(message)
            repeated = message in self._prev and message != PASSWORD_NOTICE   # a new password is news every time
        if not repeated:
            _safe_notify(self._notify, message)

    def _halt(self, server: ApiServer) -> None:
        """Stop a server on a helper thread and wait at most `stop_timeout`; never raises."""

        def stop_it() -> None:
            try:
                server.stop()
            except Exception:
                log.error("the web server failed to stop: %s", traceback.format_exc())

        helper = threading.Thread(target=stop_it, name="alarmclock-web-stop", daemon=True)
        helper.start()
        helper.join(self._stop_timeout)
        if helper.is_alive():
            log.warning("the web server did not stop within %.1f seconds: carrying on", self._stop_timeout)

    def _current(self) -> tuple:
        """The settings as `_start_web` would use them, without side effects."""
        if not self._settings.get_bool(ENABLED_KEY, True):
            return (False,)
        port = self._settings.get_int(PORT_KEY, DEFAULT_WEB_PORT)
        return (True, port, _clean_password(self._settings.get_str(PASSWORD_KEY)))

    def _work(self) -> None:
        while True:
            with self._state:
                self._dirty = False
            try:
                with self._ops:
                    self._apply_changes()
            except Exception:
                log.error("the web UI restart failed: %s", traceback.format_exc())
                with self._state:
                    self._used = None        # unknown state: the next change tries again
                self._begin_attempt()
                self._announce("Alarm Clock web UI could not restart (see the Kodi log)")
                self._end_attempt()
            with self._state:
                if self._closed or not self._dirty:
                    self._busy = False
                    return

    def _apply_changes(self) -> None:
        current = self._current()
        with self._state:
            if self._closed or current == self._used:
                return
            old, self._server = self._server, None
        if old is not None:
            log.info("web UI settings changed: restarting")
            self._halt(old)                  # the old server releases the port before the new one binds
        self._bring_up()


STALE_DISMISS_SECONDS = 1.0   # an ipc dismiss this soon after an ipc snooze is a key-repeat or a second press


class StaleDismissGuard:
    """Remembers when an ipc snooze was handled, so the dismiss that the same key press (or its repeat) sends right
    behind it does not cancel the alarm that was just snoozed. Only the AOD window's ipc commands go through it; the
    web UI's `POST /api/alarm/dismiss` is a deliberate Cancel and always acts."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, window: float = STALE_DISMISS_SECONDS) -> None:
        self._clock = clock
        self._window = window
        self._snoozed_at: Optional[float] = None

    def snoozed(self) -> None:
        self._snoozed_at = self._clock()

    def is_stale_dismiss(self) -> bool:
        at = self._snoozed_at
        return at is not None and 0 <= self._clock() - at < self._window


def handle_notification(engine, sender: str, method: str, data, guard: Optional[StaleDismissGuard] = None) -> None:
    """Map an ipc command notification to the engine; never raises. With a `guard`, a dismiss that arrives within
    STALE_DISMISS_SECONDS after a snooze was handled is ignored (logged at INFO)."""
    try:
        parsed = ipc.parse_notification(sender, method, data)
        if parsed is None:
            return
        kind, payload = parsed
        cmd = payload.get("cmd") if kind == "command" else None
        if cmd == "snooze":
            if engine.snooze() and guard is not None:
                guard.snoozed()
        elif cmd == "dismiss":
            if guard is not None and guard.is_stale_dismiss():
                log.info("ignoring a dismiss command that arrived right after a snooze")
            else:
                engine.dismiss()
        else:
            log.debug("ignoring notification %s %s", kind, payload)
    except Exception as exc:
        log.error("notification handler failed: %r", exc)


class AlarmMonitor(xbmc.Monitor):
    def __init__(self, engine, on_settings_changed: Optional[Callable[[], None]] = None,
                 guard: Optional[StaleDismissGuard] = None):
        super().__init__()
        self._engine = engine
        self._guard = guard if guard is not None else StaleDismissGuard()
        self._on_settings_changed = on_settings_changed

    def onNotification(self, sender, method, data):
        handle_notification(self._engine, sender, method, data, self._guard)

    def onSettingsChanged(self):
        if self._on_settings_changed is None:
            return
        try:
            self._on_settings_changed()
        except Exception:
            log.error("settings change handler failed: %s", traceback.format_exc())


def run() -> None:
    web = None
    services = None
    try:
        data_dir = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("profile"))
        os.makedirs(data_dir, exist_ok=True)
        services = build(data_dir)
        # Clear what a killed AOD script or a previous service run left behind: a stale ringing property
        # would show a ringing UI that sends dismiss to an idle engine.
        # The aod_open flag is cleared only when no window is really up: after an upgrade or a service restart the
        # window of the previous run can still be on screen, and clearing the flag under it lets the auto-opener stack a
        # second window on top (seen on the device). A window beats every second (ipc.is_aod_window_alive); one that does
        # not (killed script, or a window of a version before the heartbeat) leaves a stale flag that is cleared as before.
        stale = [("ringing property", lambda: ipc.publish_ringing(None)),
                 ("snooze property", lambda: ipc.publish_snooze(None)),
                 ("calendar polled property", ipc.clear_calendar_polled),
                 ("claude status property", ipc.clear_claude_status)]
        try:
            window_up = ipc.is_aod_window_alive()
        except Exception:
            window_up = False
        if window_up:
            log.info("an AOD window is on screen: keeping the aod_open flag")
        else:
            stale.insert(0, ("aod_open flag", lambda: ipc.publish_aod_open(False)))
        for what, clear in stale:
            try:
                clear()
            except Exception:
                log.error("cannot clear a stale %s: %s", what, traceback.format_exc())
        # after the clearing above: a recovered snooze publishes its own property
        recover = getattr(services.engine, "recover", None)
        if recover is not None:
            recover()
        web = WebController(services, KodiSettings(), lambda message: services._notify(message))
        web.start_async()                        # off this thread: binding must never delay the first poll
        calendar = getattr(services, "calendar", None)
        if calendar is not None:
            calendar.start()                     # its own thread; never raises
        claude = getattr(services, "claude", None)
        if claude is not None:
            claude.start()                       # its own thread; never raises; polls only while the display is open
        monitor = AlarmMonitor(services.engine, web.on_settings_changed)
        log.info("service started with %d alarms", len(services.store.get()["alarms"]))
        while not monitor.waitForAbort(1):
            services.poll()
    except Exception:
        log.error("service failed: %s", traceback.format_exc())
        raise
    finally:
        # first: a ringing alarm must not keep playing at its volume after the service is gone (never raises, bounded)
        shutdown = getattr(getattr(services, "engine", None), "shutdown", None)
        if shutdown is not None:
            try:
                shutdown()
            except Exception:
                log.error("cannot shut the alarm engine down: %s", traceback.format_exc())
        calendar = getattr(services, "calendar", None)
        if calendar is not None:
            try:
                calendar.stop()                  # bounded; running fetches are told to give up
            except Exception:
                log.error("cannot stop the calendar poller: %s", traceback.format_exc())
        claude = getattr(services, "claude", None)
        if claude is not None:
            try:
                claude.stop()                    # bounded; a running fetch is told to give up; clears the TV's property
            except Exception:
                log.error("cannot stop the Claude status poller: %s", traceback.format_exc())
        if web is not None:
            try:
                web.stop()
            except Exception:
                log.error("cannot stop the web UI: %s", traceback.format_exc())
        log.info("service stopped")


if __name__ == "__main__":
    run()
