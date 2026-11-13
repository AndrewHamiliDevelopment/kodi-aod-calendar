"""Pure AOD decisions: when to open, when to yield to playback, screensaver inhibit, burn-in shift."""
from __future__ import annotations

from math import gcd
from typing import Tuple


def should_auto_open(is_playing: bool, idle_seconds: float, idle_minutes_setting: int,
                     window_open: bool) -> bool:
    """Open the AOD by itself: enabled (setting > 0), nothing playing, not open, idle long enough."""
    if idle_minutes_setting <= 0 or is_playing or window_open:
        return False
    return idle_seconds >= idle_minutes_setting * 60


def should_close_on_playback(auto_opened: bool, yield_cfg: bool, is_playing: bool, ringing: bool) -> bool:
    """Close a self-opened window when playback starts, unless the playback is the alarm itself."""
    return bool(auto_opened and yield_cfg and is_playing and not ringing)


def wants_inhibit(window_open: bool, is_playing: bool, ringing: bool) -> bool:
    """Keep the screensaver away while the window is open and idle, or while an alarm rings."""
    return window_open and (not is_playing or ringing)


def burn_in_offset(minute_of_day: int, radius: int = 8) -> Tuple[int, int]:
    """Deterministic (dx, dy) pixel shift for a given minute, each within [-radius, radius].

    Let n = 2 * radius + 1. The x position walks the n slots with a fixed step coprime to n, so it
    changes every minute (and consecutive minutes always differ). The y position takes the same
    kind of step and additionally jumps ahead by 3 slots every n minutes, so the pair does not
    repeat after n minutes: over a day it visits many distinct spots instead of toggling.
    """
    if radius <= 0:
        return (0, 0)
    n = 2 * radius + 1
    step = max(1, n * 3 // 10)
    while gcd(step, n) != 1:
        step += 1
    x = (step * minute_of_day) % n
    y = (step * 2 * minute_of_day + 3 * (minute_of_day // n)) % n
    return (x - radius, y - radius)
