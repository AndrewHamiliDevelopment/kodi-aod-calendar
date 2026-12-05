"""Pure layout maths of the calendar views: no Kodi, no clock, no I/O.

Everything the TV views decide lives here and is tested without Kodi: which text color a pill gets, how a title is
truncated, how many pills a month day shows and what "+N" says, the sliding 12 hour window of the day view, the fitted
time range and the day columns of the week view, which events sit side by side, where each pill goes in pixels, and how
a row of pills (all-day events, the color key) is laid out. The Kodi side (calendar_views.py) only applies the answers to controls.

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


def luminance(rgb: Tuple[float, float, float]) -> float:
    """WCAG relative luminance, 0.0 (black) to 1.0 (white)."""
    r, gr, b = (_linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * gr + 0.0722 * b


def contrast_ratio(first: float, second: float) -> float:
    """WCAG contrast ratio of two luminances, 1.0 to 21.0."""
    hi, lo = max(first, second), min(first, second)
    return (hi + 0.05) / (lo + 0.05)


def clamp_dim(dim: Any) -> float:
    """The dim level (0.0 none, 1.0 black) as a float in 0..1; anything that is not a number is 0.0."""
    if isinstance(dim, bool) or not isinstance(dim, (int, float)) or dim != dim:
        return 0.0
    return min(1.0, max(0.0, float(dim)))


def text_color_for(fill: Any, dim: Any = 0.0) -> str:
    """Black or white text (AARRGGBB) for a pill of `fill` ('#RRGGBB'), whichever has the better WCAG contrast AS SEEN.

    The AOD dim overlay (a black image over the whole window, alpha = dim level) multiplies every channel of what is
    under it by k = 1 - dim, the pill and the text alike. So the contrast is measured between the pill as it appears
    (each channel of the fill times k) and the text as it appears (black stays black, white becomes (255k, 255k,
    255k)); black wins ties. With dim 0 this is the plain contrast against the fill (backwards compatible)."""
    k = 1.0 - clamp_dim(dim)
    pill = luminance(tuple(c * k for c in parse_color(fill)))
    white = luminance((255.0 * k,) * 3)
    return BLACK_TEXT if contrast_ratio(pill, 0.0) >= contrast_ratio(white, pill) else WHITE_TEXT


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


def half_label(when: datetime, time_format: str) -> str:
    """The label of a half-hour line: "09:30" (24h) or "9:30am" (12h), the hour label's style with the minutes."""
    if time_format == "12h":
        return "%d:30%s" % (when.hour % 12 or 12, "am" if when.hour < 12 else "pm")
    if time_format == "24h":
        return "%02d:30" % when.hour
    raise ValueError("unknown time_format: %r" % (time_format,))


def half_labels_shown(px_per_minute: float) -> bool:
    """Whether the :30 labels are drawn at this scale: only when a half hour is at least HALF_LABEL_MIN_PX tall
    (otherwise they would crowd the hour labels). The :30 LINES are always drawn. The day view (1 px/min = 30 px) always
    shows them; the week view shows them for ranges up to 12 h (692 px / 720 min * 30 = 28.8 px) and not from 12.5 h."""
    return px_per_minute * 30.0 >= g.HALF_LABEL_MIN_PX - 1e-9


def shown_level(tint: str, dim: Any = 0.0) -> int:
    """The grey level (0-255) a white AARRGGBB tint reaches on a black background under the dim overlay: the tint's
    alpha times (1 - dim). Used to choose and test the grid tints (at dim 0.6, 26FFFFFF shows as 15)."""
    return int(round(int(tint[:2], 16) * (1.0 - clamp_dim(dim))))


def parse_local(text: Any) -> Optional[datetime]:
    """A naive local datetime from the cache's ISO text, or None."""
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value.replace(tzinfo=None) if value.tzinfo is not None else value


def pill_label(event: Dict[str, Any], time_format: str, max_chars: int, min_title: int = 1) -> str:
    """The text of an event pill: the title for an all-day event, "09:30 Title" for a timed one, at most `max_chars`
    long. The start time is never cut, the title is; when fewer than `min_title` characters of the title would fit,
    the title is left out and only the time is shown (a narrow pill)."""
    title = clean_text(event.get("title")) or NO_TITLE
    start = None if event.get("all_day") is True else parse_local(event.get("start"))
    if start is None:
        return truncate(title, max_chars)
    prefix = clock_text(start, time_format)
    room = max_chars - len(prefix) - 1
    if room < max(1, min_title):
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
    """The label rectangle of a pill: inset on both sides and TEXT_NUDGE_Y higher than the pill, so the centred line
    leaves room under descenders (the label has no background, so it may reach above the pill)."""
    return Rect(pill.left + g.PAD_X, pill.top - g.TEXT_NUDGE_Y, max(0, pill.width - 2 * g.PAD_X), pill.height)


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


# --- the "Updated" stamp ---------------------------------------------------------------------------------------------------

def parse_stamp(value: Any) -> Optional[datetime]:
    """A feed's `last_ok` (naive local ISO text) as a datetime; None for anything else, a time zone included."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is None else None


def stamp_from_cache(cache: Any) -> Tuple[Optional[datetime], int]:
    """(newest `last_ok`, feeds whose latest attempt failed) from the cache document's feed list: what the TV shows
    after a restart, until the service publishes its first live summary. Anything unreadable counts as nothing."""
    feeds = cache.get("feeds") if isinstance(cache, dict) else None
    newest, failing = None, 0               # type: Optional[datetime], int
    for feed in feeds if isinstance(feeds, list) else []:
        if not isinstance(feed, dict):
            continue
        stamp = parse_stamp(feed.get("last_ok"))
        if stamp is not None and (newest is None or stamp > newest):
            newest = stamp
        if feed.get("last_error"):
            failing += 1
    return newest, failing


def stamp_text(last_ok: Optional[datetime], failing: int, now: datetime, time_format: str,
               names: Optional[formats.Names] = None) -> Tuple[str, str]:
    """(text, warn_text) of the "Updated" label under the calendar: "Updated 09:29", or "Updated Wed 09:29" when the poll
    was not today, in the calendar's 12h/24h format; and, when `failing` feeds failed their latest attempt, " · 1 calendar
    not updating" (" · N calendars not updating") as the second part, which the driver draws in red. ("", "") when
    there is no stamp yet, which hides the label (the warning is not shown alone). Neither part can hold Kodi label
    markup: `stamp_markup` is the one place that adds it."""
    if not isinstance(last_ok, datetime):
        return "", ""
    digits, suffix = formats.format_time(last_ok, time_format, False)
    clock = digits + (" " + suffix if suffix else "")
    if last_ok.date() == now.date():
        text = "Updated " + clock
    else:
        weekday = formats.neutralise_label((names or formats.ENGLISH).weekday_short(last_ok.weekday()))
        text = "Updated %s %s" % (weekday, clock)
    count = failing if isinstance(failing, int) and not isinstance(failing, bool) else 0
    if count <= 0:
        return text, ""
    return text, " \u00b7 %d calendar%s not updating" % (count, "" if count == 1 else "s")


def stamp_markup(text: str, warn_text: str) -> str:
    """The label string for the two parts: the warning in red. "" when there is no text."""
    if not text:
        return ""
    if not warn_text:
        return text
    return "%s[COLOR %s]%s[/COLOR]" % (text, g.STAMP_WARN_COLOR, warn_text)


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


def _marks(start: datetime, minutes: float, minute: int, limit: int, inclusive: bool) -> List[Tuple[datetime, int]]:
    first = start.replace(minute=minute, second=0, microsecond=0)
    if first < start:
        first += timedelta(hours=1)
    end = start + timedelta(minutes=minutes)
    out = []                # type: List[Tuple[datetime, int]]
    mark = first
    while (mark <= end if inclusive else mark < end) and len(out) < limit:
        out.append((mark, int(round((mark - start).total_seconds() / 60.0))))
        mark += timedelta(hours=1)
    return out


def hour_marks(start: datetime, minutes: float = g.WINDOW_MINUTES, limit: int = g.HOUR_LABELS,
               inclusive: bool = False) -> List[Tuple[datetime, int]]:
    """(the hour, minutes from the window start) of every full hour inside the window, at most `limit`. `inclusive`
    also marks an hour that falls exactly on the end of the window (the week view's closing line)."""
    return _marks(start, minutes, 0, limit, inclusive)


def half_marks(start: datetime, minutes: float = g.WINDOW_MINUTES, limit: int = g.HALF_LINES,
               inclusive: bool = False) -> List[Tuple[datetime, int]]:
    """(the time, minutes from the window start) of every half hour (:30) inside the window, at most `limit`."""
    return _marks(start, minutes, 30, limit, inclusive)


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


def plan_timed(events: Iterable[Any], win_start: datetime, *, minutes: float = g.WINDOW_MINUTES,
               columns: int = g.DAY_COLUMNS, min_minutes: float = g.MIN_PILL_MINUTES,
               limit: int = g.DAY_POOL, more_limit: int = g.MORE_LABELS) -> DayPlan:
    """Place the timed events of the window.

    An event is drawn from its start for its duration, but never shorter than `min_minutes` (a pill must hold one line
    of text), clipped to the window. Events whose DRAWN extents overlap form a cluster and sit side by side in up to
    `columns` columns (first free column, in start order); a cluster's pills share its width. Events that need a
    further column, and everything beyond `limit` pills, are not drawn: they are counted per hour band in `more`
    ("+N at that hour"); more than `more_limit` hour bands merge their counts into the last label. Day and week views
    share this: the day view passes its 12 hour window, the week view one day's fitted range and its own column count."""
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
    more = sorted(bands.items())
    if len(more) > max(0, more_limit):
        keep = max(0, more_limit - 1)
        more = more[:keep] + ([(more[keep][0], sum(count for _, count in more[keep:]))] if more_limit > 0 else [])
    return DayPlan([TimedPill(en.event, col, used, en.start, en.end) for en, col, used in placed], more)


def timed_pill_rect(pill: TimedPill, *, left: int = g.PILLS_LEFT, width: int = g.PILLS_WIDTH, top: int = g.TL_TOP,
                    px_per_minute: float = g.PX_PER_MINUTE) -> Rect:
    """Pixel rectangle of a timed pill in an area `width` wide whose time axis starts at `top` (a 1 px gap above and
    below separates neighbours; a pill at the minimum height, PILL_MIN_H, fills its extent and has no gap).
    Defaults are the day view's; the week view passes its day column and scale."""
    cols = max(1, pill.columns)
    each = (width - g.COLUMN_GAP * (cols - 1)) // cols
    first = top + int(round(pill.start * px_per_minute))
    extent = int(round((pill.end - pill.start) * px_per_minute))
    floor = min(g.PILL_MIN_H, extent) if extent >= g.PILL_MIN_H - 1 else 0          # a minimum pill is a full PILL_MIN_H
    height = max(1, extent - 2, floor)
    y = min(first + 1, first + extent - height)         # a minimum-height pill has no gap (it must not pass its end)
    return Rect(left + pill.column * (each + g.COLUMN_GAP), y, each, height)


def line_y(minutes_from_start: float, top: int = g.TL_TOP, px_per_minute: float = g.PX_PER_MINUTE) -> int:
    """The y of a time that is `minutes_from_start` after the start of an axis that begins at `top`."""
    return top + int(round(minutes_from_start * px_per_minute))


def more_label_rect(minutes_from_start: float) -> Rect:
    """The "+N" label of an hour band, in the strip at the right end of the timeline, kept inside the timeline."""
    top = min(line_y(minutes_from_start), g.TL_BOTTOM - g.LINE_H)
    return Rect(g.PILLS_RIGHT, top, g.MORE_WIDTH, g.LINE_H)


# --- the week view ------------------------------------------------------------------------------------------------------------
# The week shows seven day columns under one shared time axis. The axis (the visible range) is fitted to the week's timed
# events; each day is then planned like the day view's window (plan_timed) with that day's midnight plus the range start as
# the window start, the range as its length and WEEK_DAY_COLUMNS columns.

def _floor_step(minutes: float, step: int = g.WEEK_STEP) -> int:
    return int(minutes // step) * step


def _ceil_step(minutes: float, step: int = g.WEEK_STEP) -> int:
    return -int(-minutes // step) * step


def timed_events(events: Iterable[Any]) -> List[Dict[str, Any]]:
    """The timed (not all-day) events of a list, in order."""
    return [e for e in events if isinstance(e, dict) and e.get("all_day") is not True]


def week_range(days: Sequence[date], timed_by_day: Sequence[Sequence[Any]]) -> Tuple[int, int]:
    """The visible time range of the week as (start, end) in minutes after midnight, both on the half hour.

    It runs from the earliest start to the latest end of the week's timed events, each clipped to its own day (an event
    over midnight counts to 24:00 on the first day and from 00:00 on the next), rounded out to the half hour. It is at
    least WEEK_MIN_MINUTES (8 h) long: a shorter span is expanded around the events (centred, then kept inside 00:00 to
    24:00). A week without timed events shows WEEK_DEFAULT_RANGE (08:00 to 18:00). The longest range is 24 h."""
    lo_all, hi_all = None, None
    for day, events in zip(days, timed_by_day):
        day_start = datetime.combine(day, dtime.min)
        day_end = day_start + timedelta(days=1)
        for event in events:
            start, end = parse_local(event.get("start")), parse_local(event.get("end"))
            if start is None or end is None:
                continue
            first, last = max(start, day_start), min(max(start, end), day_end)
            lo = (first - day_start).total_seconds() / 60.0
            hi = max((last - day_start).total_seconds() / 60.0, lo + 1.0)
            lo_all = lo if lo_all is None else min(lo_all, lo)
            hi_all = hi if hi_all is None else max(hi_all, hi)
    if lo_all is None or hi_all is None:
        return g.WEEK_DEFAULT_RANGE
    lo, hi = _floor_step(lo_all), min(_ceil_step(hi_all), 24 * 60)
    if hi - lo < g.WEEK_MIN_MINUTES:
        lo = _floor_step((lo + hi) / 2.0 - g.WEEK_MIN_MINUTES / 2.0)
        hi = lo + g.WEEK_MIN_MINUTES
        if lo < 0:
            lo, hi = 0, g.WEEK_MIN_MINUTES
        elif hi > 24 * 60:
            lo, hi = 24 * 60 - g.WEEK_MIN_MINUTES, 24 * 60
    return lo, hi


def week_scale(lo: int, hi: int) -> float:
    """Pixels per minute of the week grid: its fixed height divided by the visible range."""
    return g.WEEK_GRID_H / float(max(1, hi - lo))


def week_min_minutes(px_per_minute: float) -> float:
    """The shortest drawn pill (MIN_EXTENT_PX) in minutes at this scale."""
    return g.MIN_EXTENT_PX / px_per_minute


def week_column_left(index: int) -> int:
    return g.WEEK_GRID_LEFT + g.WEEK_COL_W * index


def week_area(index: int, with_more: bool = False) -> Tuple[int, int]:
    """(left, width) of the area the timed pills of a day column use; narrower when the column has a "+N" strip."""
    width = g.WEEK_COL_W - 2 * g.WEEK_COL_INSET - (g.WEEK_MORE_W if with_more else 0)
    return week_column_left(index) + g.WEEK_COL_INSET, width


def week_day_plan(events: Iterable[Any], day: date, lo: int, hi: int) -> DayPlan:
    """The timed events of one day placed in the fitted range."""
    start = datetime.combine(day, dtime.min) + timedelta(minutes=lo)
    return plan_timed(timed_events(events), start, minutes=hi - lo, columns=g.WEEK_DAY_COLUMNS,
                      min_minutes=week_min_minutes(week_scale(lo, hi)), limit=g.WEEK_DAY_POOL,
                      more_limit=g.WEEK_MORE_PER_DAY)


def week_pill_rect(pill: TimedPill, index: int, lo: int, hi: int, with_more: bool = False) -> Rect:
    left, width = week_area(index, with_more)
    return timed_pill_rect(pill, left=left, width=width, top=g.WEEK_GRID_TOP, px_per_minute=week_scale(lo, hi))


def week_line_y(minutes_from_start: float, lo: int, hi: int) -> int:
    return line_y(minutes_from_start, g.WEEK_GRID_TOP, week_scale(lo, hi))


def week_more_rect(index: int, minutes: float, lo: int, hi: int) -> Rect:
    """The "+N" label of an hour band in a day column: in the strip at the column's right end, inside the grid."""
    top = min(week_line_y(minutes, lo, hi), g.WEEK_GRID_BOTTOM - g.LINE_H)
    return Rect(week_column_left(index) + g.WEEK_COL_W - g.WEEK_COL_INSET - g.WEEK_MORE_W, top, g.WEEK_MORE_W, g.LINE_H)


def week_now_rect(index: int, now: datetime, lo: int, hi: int) -> Optional[Rect]:
    """The red line across today's column, or None when now is outside the visible range."""
    minute = now.hour * 60 + now.minute
    if not lo <= minute <= hi:
        return None
    return Rect(week_column_left(index), week_line_y(minute - lo, lo, hi) - g.NOW_HEIGHT // 2, g.WEEK_COL_W,
                g.NOW_HEIGHT)


def week_today_rect(index: int) -> Rect:
    """The highlight behind today's column, from its header down to the bottom of the grid."""
    return Rect(week_column_left(index) + g.WEEK_COL_INSET, g.WEEK_HEAD_TOP, g.WEEK_COL_W - 2 * g.WEEK_COL_INSET,
                g.WEEK_GRID_BOTTOM - g.WEEK_HEAD_TOP)


def week_head_rect(index: int) -> Rect:
    return Rect(week_column_left(index), g.WEEK_HEAD_TOP, g.WEEK_COL_W, g.WEEK_HEAD_H)


def week_marker_rect(index: int) -> Rect:
    """The amber alarm-day square at the right end of a day header."""
    return Rect(week_column_left(index) + g.WEEK_COL_W - g.WEEK_COL_INSET - 4 - g.WEEK_MARKER_SIZE,
                g.WEEK_HEAD_TOP + (g.WEEK_HEAD_H - g.WEEK_MARKER_SIZE) // 2, g.WEEK_MARKER_SIZE, g.WEEK_MARKER_SIZE)


def week_all_day(events: Sequence[Any], index: int) -> Tuple[Optional[RowItem], int]:
    """The all-day pill of a day column and the number of further all-day events ("+N"). The pill leaves room for the
    "+N" label when there is one."""
    shown = [e for e in events if isinstance(e, dict) and e.get("all_day") is True]
    if not shown:
        return None, 0
    extra = len(shown) - 1
    left, width = week_area(index, extra > 0)
    rect = Rect(left, g.WEEK_ALLDAY_TOP, width, g.WEEK_ALLDAY_H)
    text = truncate(shown[0].get("title") or NO_TITLE, chars_for_width(text_rect(rect).width))
    return RowItem(text, rect), extra


def week_all_day_more_rect(index: int) -> Rect:
    return Rect(week_column_left(index) + g.WEEK_COL_W - g.WEEK_COL_INSET - g.WEEK_MORE_W, g.WEEK_ALLDAY_TOP,
                g.WEEK_MORE_W, g.WEEK_ALLDAY_H)


def week_range_text(days: Sequence[date], names: Any) -> str:
    """"23 – 29 November" within one month, "30 Nov – 6 Dec" across two (localized names from `names`)."""
    first, last = days[0], days[-1]
    if (first.year, first.month) == (last.year, last.month):
        return "%s – %s" % (formats.format_date(first, "d", names), formats.format_date(last, "d MMMM", names))
    return "%s – %s" % (formats.format_date(first, "d MMM", names), formats.format_date(last, "d MMM", names))


def week_title(days: Sequence[date], names: Any, first_day: str, show_number: bool) -> str:
    """The header's date text: the range, plus "Week 48" (ISO) when wanted and the week starts on Monday."""
    text = week_range_text(days, names)
    if show_number and first_day == "mon":
        text += "  ·  Week %d" % days[0].isocalendar()[1]
    return text


def week_head_text(day: date, names: Any) -> str:
    """"Mon 23" above a day column."""
    return formats.format_date(day, "ddd d", names)
