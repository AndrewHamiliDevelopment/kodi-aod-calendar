"""The AOD window: a thin Kodi shell around AodController (all decisions live there).

Runs in its own script process. It only READS player state, through PlaybackReader (is_playing, and with the
opt-in music setting playing_kind and now_playing); it never starts, stops or changes anything that plays
(rules 4/5, spec section 2). The music band (aod/music_band.py, XML group 9400) is updated every tick and lives
inside root group 9000, so the burn-in shift moves it with the rest of the XML content. The Claude status strip
(aod/status_strip.py, XML group 9410) is the same kind of band on the right; it reads the one window property the service
publishes (ipc.read_claude_status) on this window's own tick.
"""
from __future__ import annotations

import os
import threading
import traceback
from datetime import datetime
from typing import Callable, Optional, Set

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import calendar_cache, config, ipc, log, scheduler
from resources.lib.aod import formats, ringing
from resources.lib.aod.controller import AodController, TickResult, view_textures
from resources.lib.aod.music_band import MusicBand
from resources.lib.aod.music_settings import MusicSettingsReader
from resources.lib.aod.status_strip import StatusStrip
from resources.lib.aod.modes_analog import (AnalogMode, ID_CAP as ID_ANALOG_CAP, ID_DATE as ID_ANALOG_DATE,
                                            ID_DIAL as ID_ANALOG_DIAL, ID_HOUR as ID_ANALOG_HOUR,
                                            ID_MINUTE as ID_ANALOG_MINUTE, ID_SECOND as ID_ANALOG_SECOND)
from resources.lib.aod.modes_calendar import (CalendarMode, ID_GROUP as ID_CALENDAR, ViewOverride,
                                              direction_for_action)
from resources.lib.aod.modes_custom import LayerRenderer, RenderContext, make_resolver, select_layers
from resources.lib.media import Media
from resources.lib.playback import PlaybackReader

ID_ROOT = 9000
ID_BACKGROUND = 9001
ID_RINGING = 9003         # group: panel, banner, alarm label and the two buttons, drawn above everything
ID_DIM = 9004
ID_RINGING_PANEL = 9010   # image behind the ringing UI (texture applied with the view)
ID_RINGING_BANNER = 9011
ID_RINGING_LABEL = 9012   # shows Window.Property(ringing_label)
ID_SNOOZE = 9013
ID_DISMISS = 9014
RINGING_BUTTONS = {ID_SNOOZE: ringing.SNOOZE, ID_DISMISS: ringing.DISMISS}
RINGING_PANEL_COLOR = "E0000000"
ID_ANALOG = 9100          # group; the layers and the date label are ID_ANALOG_* (9101-9106)
# ID_CALENDAR (9200) is the calendar group; its controls (month and day view pools) are in aod/calendar_geometry.
# Digital and custom modes have no XML controls: LayerRenderer adds its own with addControl.
LAYER_MODES = ("digital", "custom")

ACTION_PREVIOUS_MENU = ringing.ACTION_PREVIOUS_MENU
ACTION_STOP = ringing.ACTION_STOP
ACTION_NAV_BACK = ringing.ACTION_NAV_BACK
CLOSE_ACTIONS = (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK, ACTION_STOP)

TICK_SECONDS = 1.0
ADDON_GONE_TICKS = 2     # consecutive failed add-on probes (about two seconds) before the window gives up


def addon_available() -> bool:
    """False when Kodi no longer knows this add-on (disabled, uninstalled or being replaced by an upgrade).

    A fresh `xbmcaddon.Addon()` raises RuntimeError("Unknown addon id") then (seen on the device, 1.0.0 -> 1.1.0). Any
    other error is not evidence that the add-on is gone, so it counts as available. Never raises."""
    try:
        xbmcaddon.Addon()
    except RuntimeError:
        return False
    except Exception:  # noqa: BLE001
        return True
    return True


class _AodMonitor(xbmc.Monitor):
    """Receives the service's NotifyAll messages; never raises."""

    def __init__(self, window: "AodWindow"):
        super().__init__()
        self._window = window

    def onNotification(self, sender, method, data):
        try:
            parsed = ipc.parse_notification(sender, method, data)
            if parsed is None:
                return
            kind, payload = parsed
            if kind == "config_changed":
                self._window.reload_view()
            elif kind == "command" and payload.get("cmd") == "close_aod":
                self._window.close()
        except Exception:
            log.error("AOD notification handler failed: %s", traceback.format_exc())


class AodWindow(xbmcgui.WindowXML):
    def __init__(self, *args, auto_opened: bool = False, **kwargs):
        # Kodi builds the native window from the positional arguments; extra keywords stay ours.
        self._auto_opened = auto_opened
        self._screensaver = False                      # started by screensaver.py (set by run_aod before doModal)
        self._addon_path = ""
        self._profile = ""                             # the add-on profile directory (config, media), like the service's
        self._media: Optional[Media] = None
        self._controller: Optional[AodController] = None
        self._monitor: Optional[_AodMonitor] = None
        self._band: Optional[MusicBand] = None         # now-playing text and cover art (group 9400)
        self._strip: Optional[StatusStrip] = None      # the Claude agent status line (group 9410)
        self._analog: Optional[AnalogMode] = None
        self._calendar: Optional[CalendarMode] = None
        self._view_override = ViewOverride()           # the calendar view chosen with the remote: lives and dies with this window
        self._layers: Optional[LayerRenderer] = None   # digital and custom modes
        self._layer_alarms: list = []                  # the alarms of the last view, for the next-alarm line
        self._names: Optional[formats.Names] = None
        self._failing: Set[str] = set()                # rate limit for the layer error lines
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ringing = False                          # the ringing UI is up (set by the tick thread)
        self._actions: Optional[tuple] = None          # (ok, back) read when ringing starts
        self._flag_cleared = False  # aod_open=False has been published
        self._addon_probe: Callable[[], bool] = addon_available   # test seam
        self._addon_missing = 0                        # consecutive failed probes
        self._native_close_requested = False  # the native close() has been called

    # --- lifecycle -----------------------------------------------------------------

    def onInit(self):
        if self._controller is not None:
            # Kodi can run onInit again (window re-activated); the controls may have been rebuilt
            # from the XML, so put the view and the current burn-in shift back. No new thread/monitor.
            try:
                self._drop_layers()             # the dynamic controls may be gone or stale: draw them afresh
                self.apply_view()
                band = self._band
                if band is not None:            # the XML controls and window properties may have been rebuilt
                    self._safe("music band", band.reset, None)
                strip = self._strip
                if strip is not None:
                    self._safe("claude strip", strip.reset, None)
                self.setProperty("ringing", "true" if self._ringing else "")
                x, y = self._controller.current_offset()
                self.getControl(ID_ROOT).setPosition(x, y)
                ipc.publish_aod_open(True)
            except Exception:
                log.error("AOD re-init failed: %s", traceback.format_exc())
            return
        try:
            addon = xbmcaddon.Addon()
            self._addon_path = addon.getAddonInfo("path")
            profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
            self._profile = profile
            config_path = os.path.join(profile, "config.json")
            reader = PlaybackReader()
            self._controller = AodController(
                auto_opened=self._auto_opened, is_playing=reader.is_playing,
                read_ringing=ipc.read_ringing, read_config=lambda: config.read_config(config_path),
                now=datetime.now, read_preview=ipc.read_preview,
                playing_kind=reader.playing_kind, read_music=MusicSettingsReader().read,
                screensaver=self._screensaver)
            self._band = MusicBand(self, reader.now_playing)
            self._strip = StatusStrip(self, ipc.read_claude_status)
            self.apply_view()
            self._monitor = _AodMonitor(self)
            ipc.publish_aod_open(True)
            self._thread = threading.Thread(target=self._run, name="aod-tick", daemon=True)
            self._thread.start()
        except Exception:
            log.error("AOD window failed to start: %s", traceback.format_exc())
            self.close()

    def _shutdown(self):
        """Stop the tick thread and clear aod_open, once; never touches the native window."""
        self._stop.set()
        if not self._flag_cleared:
            self._flag_cleared = True
            try:
                ipc.publish_aod_open(False)
            except Exception:
                log.error("cannot clear aod_open: %s", traceback.format_exc())

    def close(self):
        """User, tick-thread or notification close: shut down, then close the native window once."""
        self._shutdown()
        if not self._native_close_requested:
            self._native_close_requested = True
            super().close()

    def onAction(self, action):
        try:
            action_id = action.getId()
            if self._is_ringing():
                self._ringing_action(action_id)
            elif self._screensaver or action_id in CLOSE_ACTIONS:
                self.close()          # as the screensaver, any input wakes (Kodi also stops the script, see _run)
            else:
                self._switch_calendar_view(action_id)     # Left/Right in the calendar; every other key does nothing
        except Exception:
            log.error("AOD action handler failed: %s", traceback.format_exc())

    def _switch_calendar_view(self, action_id) -> None:
        """Left/Right cycle the calendar view; only reached as a program (not the screensaver) and not ringing. Does
        nothing outside calendar mode (no CalendarMode then) and while a web preview is up (CalendarMode refuses)."""
        direction = direction_for_action(action_id)
        calendar_mode = self._calendar
        if direction is not None and calendar_mode is not None:
            calendar_mode.switch(direction, datetime.now())

    def onClick(self, controlId):
        try:
            command = RINGING_BUTTONS.get(controlId)
            if command is not None and self._is_ringing():
                self._send(command)
        except Exception:
            log.error("AOD click handler failed: %s", traceback.format_exc())

    # --- ringing: keys, buttons, state --------------------------------------------------------

    def _is_ringing(self) -> bool:
        """The published ringing state is the truth (the tick thread lags it by up to a second)."""
        try:
            return ipc.read_ringing() is not None
        except Exception:
            return self._ringing

    def _ringing_action(self, action_id) -> None:
        """OK/Back/Stop while an alarm rings: one command through ringing.resolve_action, nothing else."""
        if action_id == ringing.ACTION_SELECT_ITEM and self._button_focused():
            return                        # Kodi clicks the focused button: onClick sends its own command
        ok_action, back_action = self._action_pair()
        command = ringing.resolve_action(action_id, ok_action, back_action)
        if command is not None:
            self._send(command)

    def _button_focused(self) -> bool:
        try:
            return self.getFocusId() in RINGING_BUTTONS
        except Exception:
            return False

    def _action_pair(self) -> tuple:
        if self._actions is None:
            self._actions = self._read_actions()
        return self._actions

    def _read_actions(self) -> tuple:
        """(ok, back) from the settings, through a fresh Addon object (a long-lived one may cache)."""
        try:
            addon = xbmcaddon.Addon()
            return ringing.normalize_actions(addon.getSetting("ringing_ok_action"),
                                             addon.getSetting("ringing_back_action"))
        except RuntimeError as exc:         # the add-on is gone (disabled or being upgraded): the tick closes the window
            log.warning("AOD cannot read the ringing settings, the add-on is not available: %s", exc)
            return ringing.normalize_actions(None, None)
        except Exception:
            log.error("AOD cannot read the ringing settings: %s", traceback.format_exc())
            return ringing.normalize_actions(None, None)

    def _send(self, command: str) -> None:
        """Ask the service to snooze or dismiss; the window never touches the engine or the player."""
        self._safe("send " + command, lambda: ipc.send_command(command), None)

    def _sync_ringing(self, ringing_now: bool) -> None:
        """Bring the ringing UI up or down when the published state changed; every step is independent."""
        if ringing_now == self._ringing:
            return
        self._ringing = ringing_now
        if ringing_now:
            self._actions = self._safe("ringing settings", self._read_actions, ringing.normalize_actions(None, None))
            info = self._safe("ringing label", ipc.read_ringing, None)
            label = info.get("label") if isinstance(info, dict) else None
            # a Window property shown in a label: the alarm's name must not be able to carry label markup
            self.setProperty("ringing_label", formats.neutralise_label(label))
            self._suspend_layers(True)
            self.setProperty("ringing", "true")
        else:
            self.setProperty("ringing", "")
            self.setProperty("ringing_label", "")
            self._actions = None
            self._suspend_layers(False)
            self._tick_layers(datetime.now())     # redraw the clock now instead of next second

    def _suspend_to_match_ringing(self) -> None:
        """Suspend the renderer when an alarm rings. The tick thread may flip `_ringing` (and suspend or resume the
        renderer itself) while this thread builds one: a stale value must not stick, so after each call the flag is
        read again and the call repeated until the renderer agrees with it. (The tick thread always writes the flag
        before it touches the renderer, so the last writer is never a stale one.)"""
        for _ in range(4):
            wanted = self._ringing
            self._suspend_layers(wanted)
            if wanted == self._ringing:
                return

    def _suspend_layers(self, suspended: bool) -> None:
        """The renderer's controls sit above every XML control (the ringing group included), and its dim
        overlay darkens them: while ringing it draws nothing, which keeps the ringing UI on top and undimmed."""
        renderer = self._layers
        if renderer is not None:
            self._safe("layers suspend", lambda: renderer.set_suspended(suspended), None)

    # --- view ----------------------------------------------------------------------

    def reload_view(self):
        if self._controller is None:
            return
        self._controller.reload()
        self.apply_view()

    def apply_view(self):
        if self._controller is None:
            return
        media_dir = os.path.join(self._addon_path, "resources", "media")
        view = self._controller.view()
        textures = view_textures(view, media_dir, resolve_media=self._background_resolver())
        background = self.getControl(ID_BACKGROUND)
        background.setImage(textures["background_image"])
        background.setColorDiffuse(textures["background_color"])
        dim = self.getControl(ID_DIM)
        dim.setImage(textures["dim_image"])
        dim.setColorDiffuse(textures["dim_color"])
        self._safe("ringing panel", lambda: self._apply_ringing_panel(textures["dim_image"]), None)
        self._apply_mode(view)

    def _apply_ringing_panel(self, black_image: str) -> None:
        panel = self.getControl(ID_RINGING_PANEL)
        panel.setImage(black_image)
        panel.setColorDiffuse(RINGING_PANEL_COLOR)

    def _apply_mode(self, view: dict) -> None:
        """Publish the mode property and (re)build or drop the analog, calendar and layer modes; never raises."""
        mode = view["mode"]
        self.setProperty("mode", mode)
        if mode != "analog":
            self._analog = None
        if mode != "calendar":
            self._calendar = None
        if mode not in LAYER_MODES:
            self._drop_layers()
        try:
            if mode == "analog":
                if self._analog is None:
                    self._analog = AnalogMode(self, view["analog"], addon_dir=self._addon_path)
                self._analog.apply(view["analog"])
        except Exception:
            log.error("AOD analog mode failed: %s", traceback.format_exc())
        try:
            if mode == "calendar":
                if self._calendar is None:
                    self._calendar = CalendarMode(self, view["calendar"], alarms=view["alarms"],
                                                  read_snooze=ipc.read_snooze, addon_dir=self._addon_path,
                                                  reader=self._cache_reader(), read_polled=ipc.read_calendar_polled,
                                                  dim_level=view["dim_level"], override=self._view_override)
                self._calendar.apply(view["calendar"], view["alarms"], dim_level=view["dim_level"],
                                     previewing=self._controller.preview_active())
        except Exception:
            log.error("AOD calendar mode failed: %s", traceback.format_exc())
        if mode in LAYER_MODES:
            self._apply_layers(view)

    def _cache_reader(self) -> Optional[calendar_cache.CacheReader]:
        """The reader of the service's event cache (<profile>/calendar_cache.json); None before the profile is known."""
        if not self._profile:
            return None
        return calendar_cache.CacheReader(calendar_cache.cache_path(self._profile))

    # --- digital and custom modes (LayerRenderer) ----------------------------------------

    def _stored_media_path(self) -> Optional[Callable[[str], Optional[str]]]:
        """`Media.path_for` over the profile directory (uploaded images), or None before the profile is known."""
        if not self._profile:
            return None
        if self._media is None:
            self._media = Media(self._profile)
        return self._media.path_for

    def _background_resolver(self) -> Callable[[str], Optional[str]]:
        """Resolver of an uploaded background image id to its file; None means no image and the background falls back
        to black. Guarded twice and only used for an image background: a store that cannot be built, and a lookup that
        raises, both mean no image."""
        def resolve(media_id: str) -> Optional[str]:
            stored = self._safe("background media", self._stored_media_path, None)
            if stored is None:
                return None
            return self._safe("background image", lambda: stored(media_id), None)

        return resolve

    def _apply_layers(self, view: dict) -> None:
        """Create the renderer if needed, hand it the layers of the view, and draw once; never raises."""
        try:
            if self._layers is None:
                stored = None
                try:                             # a media failure drops the uploaded images only, never the clock
                    stored = self._stored_media_path()
                except Exception:
                    log.error("AOD media store unavailable, uploaded images are skipped: %s", traceback.format_exc())
                self._layers = LayerRenderer(self, make_resolver(self._addon_path, check_exists=True, stored=stored))
                self._layers.set_offset(*self._controller.current_offset())
                self._suspend_to_match_ringing()             # born suspended when an alarm is ringing
            layers, error = select_layers(view["mode"], view["digital"], view["custom"],
                                          bool(view["show_next_alarm"]))
            self._note_layer_error("layers", error)
            self._layers.set_dim(view["dim_level"])
            self._layers.apply(layers)
            self._layer_alarms = view["alarms"]
        except Exception:
            log.error("AOD layers failed: %s", traceback.format_exc())
            return
        self._tick_layers(datetime.now())

    def _note_layer_error(self, key: str, error: Optional[str]) -> None:
        """Log a fallback once until it clears (config reloads would otherwise repeat it)."""
        if error is None:
            self._failing.discard(key)
        elif key not in self._failing:
            self._failing.add(key)
            log.error("AOD %s", error)

    def _drop_layers(self) -> None:
        """Clear and forget the renderer (a cleared renderer is dead; apply_view makes a fresh one)."""
        renderer, self._layers = self._layers, None
        if renderer is not None:
            try:
                renderer.clear()
            except Exception:
                log.error("AOD layers cleanup failed: %s", traceback.format_exc())

    def _safe(self, key: str, fn: Callable[[], object], default):
        try:
            value = fn()
        except Exception:
            if key not in self._failing:
                self._failing.add(key)
                log.error("AOD %s failed: %s", key, traceback.format_exc())
            return default
        self._failing.discard(key)
        return value

    def _render_context(self, now: datetime) -> RenderContext:
        if self._names is None:
            self._names = formats.KodiNames()
        alarms = self._layer_alarms
        return RenderContext(self._names, self._safe("next alarm", lambda: scheduler.next_alarm(alarms, now), None),
                             self._safe("snooze", ipc.read_snooze, None))

    def _tick_layers(self, now: datetime) -> None:
        renderer = self._layers
        if renderer is None:
            return
        try:
            renderer.tick(now, self._render_context(now))
        except Exception:
            log.error("AOD layers tick failed: %s", traceback.format_exc())

    # --- tick thread ---------------------------------------------------------------

    def _run(self):
        monitor = xbmc.Monitor()
        while not self._stop.is_set() and not monitor.abortRequested():
            if self._addon_is_gone():
                break                   # closed by _addon_is_gone
            if not self._stop.is_set():
                self._safe("heartbeat", ipc.publish_aod_beat, None)   # the service start reads it (is_aod_window_alive)
            self._tick_once()
            if self._stop.wait(TICK_SECONDS):
                break
        if not self._stop.is_set():
            # The loop ended without anybody closing the window: Kodi is shutting down (any window), or it stopped a
            # screensaver script on input. doModal would otherwise keep blocking. close() clears aod_open and closes
            # the native window once (and is idempotent).
            log.info("AOD %s: Kodi asked the script to stop, closing the window",
                     "screensaver" if self._screensaver else "window")
            self.close()

    def _addon_is_gone(self) -> bool:
        """True (after closing the window, one INFO line) once the add-on has been unavailable for ADDON_GONE_TICKS
        probes in a row. A window of an upgraded or disabled add-on is old code running without its add-on: every
        `xbmcaddon.Addon()` raises, so it must go, not keep ticking (and tracing) until somebody presses Back. The
        service need not be asked: Kodi stops it too when the add-on is disabled, and a service that merely restarts
        leaves the add-on available, so the window correctly stays. A single failed probe is forgiven (the ringing UI
        must not vanish on a hiccup)."""
        try:
            available = bool(self._addon_probe())
        except Exception:  # noqa: BLE001
            available = True
        if available:
            self._addon_missing = 0
            return False
        self._addon_missing += 1
        if self._addon_missing < ADDON_GONE_TICKS:
            return False
        log.info("AOD %s: the add-on is no longer available (disabled or being replaced), closing the window",
                 "screensaver" if self._screensaver else "window")
        self.close()
        return True

    def _check_preview_expiry(self) -> None:
        """A preview nobody refreshes lapses silently (no notification): reload in place to the saved config."""
        controller = self._controller
        if controller is not None and controller.preview_expired():
            self.reload_view()

    def _tick_once(self):
        self._safe("preview expiry", self._check_preview_expiry, None)
        result = None
        try:
            result = self._controller.tick()
            self._apply(result)
        except Exception:
            log.error("AOD tick failed: %s", traceback.format_exc())
        band = self._band
        if band is not None and result is not None and not result.close:
            self._safe("music band", lambda: band.tick(result.music, result.playing_kind, result.ringing), None)
        strip = self._strip
        if strip is not None and result is not None and not result.close:
            self._safe("claude strip", lambda: strip.tick(bool(result.ringing)), None)
        analog = self._analog
        if analog is not None:
            try:
                analog.tick(datetime.now())
            except Exception:
                log.error("AOD analog tick failed: %s", traceback.format_exc())
        calendar_mode = self._calendar
        if calendar_mode is not None:
            try:
                calendar_mode.tick(datetime.now())
            except Exception:
                log.error("AOD calendar tick failed: %s", traceback.format_exc())
        self._tick_layers(datetime.now())

    def _apply(self, result: TickResult):
        self._sync_ringing(bool(result.ringing))     # first: a failing offset must not hold the ringing UI back
        if result.offset is not None:
            self.getControl(ID_ROOT).setPosition(result.offset[0], result.offset[1])
            renderer = self._layers          # its controls are outside the root group: shift them too
            if renderer is not None:
                try:
                    renderer.set_offset(result.offset[0], result.offset[1])
                except Exception:
                    log.error("AOD layers offset failed: %s", traceback.format_exc())
        self.setProperty("ringing", "true" if result.ringing else "")   # idempotent; heals a rebuilt window
        if result.reset_screensaver:  # releasing = simply not calling this any more
            xbmc.executebuiltin("ResetScreensaver")
        if result.close:
            self.close()


def run_aod(auto_opened: bool = False, screensaver: bool = False) -> None:
    """Show the AOD, blocking. `screensaver=True` (screensaver.py): the window is Kodi's screensaver; it counts as
    auto-opened (video playback closes it), never holds the screensaver off and closes when the script is stopped."""
    if ipc.is_aod_window_alive():
        # a live window of this or another process (service-opened, screensaver, script): never stack a second one
        log.info("AOD: a window is already open, not opening another")
        return
    addon_path = xbmcaddon.Addon().getAddonInfo("path")
    # Positional arguments only (the shape verified on the device); the flag is set before doModal.
    win = AodWindow("aod.xml", addon_path, "Default", "1080i")
    win._auto_opened = auto_opened
    if screensaver:
        win._auto_opened = True
        win._screensaver = True
    try:
        win.doModal()
    finally:
        win._shutdown()  # clears the flag on every exit path; the native window is already gone
        del win
