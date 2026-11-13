"""The AOD window: a thin Kodi shell around AodController (all decisions live there).

Runs in its own script process. It only READS player state, through PlaybackReader.is_playing; it
never starts, stops or changes anything that plays (rules 4/5, spec section 2).
"""
from __future__ import annotations

import os
import threading
import traceback
from datetime import datetime
from typing import Optional

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import config, ipc, log
from resources.lib.aod.controller import AodController, TickResult, view_textures
from resources.lib.aod.modes_analog import (AnalogMode, ID_CAP as ID_ANALOG_CAP, ID_DATE as ID_ANALOG_DATE,
                                            ID_DIAL as ID_ANALOG_DIAL, ID_HOUR as ID_ANALOG_HOUR,
                                            ID_MINUTE as ID_ANALOG_MINUTE, ID_SECOND as ID_ANALOG_SECOND)
from resources.lib.aod.modes_calendar import (CalendarMode, ID_DATE as ID_CALENDAR_DATE,
                                              ID_DAY_FIRST as ID_CALENDAR_DAY_FIRST, ID_GROUP as ID_CALENDAR,
                                              ID_MARKER_FIRST as ID_CALENDAR_MARKER_FIRST,
                                              ID_MONTH as ID_CALENDAR_MONTH, ID_NEXT as ID_CALENDAR_NEXT,
                                              ID_TIME as ID_CALENDAR_TIME, ID_TODAY as ID_CALENDAR_TODAY,
                                              ID_WEEK_FIRST as ID_CALENDAR_WEEK_FIRST,
                                              ID_WEEKDAY_FIRST as ID_CALENDAR_WEEKDAY_FIRST)
from resources.lib.playback import PlaybackReader

ID_ROOT = 9000
ID_BACKGROUND = 9001
ID_PLACEHOLDER = 9002
ID_RINGING = 9003
ID_DIM = 9004
ID_ANALOG = 9100          # group; the layers and the date label are ID_ANALOG_* (9101-9106)
# ID_CALENDAR (9200) is the calendar group; its controls are ID_CALENDAR_* (9201-9332, see modes_calendar).

ACTION_PREVIOUS_MENU = 10
ACTION_STOP = 13
ACTION_NAV_BACK = 92
CLOSE_ACTIONS = (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK, ACTION_STOP)

TICK_SECONDS = 1.0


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
        self._addon_path = ""
        self._controller: Optional[AodController] = None
        self._monitor: Optional[_AodMonitor] = None
        self._analog: Optional[AnalogMode] = None
        self._calendar: Optional[CalendarMode] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._flag_cleared = False  # aod_open=False has been published
        self._native_close_requested = False  # the native close() has been called

    # --- lifecycle -----------------------------------------------------------------

    def onInit(self):
        if self._controller is not None:
            # Kodi can run onInit again (window re-activated); the controls may have been rebuilt
            # from the XML, so put the view and the current burn-in shift back. No new thread/monitor.
            try:
                self.apply_view()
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
            config_path = os.path.join(profile, "config.json")
            reader = PlaybackReader()
            self._controller = AodController(
                auto_opened=self._auto_opened, is_playing=reader.is_playing,
                read_ringing=ipc.read_ringing, read_config=lambda: config.read_config(config_path),
                now=datetime.now)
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
            if action.getId() in CLOSE_ACTIONS:  # Task 17 remaps these while an alarm rings
                self.close()
        except Exception:
            log.error("AOD action handler failed: %s", traceback.format_exc())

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
        textures = view_textures(view, media_dir)
        background = self.getControl(ID_BACKGROUND)
        background.setImage(textures["background_image"])
        background.setColorDiffuse(textures["background_color"])
        dim = self.getControl(ID_DIM)
        dim.setImage(textures["dim_image"])
        dim.setColorDiffuse(textures["dim_color"])
        self._apply_mode(view)

    def _apply_mode(self, view: dict) -> None:
        """Publish the mode property and (re)build or drop the analog and calendar modes; never raises."""
        mode = view["mode"]
        self.setProperty("mode", mode)
        if mode != "analog":
            self._analog = None
        if mode != "calendar":
            self._calendar = None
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
                                                  read_snooze=ipc.read_snooze, addon_dir=self._addon_path)
                self._calendar.apply(view["calendar"], view["alarms"])
        except Exception:
            log.error("AOD calendar mode failed: %s", traceback.format_exc())

    # --- tick thread ---------------------------------------------------------------

    def _run(self):
        monitor = xbmc.Monitor()
        while not self._stop.is_set() and not monitor.abortRequested():
            self._tick_once()
            if self._stop.wait(TICK_SECONDS):
                break

    def _tick_once(self):
        try:
            self._apply(self._controller.tick())
        except Exception:
            log.error("AOD tick failed: %s", traceback.format_exc())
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

    def _apply(self, result: TickResult):
        if result.offset is not None:
            self.getControl(ID_ROOT).setPosition(result.offset[0], result.offset[1])
        self.setProperty("ringing", "true" if result.ringing else "")
        self.getControl(ID_PLACEHOLDER).setLabel(result.placeholder_text)
        if result.reset_screensaver:  # releasing = simply not calling this any more
            xbmc.executebuiltin("ResetScreensaver")
        if result.close:
            self.close()


def run_aod(auto_opened: bool = False) -> None:
    addon_path = xbmcaddon.Addon().getAddonInfo("path")
    # Positional arguments only (the shape verified on the device); the flag is set before doModal.
    win = AodWindow("aod.xml", addon_path, "Default", "1080i")
    win._auto_opened = auto_opened
    try:
        win.doModal()
    finally:
        win._shutdown()  # clears the flag on every exit path; the native window is already gone
        del win
