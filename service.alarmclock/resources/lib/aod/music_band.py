"""The music band: now-playing text and cover art at the bottom left of the AOD while audio plays (Task 24b).

Two parts:
 * `plan_band` is pure: music settings, the playing kind and the track in, a `BandView` (what to show) out;
 * `MusicBand` applies a view to the window's XML controls (group 9400 of aod.xml) and only touches Kodi when
   something changed, so a steady tick makes no control call (setting the same label again would restart its scroll). It reads the track through the injected
   `read_now_playing` (PlaybackReader.now_playing: read-only) at most once per `READ_SECONDS`, and only while the
   band is enabled, audio plays and no alarm rings.

The group lives inside root group 9000, so it is shifted by the burn-in offset together with all other XML
content, is dimmed by the dim overlay like it (in digital and custom mode the layer renderer's own overlay covers
it), and its `<visible>` condition hides it while an alarm rings. Nothing here fails the clock: every Kodi call is
guarded, a failure is logged once until it recovers, and the write is retried on the next tick.
"""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from typing import Callable, Optional, Set

from resources.lib import log
from resources.lib.aod import formats
from resources.lib.aod.music_settings import MusicSettings

ID_GROUP = 9400       # group: visible while the Window property `music_band` is true and no alarm rings
ID_COVER = 9401       # image: visible while the property `music_cover` is true
ID_TITLE = 9402       # label, bold (markup added here)
ID_LINE = 9403        # label: "artist - album"

# Geometry in root-group coordinates (1920x1080), inside the safe area x >= 96, y <= 1026, below y 930.
COVER_LEFT, COVER_TOP, COVER_SIZE = 96, 930, 80
TEXT_LEFT_WITH_COVER = COVER_LEFT + COVER_SIZE + 20     # 196
TEXT_LEFT = COVER_LEFT                                  # the text moves left when there is no cover
TEXT_WIDTH, LINE_HEIGHT = 460, 44                       # right edge 656: clear of the analog dial rim (x >= 661)
TITLE_TOP, LINE_TOP = 930, 974

TEXT_MAX_CHARS = 200  # safety cap on a text line handed to Kodi; normal text is passed whole and Kodi scrolls what does not fit
SCROLL_SPEED = 40     # label scroll speed in px/s (aod.xml `<scrollspeed>` of labels 9402 and 9403)
SCROLL_SUFFIX = "   \u2022   "   # gap between the end of a scrolling line and its restart (aod.xml `<scrollsuffix>`)
READ_SECONDS = 2.0    # now_playing is read at most this often


def _clip(text: str, limit: int = TEXT_MAX_CHARS) -> str:
    """Text for a Kodi label: brackets become parentheses (so a title can never inject label markup such as
    $INFO[...] or [COLOR]). The text is NOT shortened to the label width: the label scrolls what does not fit. Only an
    absurdly long value (above `limit`) is cut, with "..."."""
    text = formats.neutralise_label(text)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


@dataclass(frozen=True)
class BandView:
    visible: bool = False
    title: str = ""
    artist_line: str = ""
    cover: str = ""       # a Kodi image path, as read; "" shows no image


def plan_band(settings: MusicSettings, kind: Optional[str], now_playing) -> BandView:
    """What the band shows. Hidden unless the band is enabled, audio plays and the track has something to show."""
    if not settings.band_enabled or kind != "audio" or now_playing is None:
        return BandView()
    title = artist_line = cover = ""
    if settings.music_show_now_playing:
        if now_playing.title:
            title = _clip(now_playing.title)
            artist_line = _clip(" - ".join(p for p in (now_playing.artist, now_playing.album) if p))
        else:                                   # no title: artist (else album) leads in title style, album follows
            first, second = (list(p for p in (now_playing.artist, now_playing.album) if p) + ["", ""])[:2]
            title, artist_line = _clip(first), _clip(second)
    if settings.music_show_cover_art:
        cover = now_playing.art
    if not (title or artist_line or cover):
        return BandView()
    return BandView(True, title, artist_line, cover)


class MusicBand:
    def __init__(self, window, read_now_playing: Callable[[], object], clock: Callable[[], float] = time.monotonic):
        self._window = window
        self._read_now_playing = read_now_playing
        self._clock = clock
        self._failing: Set[str] = set()
        self._view = BandView()
        self._np = None
        self._np_at: Optional[float] = None
        self._forget(shown=False)

    def _forget(self, shown: Optional[bool]) -> None:
        """What the controls hold. `shown` False: known hidden (a fresh window); None: unknown (rebuilt window)."""
        self._prop_band: Optional[bool] = shown
        self._prop_cover: Optional[bool] = None
        self._title: Optional[str] = None
        self._line: Optional[str] = None
        self._cover: Optional[str] = None
        self._left: Optional[int] = None

    # --- per tick ----------------------------------------------------------------------------------------

    def tick(self, settings: MusicSettings, kind: Optional[str], ringing: bool) -> None:
        """Read the track when due and apply the plan; never raises."""
        try:
            np = None
            if settings.band_enabled and kind == "audio" and not ringing:
                now = self._clock()
                if self._np_at is None or not 0 <= now - self._np_at < READ_SECONDS:
                    self._np_at = now
                    self._np = self._read()
                np = self._np
            else:
                self._np, self._np_at = None, None
            self._apply(plan_band(settings, kind, np))
        except Exception:  # noqa: BLE001
            log.error("AOD music band tick failed: %s", traceback.format_exc())

    def reset(self) -> None:
        """The window's controls may have been rebuilt: forget what they hold and draw the current view again."""
        self._forget(shown=None)
        try:
            self._apply(self._view)
        except Exception:  # noqa: BLE001
            log.error("AOD music band reset failed: %s", traceback.format_exc())

    # --- internals ---------------------------------------------------------------------------------------

    def _read(self):
        try:
            return self._read_now_playing()
        except Exception as exc:  # noqa: BLE001
            log.debug("music band: now-playing read failed: %r", exc)
            return None

    def _guard(self, key: str, fn: Callable[[], None]) -> bool:
        """Run one Kodi write; False (logged once per key until it works again) when it failed."""
        try:
            fn()
        except Exception:  # noqa: BLE001
            if key not in self._failing:
                self._failing.add(key)
                log.error("AOD music band %s failed: %s", key, traceback.format_exc())
            return False
        self._failing.discard(key)
        return True

    def _set_prop(self, key: str, value: bool) -> bool:
        return self._guard("property " + key, lambda: self._window.setProperty(key, "true" if value else ""))

    def _apply(self, view: BandView) -> None:
        self._view = view
        win = self._window
        if view.visible:
            has_cover = bool(view.cover)
            if has_cover and view.cover != self._cover:
                if self._guard("cover", lambda: win.getControl(ID_COVER).setImage(view.cover)):
                    self._cover = view.cover
            if view.title != self._title:
                text = "[B]%s[/B]" % view.title if view.title else ""
                if self._guard("title", lambda: win.getControl(ID_TITLE).setLabel(text)):
                    self._title = view.title
            if view.artist_line != self._line:
                if self._guard("line", lambda: win.getControl(ID_LINE).setLabel(view.artist_line)):
                    self._line = view.artist_line
            left = TEXT_LEFT_WITH_COVER if has_cover else TEXT_LEFT
            if left != self._left:
                def move() -> None:
                    win.getControl(ID_TITLE).setPosition(left, TITLE_TOP)
                    win.getControl(ID_LINE).setPosition(left, LINE_TOP)
                if self._guard("text position", move):
                    self._left = left
            if has_cover != self._prop_cover and self._set_prop("music_cover", has_cover):
                self._prop_cover = has_cover
        if view.visible != self._prop_band and self._set_prop("music_band", view.visible):
            self._prop_band = view.visible
