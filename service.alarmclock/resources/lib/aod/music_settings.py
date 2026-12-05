"""The three music options of the add-on settings, read fresh and cheaply (no player access).

The settings are the one source of truth: Kodi's settings dialog and the web UI (`/api/music`) edit the same ids.
The AOD process and the service read them through a FRESH `xbmcaddon.Addon()` (a long-lived Addon caches its
values), at most once per `CACHE_SECONDS`, three boolean reads each. Reading never raises: a value that is
missing or not a boolean uses its default, and an Addon that cannot be made keeps the last values read. Kodi raises RuntimeError("Unknown addon id") for an add-on
that is disabled or being replaced (an upgrade): that is an expected state, logged as one warning line (no traceback).
"""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from typing import Callable, Optional

from resources.lib import log

CACHE_SECONDS = 2.0


@dataclass(frozen=True)
class MusicSettings:
    aod_during_music: bool = False        # master switch: the AOD may open and stay while audio plays
    music_show_now_playing: bool = True   # title, artist and album in the band
    music_show_cover_art: bool = False    # the cover image in the band

    KEYS = ("aod_during_music", "music_show_now_playing", "music_show_cover_art")

    @property
    def band_enabled(self) -> bool:
        """The music band may show: the master switch is on and at least one of text and cover is wanted."""
        return self.aod_during_music and (self.music_show_now_playing or self.music_show_cover_art)


DEFAULTS = {key: getattr(MusicSettings(), key) for key in MusicSettings.KEYS}


def _default_addon():
    import xbmcaddon
    return xbmcaddon.Addon()


class MusicSettingsReader:
    def __init__(self, addon_factory: Optional[Callable[[], object]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._factory = addon_factory if addon_factory is not None else _default_addon
        self._clock = clock
        self._value = MusicSettings()
        self._at: Optional[float] = None
        self._failing = False

    def read(self) -> MusicSettings:
        """The current settings (cached for CACHE_SECONDS); never raises."""
        now = self._clock()
        if self._at is not None and 0 <= now - self._at < CACHE_SECONDS:
            return self._value
        self._at = now
        try:
            addon = self._factory()
            values = {}
            for key in MusicSettings.KEYS:
                try:
                    raw = addon.getSettingBool(key)
                except Exception:  # noqa: BLE001  (an unknown id or wrong type: that one value uses its default)
                    raw = None
                values[key] = raw if isinstance(raw, bool) else DEFAULTS[key]
            self._value = MusicSettings(**values)
            self._failing = False
        except RuntimeError as exc:  # noqa: BLE001  (Kodi: the add-on is not available, e.g. disabled during an upgrade)
            if not self._failing:
                self._failing = True
                log.warning("cannot read the music settings, the add-on is not available: %s", exc)
        except Exception:  # noqa: BLE001
            if not self._failing:
                self._failing = True
                log.error("cannot read the music settings: %s", traceback.format_exc())
        return self._value
