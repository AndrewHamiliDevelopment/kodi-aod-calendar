"""Background service entry point: builds the alarm engine and runs the one-second loop."""
from __future__ import annotations

import json
import os
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

import xbmc
import xbmcaddon
import xbmcvfs

from resources.lib import config, ipc, log
from resources.lib.aod.auto_open import AutoOpener, RingingOpener
from resources.lib.config import ConfigStore
from resources.lib.engine import AlarmEngine, UiPort
from resources.lib.kodi_ui import KodiUi
from resources.lib.media import Media
from resources.lib.playback import Playback
from resources.lib.sounds import Sounds

DEFAULT_SOUND_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "resources", "sounds", "default_alarm.wav")


class FileTickStore:
    """LastTickStore backed by state.json; neither method ever raises."""

    def __init__(self, path: str):
        self._path = path

    def load(self) -> Optional[datetime]:
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                when = datetime.fromisoformat(json.load(fh)["last_tick"])
        except Exception:  # missing, unreadable, bad JSON, wrong shape or bad timestamp
            return None
        return when if when.tzinfo is None else None  # the engine compares against naive local time

    def save(self, when: datetime) -> None:
        try:
            config.atomic_write_json(self._path, {"last_tick": when.isoformat()})
        except Exception as exc:
            log.warning("cannot save the last tick to %s: %r", self._path, exc)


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
    media: Optional[Media] = None    # uploaded images; the web server (started by a later task) serves and stores them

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


def read_auto_open_minutes() -> int:
    """The auto-open setting, read through a fresh Addon object (a long-lived one may cache)."""
    return xbmcaddon.Addon().getSettingInt("auto_open_idle_minutes")


def build(data_dir: str, kodi_port=None, now: Callable[[], datetime] = datetime.now,
          ui: Optional[UiPort] = None, auto_opener: Optional[AutoOpener] = None,
          ringing_opener: Optional[RingingOpener] = None) -> Services:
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
    )
    if auto_opener is None:
        auto_opener = AutoOpener(
            read_setting=read_auto_open_minutes, idle_seconds=xbmc.getGlobalIdleTime,
            is_playing=playback.is_playing, window_open=ipc.is_aod_open,
            open_window=lambda: ipc.open_aod(auto=True), now=now)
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
    services = Services(store=store, sounds=sounds, engine=engine, playback=playback, ui=ui,
                        auto_opener=auto_opener, ringing_opener=ringing_opener, media=media)
    if store.last_error is not None:  # the file was already invalid at startup
        services.notified_error = store.last_error
        services._notify("config.json is invalid: using the last saved copy" if store.using_last_good
                         else "config.json is invalid: no alarms are active")
    return services


def handle_notification(engine, sender: str, method: str, data) -> None:
    """Map an ipc command notification to the engine; never raises."""
    try:
        parsed = ipc.parse_notification(sender, method, data)
        if parsed is None:
            return
        kind, payload = parsed
        cmd = payload.get("cmd") if kind == "command" else None
        if cmd == "snooze":
            engine.snooze()
        elif cmd == "dismiss":
            engine.dismiss()
        else:
            log.debug("ignoring notification %s %s", kind, payload)
    except Exception as exc:
        log.error("notification handler failed: %r", exc)


class AlarmMonitor(xbmc.Monitor):
    def __init__(self, engine):
        super().__init__()
        self._engine = engine

    def onNotification(self, sender, method, data):
        handle_notification(self._engine, sender, method, data)


def run() -> None:
    try:
        data_dir = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("profile"))
        os.makedirs(data_dir, exist_ok=True)
        services = build(data_dir)
        # Clear what a killed AOD script or a previous service run left behind: a stale ringing property
        # would show a ringing UI that sends dismiss to an idle engine.
        for what, clear in (("aod_open flag", lambda: ipc.publish_aod_open(False)),
                            ("ringing property", lambda: ipc.publish_ringing(None)),
                            ("snooze property", lambda: ipc.publish_snooze(None))):
            try:
                clear()
            except Exception:
                log.error("cannot clear a stale %s: %s", what, traceback.format_exc())
        monitor = AlarmMonitor(services.engine)
        log.info("service started with %d alarms", len(services.store.get()["alarms"]))
        while not monitor.waitForAbort(1):
            services.poll()
    except Exception:
        log.error("service failed: %s", traceback.format_exc())
        raise
    finally:
        log.info("service stopped")


if __name__ == "__main__":
    run()
