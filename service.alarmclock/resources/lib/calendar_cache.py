"""The calendar event cache: the one file the service writes and the calendar display reads.

`<profile>/calendar_cache.json` is replaced atomically (a reader sees the old file or the new one, never half of
one), compact JSON, UTF-8:

    {"version": 1,
     "generated_at": "2026-11-26T09:30:00",                      # device local time, no offset
     "feeds":  [{"id": "...", "name": "Work", "color": "#4FC3F7",
                 "last_ok": "2026-11-26T09:29:58" | null, "last_error": "HTTP 404" | null, "event_count": 12}],
     "events": [{"feed_id": "...", "color": "#4FC3F7", "title": "Standup",
                 "start": "2026-11-26T10:00:00", "end": "2026-11-26T10:15:00", "all_day": false}]}

Times are device local, without an offset. An all-day event starts at 00:00 of its first day and its `end` is 00:00
of the day after its last day (exclusive). Only enabled feeds appear; a feed that was removed or disabled disappears
with its events. `title` can be empty and can hold `[` and `]`: the display must make it safe for Kodi labels.

The service and the display run in different processes, so the file is the channel. The display reads it with
`CacheReader` (re-reads only when the file was replaced) and answers its questions with the pure helpers
`events_for_day` and `month_summary`. Nothing here needs Kodi, and nothing here raises: a missing or damaged
file reads as an empty cache.
"""
from __future__ import annotations

import calendar
import json
import os
import re
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from resources.lib import config

CACHE_FILE = "calendar_cache.json"
CACHE_VERSION = 1
MAX_CACHE_BYTES = 32 * 1024 * 1024      # a larger file is not read (a damaged or hostile file)
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def cache_path(data_dir: str) -> str:
    return os.path.join(data_dir, CACHE_FILE)


def empty_cache() -> Dict[str, Any]:
    return {"version": CACHE_VERSION, "generated_at": None, "feeds": [], "events": []}


# --- build and write (service side) ------------------------------------------------------------------

def build_cache(feeds: List[Dict[str, Any]], events_by_feed: Dict[str, List[Dict[str, Any]]],
                generated_at: str) -> Dict[str, Any]:
    """The cache document. `feeds` are `{id, name, color, last_ok, last_error}` in display order; each feed's events
    (`{title, start, end, all_day}`) are tagged with the feed id and its current color. Sorted by start."""
    out_feeds = []          # type: List[Dict[str, Any]]
    events = []             # type: List[Dict[str, Any]]
    for feed in feeds:
        own = events_by_feed.get(feed["id"], [])
        out_feeds.append({"id": feed["id"], "name": feed["name"], "color": feed["color"],
                          "last_ok": feed.get("last_ok"), "last_error": feed.get("last_error"),
                          "event_count": len(own)})
        for ev in own:
            events.append({"feed_id": feed["id"], "color": feed["color"], "title": ev["title"], "start": ev["start"],
                           "end": ev["end"], "all_day": bool(ev["all_day"])})
    events.sort(key=lambda e: (e["start"], e["end"], e["title"], e["feed_id"]))
    return {"version": CACHE_VERSION, "generated_at": generated_at, "feeds": out_feeds, "events": events}


def write_cache(path: str, cache: Dict[str, Any]) -> None:
    """Atomic compact write (temp file, fsync, rename). Raises OSError on failure: the caller logs it."""
    config.atomic_write_json(path, cache, indent=None)


# --- read (display side) --------------------------------------------------------------------------------

def _local(text: Any) -> Optional[datetime]:
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value if value.tzinfo is None else value.replace(tzinfo=None)


def _clean_event(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    start, end = _local(raw.get("start")), _local(raw.get("end"))
    feed_id, color, title = raw.get("feed_id"), raw.get("color"), raw.get("title", "")
    if (start is None or end is None or not isinstance(feed_id, str) or not isinstance(title, str)
            or not isinstance(color, str) or not _COLOR.fullmatch(color) or not isinstance(raw.get("all_day"), bool)):
        return None
    return {"feed_id": feed_id, "color": color.upper(), "title": title, "start": raw["start"], "end": raw["end"],
            "all_day": raw["all_day"]}


def _clean_feed(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
        return None
    color = raw.get("color")
    count = raw.get("event_count")
    return {"id": raw["id"], "name": raw["name"] if isinstance(raw.get("name"), str) else "",
            "color": color.upper() if isinstance(color, str) and _COLOR.fullmatch(color) else "#FFFFFF",
            "last_ok": raw["last_ok"] if isinstance(raw.get("last_ok"), str) else None,
            "last_error": raw["last_error"] if isinstance(raw.get("last_error"), str) else None,
            "event_count": count if isinstance(count, int) and not isinstance(count, bool) else 0}


def normalize_cache(data: Any) -> Optional[Dict[str, Any]]:
    """A cleaned copy of a parsed cache document, or None when it is not one (wrong shape or a newer version).
    Entries that are malformed are left out."""
    if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
        return None
    feeds_in, events_in = data.get("feeds"), data.get("events")
    if not isinstance(feeds_in, list) or not isinstance(events_in, list):
        return None
    generated = data.get("generated_at")
    return {"version": CACHE_VERSION,
            "generated_at": generated if isinstance(generated, str) else None,
            "feeds": [f for f in (_clean_feed(x) for x in feeds_in) if f is not None],
            "events": [e for e in (_clean_event(x) for x in events_in) if e is not None]}


def read_cache(path: str) -> Optional[Dict[str, Any]]:
    """The cache in `path`, cleaned; None when the file is missing, too big, unreadable or not a cache."""
    try:
        if os.path.getsize(path) > MAX_CACHE_BYTES:
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return normalize_cache(json.load(fh))
    except Exception:  # noqa: BLE001  (missing, unreadable, bad JSON, bad UTF-8, too deep ...)
        return None


def cache_signature(path: str) -> Optional[Tuple[int, int, int]]:
    """Changes whenever the file is replaced (mtime, size and inode); None when there is no file."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


class CacheReader:
    """What the display holds: the last good cache, re-read only when the file was replaced.

    `poll()` is cheap (one `stat`) and is meant for the display's once-per-second tick; it returns True when the file was
    replaced since the last call (the first call returns True). A missing file is an empty cache; a damaged file keeps
    the last good one. Never raises."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._sig = None        # type: Optional[Tuple[int, int, int]]
        self._seen = False
        self._cache = empty_cache()

    @property
    def cache(self) -> Dict[str, Any]:
        return self._cache

    def poll(self) -> bool:
        try:
            sig = cache_signature(self._path)
            if self._seen and sig == self._sig:
                return False
            self._seen, self._sig = True, sig
            if sig is None:
                self._cache = empty_cache()
                return True
            fresh = read_cache(self._path)
            if fresh is None:
                return False            # damaged: keep what is shown (the file is read again once it is replaced)
            self._cache = fresh
            return True
        except Exception:  # noqa: BLE001
            return False


# --- questions the display asks ---------------------------------------------------------------------------

def _span(event: Dict[str, Any]) -> Optional[Tuple[datetime, datetime]]:
    start, end = _local(event.get("start")), _local(event.get("end"))
    if start is None or end is None:
        return None
    return start, max(start, end)


def _touches(start: datetime, end: datetime, day_start: datetime, day_end: datetime) -> bool:
    if end > start:
        return start < day_end and end > day_start
    return day_start <= start < day_end          # a zero-length event belongs to the day it starts


def events_for_day(cache: Dict[str, Any], day: date) -> List[Dict[str, Any]]:
    """The events that touch the local date `day`, all-day ones first, then by start time (then end, then title).
    A multi-day event is in the list of every day it covers. The dicts are the cache's own: do not change them."""
    found = []              # type: List[Tuple[Tuple[Any, ...], Dict[str, Any]]]
    events = cache.get("events", []) if isinstance(cache, dict) else []
    if not isinstance(events, list):
        return []
    day_start = datetime.combine(day, dtime.min)
    day_end = day_start + timedelta(days=1)
    for event in events:
        try:
            span = _span(event)
            if span is None or not _touches(span[0], span[1], day_start, day_end):
                continue
            found.append(((0 if event.get("all_day") is True else 1, span[0], span[1], str(event.get("title", ""))),
                          event))
        except Exception:  # noqa: BLE001  (a malformed entry is left out)
            continue
    found.sort(key=lambda item: item[0])
    return [event for _, event in found]


def month_summary(cache: Dict[str, Any], year: int, month: int, max_colors: int = 3) -> Dict[int, List[str]]:
    """For a month view: `{day of month: [feed colors]}` for the days that have events, each color once, in feed
    order, at most `max_colors` of them. Days without events are not in the result."""
    out = {}                # type: Dict[int, List[str]]
    try:
        first = date(year, month, 1)
        days = calendar.monthrange(year, month)[1]
        month_start = datetime.combine(first, dtime.min)
        month_end = month_start + timedelta(days=days)
        order = {}          # type: Dict[str, int]
        for index, feed in enumerate(cache.get("feeds", [])):
            if isinstance(feed, dict) and isinstance(feed.get("id"), str):
                order.setdefault(feed["id"], index)
        marks = {}          # type: Dict[int, Dict[int, str]]
        for event in cache.get("events", []):
            span = _span(event) if isinstance(event, dict) else None
            if span is None or not _touches(span[0], span[1], month_start, month_end):
                continue
            color = event.get("color")
            if not isinstance(color, str):
                continue
            rank = order.get(event.get("feed_id"), len(order))
            last = span[1] - timedelta(microseconds=1) if span[1] > span[0] else span[0]
            d = max(span[0].date(), first)
            stop = min(last.date(), first + timedelta(days=days - 1))
            while d <= stop:
                marks.setdefault(d.day, {}).setdefault(rank, color)
                d += timedelta(days=1)
        for day, by_rank in marks.items():
            colors = []     # type: List[str]
            for _, color in sorted(by_rank.items()):
                if color not in colors:
                    colors.append(color)
            out[day] = colors[:max(1, max_colors)]
    except Exception:  # noqa: BLE001
        return out
    return out
