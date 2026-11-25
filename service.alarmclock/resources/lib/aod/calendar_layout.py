"""Pure layout maths of the calendar views: no Kodi, no clock, no I/O.

Everything the TV views decide lives here and is tested without Kodi: which text color a pill gets, how a title is
truncated, how many pills a month day shows and what "+N" says, the sliding 12 hour window of the day view, which
events sit side by side, where each pill goes in pixels, and how a row of pills (all-day events, the color key) is
laid out. The Kodi side (calendar_views.py) only applies the answers to controls.

Events are the dicts of resources/lib/calendar_cache.py (`feed_id`, `color`, `title`, `start`, `end` as naive local
ISO strings, `all_day`, an all-day `end` being exclusive). They are never changed here. Titles are cleaned of
control characters and truncated here; making them safe for a Kodi label (`[` and `]`) is the driver's job
(formats.neutralise_label).
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from resources.lib import calendar_cache
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import formats
from resources.lib.aod.calendar_geometry import Rect

ELLIPSIS = "…"
NO_TITLE = "(no title)"
BLACK_TEXT = "FF000000"
WHITE_TEXT = "FFFFFFFF"
_FALLBACK_RGB = (0xFF, 0xFF, 0xFF)
_HEX = re.compile(r"#?([0-9A-Fa-f]{6})")
_JUNK = re.compile(r"[\x00-\x20\x7f-\xa0]+")          # control characters and every kind of space become one space


# --- colors -----------------------------------------------------------------------------------------------------------

def parse_color(text: Any) -> Tuple[int, int, int]:
    """(r, g, b) of '#RRGGBB'; anything else is white (a pill is never left without a fill)."""
    if isinstance(text, str):
        found = _HEX.fullmatch(text.strip())
        if found:
            value = int(found.group(1), 16)
            return value >> 16 & 255, value >> 8 & 255, value & 255
    return _FALLBACK_RGB


def _linear(channel: int) -> float:
    c = channel / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb: Tuple[int, int, int]) -> float:
    """WCAG relative luminance, 0.0 (black) to 1.0 (white)."""
    r, gr, b = (_linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * gr + 0.0722 * b


def contrast_ratio(first: float, second: float) -> float:
    """WCAG contrast ratio of two luminances, 1.0 to 21.0."""
    hi, lo = max(first, second), min(first, second)
    return (hi + 0.05) / (lo + 0.05)


def text_color_for(fill: Any) -> str:
    """Black or white text (AARRGGBB), whichever contrasts better with the fill color ('#RRGGBB')."""
    lum = luminance(parse_color(fill))
    return BLACK_TEXT if contrast_ratio(lum, 0.0) >= contrast_ratio(1.0, lum) else WHITE_TEXT


def fill_color(color: Any) -> str:
    """The AARRGGBB tint for a '#RRGGBB' calendar color (opaque)."""
    r, gr, b = parse_color(color)
    return "FF%02X%02X%02X" % (r, gr, b)


# --- text -------------------------------------------------------------------------------------------------------------

def clean_text(text: Any) -> str:
    """The text on one line: control characters and runs of spaces become one space, the ends are trimmed."""
    if not isinstance(text, str):
        return ""
    return _JUNK.sub(" ", text).strip()


def truncate(text: Any, max_chars: int) -> str:
    """`text` cleaned and cut to at most `max_chars` characters, ending in an ellipsis when it was cut."""
    clean = clean_text(text)
    if max_chars <= 0:
        return ""
    if len(clean) <= max_chars:
        return clean
    if max_chars == 1:
        return ELLIPSIS
    return clean[:max_chars - 1].rstrip() + ELLIPSIS


def chars_for_width(width_px: int) -> int:
    """How many characters of the small font fit in `width_px` (a deliberately conservative estimate)."""
    return max(0, int(width_px) // g.CHAR_PX)


def clock_text(when: datetime, time_format: str) -> str:
    """The start time inside a pill: "09:30" (24h) or "9:30pm" (12h). Raises ValueError for an unknown format."""
    digits, suffix = formats.format_time(when, time_format, False)
    return digits + suffix.lower() if suffix else digits


def hour_label(when: datetime, time_format: str) -> str:
    """The label of an hour line: "09:00" (24h) or "9am" (12h)."""
    if time_format == "12h":
        return "%d%s" % (when.hour % 12 or 12, "am" if when.hour < 12 else "pm")
    if time_format == "24h":
        return "%02d:00" % when.hour
    raise ValueError("unknown time_format: %r" % (time_format,))


def parse_local(text: Any) -> Optional[datetime]:
    """A naive local datetime from the cache's ISO text, or None."""
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value.replace(tzinfo=None) if value.tzinfo is not None else value


def pill_label(event: Dict[str, Any], time_format: str, max_chars: int) -> str:
    """The text of an event pill: the title for an all-day event, "09:30 Title" for a timed one, at most `max_chars`
    long. The start time is never cut, the title is."""
    title = clean_text(event.get("title")) or NO_TITLE
    start = None if event.get("all_day") is True else parse_local(event.get("start"))
    if start is None:
        return truncate(title, max_chars)
    prefix = clock_text(start, time_format)
    room = max_chars - len(prefix) - 1
    if room < 1:
        return truncate(prefix, max_chars)
    return prefix + " " + truncate(title, room)


# --- the month view -----------------------------------------------------------------------------------------------------

def cap_events(events: Sequence[Any], cap: int) -> Tuple[List[Any], int]:
    """(the first `cap` events, how many more there are)."""
    cap = max(0, cap)
    return list(events[:cap]), max(0, len(events) - cap)


def _touches_month(event: Any, lo: datetime, hi: datetime) -> bool:
    if not isinstance(event, dict):
        return False
    start, end = parse_local(event.get("start")), parse_local(event.get("end"))
    if start is None or end is None:
        return False
    end = max(start, end)
    return (start < hi and end > lo) if end > start else lo <= start < hi


def month_days(cache: Dict[str, Any], year: int, month: int, cap: int = g.MONTH_CAP) -> Dict[int, Tuple[List[Dict[str, Any]], int]]:
    """For the month view: {day of month: (events shown as pills, number of further events)} for the days that have
    events. Order per day is the cache's (all-day first, then by start). The cache is scanned once for the month and
    `events_for_day` answers each day from that subset."""
    events = cache.get("events") if isinstance(cache, dict) else None
    if not isinstance(events, list):
        return {}
    days = calendar.monthrange(year, month)[1]
    lo = datetime.combine(date(year, month, 1), dtime.min)
    hi = lo + timedelta(days=days)
    subset = {"events": [e for e in events if _touches_month(e, lo, hi)]}
    out = {}                # type: Dict[int, Tuple[List[Dict[str, Any]], int]]
    for day in range(1, days + 1):
        found = calendar_cache.events_for_day(subset, date(year, month, day))
        if found:
            out[day] = cap_events(found, cap)
    return out


def month_pill_rect(index: int, slot: int) -> Rect:
    """The pill of the grid cell `index` (0..41), slot 0..MONTH_CAP-1 from the top."""
    row, column = divmod(index, g.COLUMNS)
    left = g.GRID_LEFT + g.CELL_WIDTH * column + g.PILL_INSET_X
    top = g.GRID_TOP + g.ROW_PITCH * row + g.NUM_HEIGHT + slot * (g.MONTH_PILL_H + g.PILL_GAP)
    return Rect(left, top, g.CELL_WIDTH - 2 * g.PILL_INSET_X, g.MONTH_PILL_H)


def text_rect(pill: Rect) -> Rect:
    """The label rectangle inside a pill (inset on both sides)."""
    return Rect(pill.left + g.PAD_X, pill.top, max(0, pill.width - 2 * g.PAD_X), pill.height)


# --- rows of pills (all-day events, color key) --------------------------------------------------------------------------------

@dataclass(frozen=True)
class RowItem:
    text: str
    pill: Rect


@dataclass(frozen=True)
class RowPlan:
    items: List[RowItem]
    hidden: int             # entries that did not fit (or were over the limit): shown as "+N"
    more_left: int          # where the "+N" label starts (right after the last pill)


def plan_row(labels: Iterable[Any], left: int, top: int, height: int, width: int, *, max_chars: int, limit: int,
             more_width: int, gap: int = g.ROW_GAP) -> RowPlan:
    """Lay `labels` out as pills in one row of `width` pixels. A pill is as wide as its (truncated) text; when they do
    not all fit, the last ones are left out and counted so a "+N" label fits after the last pill."""
    texts = [truncate(t, max_chars) for t in labels]
    over_limit = max(0, len(texts) - limit)
    texts = texts[:max(0, limit)]
    cap = max(2 * g.PAD_X + g.CHAR_PX, width - more_width - gap)
    widths = [min(cap, len(t) * g.CHAR_PX + 2 * g.PAD_X) for t in texts]

    def span(count: int) -> int:
        return sum(widths[:count]) + gap * max(0, count - 1)

    shown = len(texts)
    if over_limit or span(shown) > width:
        room = width - more_width - gap
        while shown > 0 and span(shown) > room:
            shown -= 1
    items = []
    offset = 0
    for text, w in zip(texts[:shown], widths[:shown]):
        items.append(RowItem(text, Rect(left + offset, top, w, height)))
        offset += w + gap
    return RowPlan(items, over_limit + len(texts) - shown, left + offset)


def plan_key(entries: Sequence[Tuple[str, str]]) -> RowPlan:
    """The color key row: each calendar's name in a pill. Names are shortened step by step until all of them fit."""
    names = [name for name, _ in entries]
    plan = RowPlan([], 0, g.KEY_LEFT)
    for chars in (g.KEY_MAX_CHARS, 16, 10, 6):
        plan = plan_row(names, g.KEY_LEFT, g.KEY_TOP, g.KEY_HEIGHT, g.KEY_WIDTH, max_chars=chars, limit=g.KEY_MAX,
                        more_width=0)
        if plan.hidden == 0:
            break
    return plan


def key_entries(feeds: Any) -> List[Tuple[str, str]]:
    """(name, color) of the enabled calendars for the color key; [] unless there are at least two. A feed's URL is
    never read."""
    out = []                # type: List[Tuple[str, str]]
    if not isinstance(feeds, list):
        return out
    for index, feed in enumerate(feeds):
        if not isinstance(feed, dict) or feed.get("enabled") is False:
            continue
        name = clean_text(feed.get("name")) or "Calendar %d" % (index + 1)
        color = feed.get("color")
        out.append((name, color if isinstance(color, str) else "#FFFFFF"))
    return out[:g.KEY_MAX] if len(out) >= 2 else []


# --- the day view -------------------------------------------------------------------------------------------------------------

def window_start(now: datetime) -> datetime:
    """Start of the timeline: one hour before the current minute (the window slides once a minute)."""
    return now.replace(second=0, microsecond=0) - timedelta(minutes=g.WINDOW_BEFORE)


def window_days(start: datetime, minutes: int = g.WINDOW_MINUTES) -> List[date]:
    """The local dates the window touches (two when it crosses midnight)."""
    last = start + timedelta(minutes=minutes) - timedelta(microseconds=1)
    days = [start.date()]
    if last.date() != start.date():
        days.append(last.date())
    return days


def all_day_events(cache: Dict[str, Any], day: date) -> List[Dict[str, Any]]:
    """The all-day events of one local date (the cache's order)."""
    return [e for e in calendar_cache.events_for_day(cache, day) if e.get("all_day") is True]


def window_events(cache: Dict[str, Any], start: datetime, minutes: int = g.WINDOW_MINUTES) -> List[Dict[str, Any]]:
    """The timed events that touch the window's dates, each once (an event over midnight is on both days)."""
    seen = set()            # type: set
    out = []                # type: List[Dict[str, Any]]
    for day in window_days(start, minutes):
        for event in calendar_cache.events_for_day(cache, day):
            if event.get("all_day") is True or id(event) in seen:
                continue
            seen.add(id(event))
            out.append(event)
    return out


def hour_marks(start: datetime, minutes: int = g.WINDOW_MINUTES) -> List[Tuple[datetime, int]]:
    """(the hour, minutes from the window start) of every full hour inside the window, at most HOUR_LABELS."""
    first = start.replace(minute=0, second=0, microsecond=0)
    if first < start:
        first += timedelta(hours=1)
    out = []                # type: List[Tuple[datetime, int]]
    mark = first
    while mark < start + timedelta(minutes=minutes) and len(out) < g.HOUR_LABELS:
        out.append((mark, int(round((mark - start).total_seconds() / 60.0))))
        mark += timedelta(hours=1)
    return out


@dataclass(frozen=True)
class TimedPill:
    event: Dict[str, Any]
    column: int             # 0-based, from the left
    columns: int            # side-by-side columns used by its cluster (1..columns cap): sets the pill's width
    start: float            # minutes from the window start, clipped to the window
    end: float              # at least `min_minutes` after `start`


@dataclass(frozen=True)
class DayPlan:
    pills: List[TimedPill]
    more: List[Tuple[float, int]]   # (minutes from the window start of the hour band, hidden event count), by time


class _Entry:
    __slots__ = ("event", "start", "end", "index")

    def __init__(self, event: Dict[str, Any], start: float, end: float, index: int) -> None:
        self.event, self.start, self.end, self.index = event, start, end, index


def _entry(event: Any, win_start: datetime, minutes: int, min_minutes: int, index: int) -> Optional[_Entry]:
    if not isinstance(event, dict) or event.get("all_day") is True:
        return None
    s, e = parse_local(event.get("start")), parse_local(event.get("end"))
    if s is None or e is None:
        return None
    real_lo = (s - win_start).total_seconds() / 60.0
    real_hi = (max(s, e) - win_start).total_seconds() / 60.0
    if real_lo >= minutes or not (real_hi > 0 or real_lo >= 0):
        return None                                         # after the window, or over before it began
    lo = max(real_lo, 0.0)
    length = max(min(max(real_hi, real_lo + min_minutes), float(minutes)) - lo, float(min_minutes))
    if lo + length > minutes:
        lo = minutes - length                               # keep the minimum height at the bottom edge
    return _Entry(event, lo, lo + length, index)


def plan_timed(events: Iterable[Any], win_start: datetime, *, minutes: int = g.WINDOW_MINUTES,
               columns: int = g.DAY_COLUMNS, min_minutes: int = g.MIN_PILL_MINUTES,
               limit: int = g.DAY_POOL) -> DayPlan:
    """Place the timed events of the window.

    An event is drawn from its start for its duration, but never shorter than `min_minutes` (a pill must hold one line
    of text), clipped to the window. Events whose DRAWN extents overlap form a cluster and sit side by side in up to
    `columns` columns (first free column, in start order); a cluster's pills share its width. Events that need a
    further column, and everything beyond `limit` pills, are not drawn: they are counted per hour band in `more`
    ("+N at that hour")."""
    entries = []
    for index, event in enumerate(events):
        entry = _entry(event, win_start, minutes, min_minutes, index)
        if entry is not None:
            entries.append(entry)
    entries.sort(key=lambda en: (en.start, en.end, en.index))

    placed = []             # type: List[Tuple[_Entry, int, int]]      (entry, column, columns of its cluster)
    hidden = []             # type: List[_Entry]
    cluster = []            # type: List[Tuple[_Entry, int]]
    column_ends = []        # type: List[float]
    cluster_end = 0.0

    def flush() -> None:
        used = min(len(column_ends), columns)
        for member, col in cluster:
            if col < columns:
                placed.append((member, col, used))
            else:
                hidden.append(member)

    for entry in entries:
        if cluster and entry.start >= cluster_end:
            flush()
            cluster, column_ends = [], []
        col = next((i for i, end in enumerate(column_ends) if end <= entry.start), len(column_ends))
        if col == len(column_ends):
            column_ends.append(entry.end)
        else:
            column_ends[col] = entry.end
        cluster.append((entry, col))
        cluster_end = max(cluster_end, entry.end) if len(cluster) > 1 else entry.end
    if cluster:
        flush()

    placed.sort(key=lambda item: (item[0].start, item[0].end, item[0].index))
    for entry, _, _ in placed[max(0, limit):]:
        hidden.append(entry)
    placed = placed[:max(0, limit)]

    bands = {}              # type: Dict[float, int]
    for entry in hidden:
        when = win_start + timedelta(minutes=entry.start)
        band = max(0.0, (when.replace(minute=0, second=0, microsecond=0) - win_start).total_seconds() / 60.0)
        bands[band] = bands.get(band, 0) + 1
    more = sorted(bands.items())[:g.MORE_LABELS]
    return DayPlan([TimedPill(en.event, col, used, en.start, en.end) for en, col, used in placed], more)


def timed_pill_rect(pill: TimedPill) -> Rect:
    """Pixel rectangle of a timed pill (a 1 px gap above and below separates neighbours)."""
    cols = max(1, pill.columns)
    width = (g.PILLS_WIDTH - g.COLUMN_GAP * (cols - 1)) // cols
    top = g.TL_TOP + int(round(pill.start * g.PX_PER_MINUTE)) + 1
    height = max(1, int(round((pill.end - pill.start) * g.PX_PER_MINUTE)) - 2)
    return Rect(g.PILLS_LEFT + pill.column * (width + g.COLUMN_GAP), top, width, height)


def line_y(minutes_from_start: float) -> int:
    """The y of a time that is `minutes_from_start` after the window start."""
    return g.TL_TOP + int(round(minutes_from_start * g.PX_PER_MINUTE))


def more_label_rect(minutes_from_start: float) -> Rect:
    """The "+N" label of an hour band, in the strip at the right end of the timeline, kept inside the timeline."""
    top = min(line_y(minutes_from_start), g.TL_BOTTOM - g.LINE_H)
    return Rect(g.PILLS_RIGHT, top, g.MORE_WIDTH, g.LINE_H)
