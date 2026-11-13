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
from resources.lib.playback import PlaybackReader

ID_ROOT = 9000
ID_BACKGROUND = 9001
ID_PLACEHOLDER = 9002
ID_RINGING = 9003
ID_DIM = 9004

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
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._closed = False

    # --- lifecycle -----------------------------------------------------------------

    def onInit(self):
        if self._controller is not None:  # onInit can fire again; the shell is already running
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

    def close(self):
        """Idempotent: stop the tick thread, publish aod_open=False, close the native window."""
        self._stop.set()
        if not self._closed:
            self._closed = True
            try:
                ipc.publish_aod_open(False)
            except Exception:
                log.error("cannot clear aod_open: %s", traceback.format_exc())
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
        textures = view_textures(self._controller.view(), media_dir)
        background = self.getControl(ID_BACKGROUND)
        background.setImage(textures["background_image"])
        background.setColorDiffuse(textures["background_color"])
        dim = self.getControl(ID_DIM)
        dim.setImage(textures["dim_image"])
        dim.setColorDiffuse(textures["dim_color"])

    # --- tick thread ---------------------------------------------------------------

    def _run(self):
        monitor = xbmc.Monitor()
        while not self._stop.is_set() and not monitor.abortRequested():
            try:
                self._apply(self._controller.tick())
            except Exception:
                log.error("AOD tick failed: %s", traceback.format_exc())
            if self._stop.wait(TICK_SECONDS):
                break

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
    win = AodWindow("aod.xml", addon_path, "Default", "1080i", auto_opened=auto_opened)
    try:
        win.doModal()
    finally:
        try:
            win.close()  # makes sure the flag is cleared and the thread stops, even after a crash
        except Exception:
            log.error("AOD window cleanup failed: %s", traceback.format_exc())
        del win
