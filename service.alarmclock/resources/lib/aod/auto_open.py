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


class RingingOpener:
    """Keeps trying to open the AOD window while an alarm rings and it is not open (pure, no Kodi objects).

    Kodi refuses to activate a window while a modal dialog is up (the busy dialog of the alarm sound
    starting), and the launching script then simply ends. `KodiUi.show_ringing` makes the first attempt;
    this retries once per interval, waiting one interval after it first sees the ring before the first retry.
    """

    def __init__(self, *, read_ringing: Callable[[], Optional[dict]], window_open: Callable[[], bool],
                 open_window: Callable[[], None], now: Callable[[], datetime],
                 interval_seconds: float = 2.0, max_attempts: int = 15):
        self._read_ringing = read_ringing
        self._window_open = window_open
        self._open_window = open_window
        self._now = now
        self._interval = interval_seconds
        self._max_attempts = max_attempts
        self._reset()

    def _reset(self) -> None:
        self._attempts = 0
        self._last_attempt: Optional[datetime] = None   # the last launch, or when the ring was first seen
        self._gave_up = False

    def tick(self) -> bool:
        """True when this call launched the window; never raises."""
        try:
            return self._tick()
        except Exception:
            log.error("ringing open check failed: %s", traceback.format_exc())
            return False

    def _tick(self) -> bool:
        if self._read_ringing() is None:
            self._reset()               # the next ring starts fresh
            return False
        if self._window_open():
            self._reset()
            return False
        now = self._now()
        last = self._last_attempt
        if last is None or now < last:  # first sight of the ring (the service just launched it), or a clock step back
            self._last_attempt = now
            return False
        if (now - last).total_seconds() < self._interval:
            return False
        if self._attempts >= self._max_attempts:
            if not self._gave_up:
                self._gave_up = True
                log.warning("giving up opening the AOD for the ringing alarm after %d retries", self._attempts)
            return False
        self._attempts += 1
        self._last_attempt = now
        log.info("retrying to open the AOD for the ringing alarm (attempt %d)", self._attempts)
        self._open_window()
        return True
