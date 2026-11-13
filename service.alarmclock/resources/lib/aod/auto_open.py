"""Pure auto-open decision: launch the AOD window after the configured idle time (no Kodi objects)."""
from __future__ import annotations

import traceback
from datetime import datetime
from typing import Callable, Optional

from resources.lib import log
from resources.lib.aod import policy

COOLDOWN_SECONDS = 30.0  # the window needs a moment to publish aod_open after being launched


class AutoOpener:
    def __init__(self, *, read_setting: Callable[[], int], idle_seconds: Callable[[], float],
                 is_playing: Callable[[], bool], window_open: Callable[[], bool],
                 open_window: Callable[[], None], now: Callable[[], datetime]):
        self._read_setting = read_setting
        self._idle_seconds = idle_seconds
        self._is_playing = is_playing
        self._window_open = window_open
        self._open_window = open_window
        self._now = now
        self._launched_at: Optional[datetime] = None

    def tick(self) -> bool:
        """True when this call launched the window; never raises."""
        try:
            return self._tick()
        except Exception:
            log.error("auto-open check failed: %s", traceback.format_exc())
            return False

    def _in_cooldown(self) -> bool:
        if self._launched_at is None:
            return False
        elapsed = (self._now() - self._launched_at).total_seconds()
        return 0 <= elapsed < COOLDOWN_SECONDS  # a clock stepped back must not wedge the cooldown

    def _tick(self) -> bool:
        minutes = self._read_setting()
        if minutes <= 0:
            return False
        idle = self._idle_seconds()
        if idle < minutes * 60:
            return False
        if self._in_cooldown():
            return False
        playing = self._is_playing()
        is_open = self._window_open()
        if not policy.should_auto_open(playing, idle, minutes, is_open):
            return False
        self._open_window()
        self._launched_at = self._now()
        return True
