"""Pure AOD decisions: when to open, when to yield to playback, screensaver inhibit, burn-in shift."""
from __future__ import annotations

from math import gcd
from typing import Optional, Tuple


def _music_stays(playing_kind: Optional[str], aod_during_music: bool) -> bool:
    """The one relaxation of the playback etiquette (opt-in): audio-only playback does not make the AOD yield."""
    return bool(aod_during_music and playing_kind == "audio")


def should_auto_open(is_playing: bool, idle_seconds: float, idle_minutes_setting: int,
                     window_open: bool, *, playing_kind: Optional[str] = None,
                     aod_during_music: bool = False) -> bool:
    """Open the AOD by itself: enabled (setting > 0), not open, idle long enough, and nothing playing.

    With `aod_during_music` on, audio-only playback (`playing_kind == "audio"`) does not count as playing; video
    and any other kind still block. With the flag off (the default) nothing changes.
    """
    if idle_minutes_setting <= 0 or window_open:
        return False
    if is_playing and not _music_stays(playing_kind, aod_during_music):
        return False
    return idle_seconds >= idle_minutes_setting * 60


def should_close_on_playback(auto_opened: bool, yield_cfg: bool, is_playing: bool, ringing: bool, *,
                             playing_kind: Optional[str] = None, aod_during_music: bool = False) -> bool:
    """Close a self-opened window when playback starts, unless the playback is the alarm itself.

    With `aod_during_music` on, audio-only playback does not close it; video (or an unknown kind) still does.
    """
    return bool(auto_opened and yield_cfg and is_playing and not ringing
                and not _music_stays(playing_kind, aod_during_music))


def wants_inhibit(window_open: bool, is_playing: bool, ringing: bool, *, playing_kind: Optional[str] = None,
                  aod_during_music: bool = False, screensaver: bool = False) -> bool:
    """Keep the screensaver away while the window is open and idle, while an alarm rings, or (opt-in) while it is
    shown during AUDIO playback.

    Spec rule 5 is relaxed in one place: with `aod_during_music` on and audio playing, the window being open holds
    the screensaver off too, or Kodi's screensaver would cover the AOD mid-song. Video never holds it, and with
    the option off nothing differs from before.

    `screensaver` is a window that IS Kodi's screensaver (screensaver.py): it never holds the screensaver off, not
    even while an alarm rings. Kodi's ResetScreensaver deactivates an active screensaver, which would end the very
    window that sent it; the alarm wakes the screen itself (engine wake_screen -> WakeUp) and the service reopens a
    normal window for the ringing alarm (RingingOpener), which then holds the screensaver off as before."""
    if screensaver or not window_open:
        return False
    return (not is_playing) or ringing or _music_stays(playing_kind, aod_during_music)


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
