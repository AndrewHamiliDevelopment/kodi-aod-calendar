"""UiPort and AodPort implementations backed by ipc (Window properties and notifications).

xbmc and xbmcgui members are resolved at call time so tests can monkeypatch them. This module
never touches the player or volume; that lives only in playback.py. Every call out is guarded so a
failing Kodi/ipc call never reaches the alarm engine, and each failure is logged once until that
call succeeds again.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from datetime import datetime
from typing import Callable, List, Optional, Set

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import ipc, log

NOTIFICATION_MS = 5000
CEC_WAKE_SETTING = "cec_wake"


def read_cec_wake() -> bool:
    """The `cec_wake` setting, read fresh (a long-lived Addon caches its values); any failure means off."""
    try:
        return xbmcaddon.Addon().getSettingBool(CEC_WAKE_SETTING) is True
    except Exception:  # noqa: BLE001
        return False


class _Guarded:
    """Run Kodi/ipc calls so that a failure is logged (once per key until it recovers), never raised."""

    def __init__(self) -> None:
        self._failing: Set[str] = set()

    def _call(self, key: str, fn: Callable[[], object]) -> bool:
        try:
            fn()
        except Exception:
            if key not in self._failing:
                self._failing.add(key)
                log.error("%s failed: %s", key, traceback.format_exc())
            return False
        self._failing.discard(key)
        return True


class KodiUi(_Guarded):
    def __init__(self, cec_enabled: Optional[Callable[[], bool]] = None) -> None:
        super().__init__()
        self._cec_enabled = cec_enabled if cec_enabled is not None else read_cec_wake

    def show_ringing(self, label: str, alarm_id: str) -> None:
        log.info("alarm ringing: %s (%s)", label, alarm_id)
        self._call("publish ringing", lambda: ipc.publish_ringing({"label": label, "alarm_id": alarm_id}))

        def open_window() -> None:
            if not ipc.is_aod_open():
                ipc.open_aod(auto=True)   # opened by the alarm: it may yield to resumed playback

        self._call("open AOD", open_window)
        # Silent notification (also the fallback when the window cannot open); the alarm sound is
        # played by playback.py alone.
        self._call("ringing notification", lambda: xbmcgui.Dialog().notification(
            "Alarm", label, xbmcgui.NOTIFICATION_INFO, NOTIFICATION_MS, False))

    def show_snoozed(self, until: datetime) -> None:
        log.debug("alarm snoozed until %s", until)
        self._call("clear ringing", lambda: ipc.publish_ringing(None))
        self._call("publish snooze", lambda: ipc.publish_snooze(until))

    def show_idle(self) -> None:
        log.debug("alarm idle")
        self._call("clear ringing", lambda: ipc.publish_ringing(None))
        self._call("clear snooze", lambda: ipc.publish_snooze(None))

    def wake_screen(self) -> None:
        """Always WakeUp; also CECActivateSource when the `cec_wake` setting is on (read now, not at start-up).

        Each step is guarded on its own: a failing builtin or setting read is logged (once until it recovers) and
        never stops the other step, the ring or the engine.
        """
        self._call("wake screen", lambda: xbmc.executebuiltin("WakeUp"))
        wanted: List[bool] = []
        if self._call("read CEC wake setting", lambda: wanted.append(bool(self._cec_enabled()))) and wanted[0]:
            log.info("CEC: activate source requested")      # INFO, so the option's effect shows without debug logging
            self._call("CEC activate source", lambda: xbmc.executebuiltin("CECActivateSource"))

    def notify(self, message: str) -> None:
        xbmcgui.Dialog().notification("Alarm Clock", message, xbmcgui.NOTIFICATION_WARNING,
                                      NOTIFICATION_MS)


class KodiAodPort(_Guarded):
    """What the web server drives: open/close the AOD, preview a config, announce a config change."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        super().__init__()
        self._now = now
        self._last_preview: Optional[str] = None      # the JSON text of the preview that is currently published
        self._last_preview_at = 0.0                    # when it was last (re)published
        self._preview_lock = threading.Lock()          # two browser tabs preview from two server threads

    def open(self) -> None:
        def open_window() -> None:
            if not ipc.is_aod_open():     # never stack a second window on an open one
                ipc.open_aod(auto=False)

        self._call("open AOD", open_window)

    def close(self) -> None:
        self._call("close AOD", lambda: ipc.send_command("close_aod"))

    def preview(self, aod_cfg: Optional[dict]) -> None:
        """Show this aod config in the open window until preview(None); the window reloads on the notification.

        The web editor re-sends its preview every ~30 s to keep it alive. A refresh with the same config only restarts
        the expiry (the property is published again) and sends no `config_changed`, so the window does not rebuild its
        view (a flicker) for nothing; a changed config, None, or a refresh after the previous one could have lapsed
        notifies as before."""
        text: Optional[str] = None
        if aod_cfg is not None:
            try:
                if not isinstance(aod_cfg, dict):
                    raise ValueError("not an object")
                text = json.dumps(aod_cfg, sort_keys=True)
                if len(text) > ipc.MAX_PREVIEW_BYTES:
                    raise ValueError("larger than %d bytes" % ipc.MAX_PREVIEW_BYTES)
            except (TypeError, ValueError, RecursionError) as exc:
                log.error("AOD preview refused: %s", exc)
                return
        with self._preview_lock:                      # compare, publish, remember and announce as one step
            now = self._now()
            unchanged = (text is not None and text == self._last_preview
                         and 0 <= now - self._last_preview_at < ipc.PREVIEW_TTL_SECONDS)
            if not self._call("publish preview", lambda: ipc.publish_preview(aod_cfg)):
                self._last_preview = None
                return
            self._last_preview, self._last_preview_at = text, now
            if unchanged:
                return                                # still showing it: only the expiry stamp was refreshed
            if not self._call("announce preview", ipc.notify_config_changed):
                self._last_preview = None             # the window was not told: the next refresh must tell it

    def config_changed(self) -> None:
        self._call("announce config change", ipc.notify_config_changed)
