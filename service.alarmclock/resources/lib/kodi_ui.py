"""UiPort implementation backed by Kodi notifications (the AOD window replaces show_ringing later).

xbmc and xbmcgui members are resolved at call time so tests can monkeypatch them. This module
never touches the player or volume; that lives only in playback.py.
"""
from __future__ import annotations

from datetime import datetime

import xbmc
import xbmcgui

from resources.lib import log

NOTIFICATION_MS = 5000


class KodiUi:
    def show_ringing(self, label: str, alarm_id: str) -> None:
        log.info("alarm ringing: %s (%s)", label, alarm_id)
        # Silent notification: the alarm sound is played by playback.py alone.
        xbmcgui.Dialog().notification("Alarm", label, xbmcgui.NOTIFICATION_INFO, NOTIFICATION_MS, False)

    def show_snoozed(self, until: datetime) -> None:
        log.debug("alarm snoozed until %s", until)

    def show_idle(self) -> None:
        log.debug("alarm idle")

    def wake_screen(self) -> None:
        xbmc.executebuiltin("deactivatescreensaver")

    def notify(self, message: str) -> None:
        xbmcgui.Dialog().notification("Alarm Clock", message, xbmcgui.NOTIFICATION_WARNING,
                                      NOTIFICATION_MS)
