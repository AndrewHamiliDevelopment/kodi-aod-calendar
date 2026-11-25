"""iCalendar (RFC 5545) reader for the calendar display: text in, a list of plain event dicts out.

Pure Python 3.8, standard library only, no Kodi modules and no logging: problems come back as short `warnings`
(the caller logs them once, with the feed name). Nothing here raises on bad input: a malformed VEVENT is skipped
and counted, anything unexpected ends the parse with what was found so far.

What it understands
 * line unfolding (CRLF, LF or CR), TEXT unescaping, parameters with quoted values;
 * DTSTART / DTEND / DURATION as UTC (`Z`), floating, `TZID=` (the `zoneinfo` database when it is importable, else the
   file's own VTIMEZONE, else the time is treated as floating local time and a warning says so) and `VALUE=DATE`
   (all-day). No DTEND: all-day lasts one day, a timed event has zero length (RFC 5545 3.6.1);
 * RRULE with FREQ DAILY / WEEKLY / MONTHLY / YEARLY, INTERVAL, COUNT, UNTIL, BYDAY (also `1MO`, `-1FR` for monthly and
   for yearly with BYMONTH), BYMONTHDAY, BYMONTH and WKST. Any other rule part (BYSETPOS, BYHOUR, FREQ=HOURLY ...)
   leaves just the DTSTART instance and adds a warning. RDATE (date or date-time, no PERIOD) adds instances;
 * EXDATE, RECURRENCE-ID overrides (the override replaces the instance it names) and STATUS:CANCELLED;
 * only the window `today - 31 days` .. `today + 92 days` (local dates) is expanded.

Output events are in DEVICE LOCAL time (the `local_tz` argument, or the system zone):
`{"title": str, "start": "YYYY-MM-DDTHH:MM:SS", "end": "YYYY-MM-DDTHH:MM:SS", "all_day": bool}`; the strings carry
no offset. An all-day event starts at 00:00 of its first day and `end` is 00:00 of the day AFTER its last day
(DTEND is exclusive, as in the file). The list is sorted by start. At most MAX_EVENTS events are returned.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, time as dtime, timedelta, timezone, tzinfo
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple, Union

try:  # zoneinfo exists from Python 3.9; the parser then falls back to the file's VTIMEZONE
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

WINDOW_PAST_DAYS = 31
WINDOW_FUTURE_DAYS = 92
MAX_EVENTS = 5000            # events returned per feed
MAX_VEVENTS = 20000          # VEVENT blocks looked at per feed
MAX_LINE_CHARS = 65536       # one unfolded line is cut here
MAX_PERIODS = 20000          # RRULE periods walked per rule
MAX_RULE_INSTANCES = 6000    # instances taken from one rule (inside or outside the window)
MAX_TITLE = 200
MAX_WARNINGS = 20

_WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_ONE_DAY = timedelta(days=1)
_UTC = timezone.utc


# --- result ----------------------------------------------------------------------------------

class ParseResult:
    """`events` (sorted dicts), `skipped` (malformed VEVENTs), `warnings` (short, unique, never a URL),
    `truncated` (the event cap was hit)."""

    def __init__(self) -> None:
        self.events = []        # type: List[Dict[str, Any]]
        self.skipped = 0
        self.warnings = []      # type: List[str]
        self.truncated = False

    def warn(self, message: str) -> None:
        if message not in self.warnings and len(self.warnings) < MAX_WARNINGS:
            self.warnings.append(message)


# --- text level --------------------------------------------------------------------------------

_LINE_BREAK = re.compile(r"\r\n|\n|\r")
_NAME = re.compile(r"[A-Za-z0-9-]+")
_PARAM_NAME = re.compile(r"([A-Za-z0-9-]+)=")
_PARAM_TEXT = re.compile(r'[^;:,"]*')
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def unfold(text: str) -> List[str]:
    """The logical content lines: continuation lines (starting with a space or tab) are joined to the line before,
    empty lines are dropped, and one logical line is cut at MAX_LINE_CHARS."""
    lines = []              # type: List[str]
    parts = []              # type: List[str]
    size = 0

    def flush() -> None:
        if parts:
            lines.append("".join(parts))

    for raw in _LINE_BREAK.split(text):
        if raw[:1] in (" ", "\t") and parts:
            if size < MAX_LINE_CHARS:
                parts.append(raw[1:])
                size += len(raw) - 1
        elif raw:
            flush()
            parts, size = [raw[:MAX_LINE_CHARS]], min(len(raw), MAX_LINE_CHARS)
    flush()
    return lines


def split_line(line: str) -> Optional[Tuple[str, Dict[str, str], str]]:
    """`NAME;P=v;P2="q,v":value` -> (NAME, {P: v, P2: q,v}, value); None when the line is not a content line."""
    m = _NAME.match(line)
    if not m:
        return None
    name, pos, n = m.group().upper(), m.end(), len(line)
    params = {}             # type: Dict[str, str]
    while pos < n and line[pos] == ";":
        pm = _PARAM_NAME.match(line, pos + 1)
        if not pm:
            return None
        pos = pm.end()
        values = []         # type: List[str]
        while True:
            if line[pos:pos + 1] == '"':
                end = line.find('"', pos + 1)
                if end < 0:
                    return None
                values.append(line[pos + 1:end])
                pos = end + 1
            else:
                tm = _PARAM_TEXT.match(line, pos)
                values.append(tm.group())
                pos = tm.end()
            if line[pos:pos + 1] == ",":
                pos += 1
                continue
            break
        params[pm.group(1).upper()] = ",".join(values)
    if line[pos:pos + 1] != ":":
        return None
    return name, params, line[pos + 1:]


def unescape_text(value: str) -> str:
    """TEXT unescaping: `\\n` and `\\N` are a line feed, `\\\\`, `\\;` and `\\,` the plain character; any other
    backslash sequence is kept as written."""
    def repl(m: "re.Match[str]") -> str:
        ch = m.group(1)
        if ch in "nN":
            return "\n"
        if ch in ",;\\":
            return ch
        return m.group(0)
    return _ESCAPE.sub(repl, value)


def _clean_title(value: str) -> str:
    text = _CONTROL.sub(" ", unescape_text(value))
    return " ".join(text.split())[:MAX_TITLE]


# --- zones -----------------------------------------------------------------------------------------

class _Zone:
    def offset(self, naive: datetime) -> timedelta:
        raise NotImplementedError


class _FixedZone(_Zone):
    def __init__(self, delta: timedelta) -> None:
        self._delta = delta

    def offset(self, naive: datetime) -> timedelta:
        return self._delta


class _FloatingZone(_Zone):
    """Local wall-clock time: never converted (the context treats it specially)."""

    def offset(self, naive: datetime) -> timedelta:  # pragma: no cover  (never asked)
        return timedelta(0)


_UTC_ZONE = _FixedZone(timedelta(0))
_FLOATING = _FloatingZone()


class _InfoZone(_Zone):
    def __init__(self, info: Any) -> None:
        self._info = info

    def offset(self, naive: datetime) -> timedelta:
        return naive.replace(tzinfo=self._info).utcoffset() or timedelta(0)


_OFFSET = re.compile(r"([+-])(\d{2})(\d{2})(\d{2})?$")


def _parse_offset(text: str) -> timedelta:
    m = _OFFSET.match(text.strip())
    if not m:
        raise ValueError("bad UTC offset")
    delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)), seconds=int(m.group(4) or 0))
    return -delta if m.group(1) == "-" else delta


class _VtZone(_Zone):
    """A zone built from the STANDARD / DAYLIGHT rules of a VTIMEZONE: the offset in force at a wall-clock time is
    the offset of the latest transition at or before it (no fold or gap handling)."""

    def __init__(self, components: List[Dict[str, Any]], iter_rule: Callable[..., Iterator[Any]]) -> None:
        self._components = components
        self._iter_rule = iter_rule
        self._years = {}    # type: Dict[int, List[Tuple[datetime, timedelta]]]
        self._first = min(components, key=lambda c: c["start"])["off_from"]

    def _transitions(self, year: int) -> List[Tuple[datetime, timedelta]]:
        if year not in self._years:
            found = []      # type: List[Tuple[datetime, timedelta]]
            lo, hi = date(year, 1, 1), date(year, 12, 31)
            for comp in self._components:
                starts = []  # type: List[datetime]
                rule = comp["rule"]
                if rule is not None and not rule.unsupported:
                    until = None
                    if rule.until is not None:      # a UTC UNTIL is moved to the wall clock before the change
                        until = rule.until.value
                        if not rule.until.all_day and rule.until.zone is _UTC_ZONE:
                            until = until + comp["off_from"]
                    starts.extend(self._iter_rule(rule, comp["start"], lo, hi, until, lambda _m: None))
                elif lo <= comp["start"].date() <= hi:
                    starts.append(comp["start"])
                starts.extend(r for r in comp["rdates"] if lo <= r.date() <= hi)
                found.extend((s, comp["off_to"]) for s in starts)
            self._years[year] = sorted(found, key=lambda t: t[0])
        return self._years[year]

    def offset(self, naive: datetime) -> timedelta:
        best = None
        for year in (naive.year - 1, naive.year, naive.year + 1):
            if not 1 <= year <= 9999:
                continue
            for onset, off_to in self._transitions(year):
                if onset <= naive:
                    best = off_to
        return best if best is not None else self._first


class _Context:
    """What the parse of one feed shares: the local zone, the zone cache, the VTIMEZONE definitions, the warnings."""

    def __init__(self, local_tz: Optional[tzinfo], vtimezones: Dict[str, List[Dict[str, Any]]],
                 result: ParseResult) -> None:
        self.local_tz = local_tz
        self.vtimezones = vtimezones
        self.result = result
        self._zones = {}    # type: Dict[str, _Zone]

    def zone(self, tzid: str) -> _Zone:
        if tzid in self._zones:
            return self._zones[tzid]
        zone = self._lookup(tzid)
        if zone is None:
            self.result.warn("unknown time zone %r: treated as local time" % tzid[:40])
            zone = _FLOATING
        self._zones[tzid] = zone
        return zone

    def _lookup(self, tzid: str) -> Optional[_Zone]:
        if ZoneInfo is not None:
            names = [tzid]
            parts = [p for p in tzid.strip("/").split("/") if p]
            if len(parts) > 1:           # "/mozilla.org/20050126_1/Europe/Berlin"
                names += ["/".join(parts[-2:]), parts[-1]]
            for name in names:
                try:
                    return _InfoZone(ZoneInfo(name))
                except Exception:  # noqa: BLE001  (unknown key, no tz database, bad key)
                    continue
        components = self.vtimezones.get(tzid)
        if components:
            return _VtZone(components, _iter_rule)
        return None

    def to_utc(self, naive: datetime, zone: _Zone) -> datetime:
        if zone is _FLOATING:
            aware = naive.replace(tzinfo=self.local_tz) if self.local_tz is not None else naive
            return aware.astimezone(_UTC).replace(tzinfo=None)
        return naive - zone.offset(naive)

    def to_local(self, naive_utc: datetime) -> datetime:
        return naive_utc.replace(tzinfo=_UTC).astimezone(self.local_tz).replace(tzinfo=None)

    def local_of(self, naive: datetime, zone: _Zone) -> datetime:
        return naive if zone is _FLOATING else self.to_local(self.to_utc(naive, zone))

    def utc_to_wall(self, naive_utc: datetime, zone: _Zone) -> datetime:
        """The wall-clock reading of a UTC instant in `zone` (near a DST change the offset can be an hour off)."""
        if zone is _FLOATING:
            return self.to_local(naive_utc)
        return naive_utc + zone.offset(naive_utc)


# --- date and duration values ---------------------------------------------------------------------

class _DT:
    """A parsed DATE or DATE-TIME: `value` (date or naive datetime), its `zone` and whether it is a plain date."""
    __slots__ = ("value", "zone", "all_day")

    def __init__(self, value: Union[date, datetime], zone: Optional[_Zone], all_day: bool) -> None:
        self.value, self.zone, self.all_day = value, zone, all_day


_DATE_RE = re.compile(r"(\d{4})(\d{2})(\d{2})$")
_DATETIME_RE = re.compile(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z?)$")
_DURATION_RE = re.compile(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def _parse_dt(value: str, params: Dict[str, str], ctx: _Context) -> _DT:
    """Raises ValueError for anything that is not an iCalendar DATE or DATE-TIME."""
    text = value.strip().upper()
    kind = params.get("VALUE", "").upper()
    m = _DATE_RE.match(text)
    if m and kind != "DATE-TIME":
        return _DT(date(int(m.group(1)), int(m.group(2)), int(m.group(3))), None, True)
    m = _DATETIME_RE.match(text)
    if not m:
        raise ValueError("bad date-time")
    year, month, day, hour, minute = (int(m.group(i)) for i in range(1, 6))
    second = min(int(m.group(6) or 0), 59)      # a leap second is clamped
    naive = datetime(year, month, day, hour, minute, second)
    if m.group(7):
        return _DT(naive, _UTC_ZONE, False)
    tzid = params.get("TZID", "").strip()
    return _DT(naive, ctx.zone(tzid) if tzid else _FLOATING, False)


def _parse_duration(value: str) -> timedelta:
    m = _DURATION_RE.match(value.strip().upper())
    if not m or not any(m.group(i) for i in range(2, 7)):
        raise ValueError("bad duration")
    weeks, days, hours, minutes, seconds = (int(m.group(i) or 0) for i in range(2, 7))
    delta = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    return -delta if m.group(1) == "-" else delta


# --- recurrence rules --------------------------------------------------------------------------------

class _Rule:
    def __init__(self) -> None:
        self.freq = "DAILY"
        self.interval = 1
        self.count = None       # type: Optional[int]
        self.until = None       # type: Optional[_DT]
        self.byday = []         # type: List[Tuple[int, int]]     # (ordinal or 0, weekday 0=Monday)
        self.bymonthday = []    # type: List[int]
        self.bymonth = []       # type: List[int]
        self.wkst = 0
        self.unsupported = None  # type: Optional[str]


_BYDAY_RE = re.compile(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")
_SUPPORTED_FREQ = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")


def _parse_rule(text: str, ctx: _Context) -> _Rule:
    """A rule; anything not supported is recorded in `rule.unsupported` (the caller then keeps only DTSTART)."""
    rule = _Rule()
    seen_freq = False
    for part in text.split(";"):
        if not part.strip():
            continue
        key, _, value = part.partition("=")
        key, value = key.strip().upper(), value.strip().upper()
        try:
            if key == "FREQ":
                seen_freq = True
                if value not in _SUPPORTED_FREQ:
                    rule.unsupported = "FREQ=%s" % value[:12]
                else:
                    rule.freq = value
            elif key == "INTERVAL":
                rule.interval = max(1, int(value))
            elif key == "COUNT":
                rule.count = max(1, int(value))
            elif key == "UNTIL":
                rule.until = _parse_dt(value, {}, ctx)
            elif key == "WKST":
                rule.wkst = _WEEKDAYS[value]
            elif key == "BYDAY":
                for item in value.split(","):
                    m = _BYDAY_RE.match(item.strip())
                    if not m:
                        raise ValueError(item)
                    ordinal = int(m.group(1)) if m.group(1) else 0
                    if ordinal == 0 and m.group(1):
                        raise ValueError(item)
                    rule.byday.append((ordinal, _WEEKDAYS[m.group(2)]))
            elif key == "BYMONTHDAY":
                days = [int(v) for v in value.split(",")]
                if any(d == 0 or abs(d) > 31 for d in days):
                    raise ValueError(value)
                rule.bymonthday = days
            elif key == "BYMONTH":
                months = [int(v) for v in value.split(",")]
                if any(not 1 <= m <= 12 for m in months):
                    raise ValueError(value)
                rule.bymonth = months
            else:                   # BYSETPOS, BYHOUR, BYWEEKNO ... and anything unknown
                rule.unsupported = rule.unsupported or key[:20]
        except (ValueError, KeyError):
            rule.unsupported = rule.unsupported or ("bad " + key[:20])
    if not seen_freq:
        rule.unsupported = rule.unsupported or "no FREQ"
    if rule.unsupported is None:
        has_ordinal = any(o for o, _ in rule.byday)
        if has_ordinal and rule.freq in ("DAILY", "WEEKLY"):
            rule.unsupported = "BYDAY ordinal with FREQ=%s" % rule.freq
        elif rule.freq == "YEARLY" and has_ordinal and not rule.bymonth:
            rule.unsupported = "BYDAY ordinal without BYMONTH"
    return rule


def _dim(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _month_dates(rule: _Rule, start_d: date, year: int, month: int) -> List[date]:
    """The dates a monthly (or one month of a yearly) period holds, sorted."""
    dim = _dim(year, month)
    by_month_day = None     # type: Optional[Set[int]]
    if rule.bymonthday:
        by_month_day = {d if d > 0 else dim + 1 + d for d in rule.bymonthday}
        by_month_day = {d for d in by_month_day if 1 <= d <= dim}
    by_day = None           # type: Optional[Set[int]]
    if rule.byday:
        by_day = set()
        for ordinal, weekday in rule.byday:
            matching = [d for d in range(1, dim + 1) if date(year, month, d).weekday() == weekday]
            if ordinal == 0:
                by_day.update(matching)
            elif 0 < ordinal <= len(matching):
                by_day.add(matching[ordinal - 1])
            elif ordinal < 0 and -ordinal <= len(matching):
                by_day.add(matching[ordinal])
    if by_month_day is not None and by_day is not None:
        days = by_month_day & by_day
    elif by_month_day is not None:
        days = by_month_day
    elif by_day is not None:
        days = by_day
    else:
        days = {start_d.day} if start_d.day <= dim else set()
    return [date(year, month, d) for d in sorted(days)]


def _day_matches(rule: _Rule, d: date) -> bool:
    """The BYMONTH / BYMONTHDAY / BYDAY filters of a daily rule (and the first two for a weekly one)."""
    if rule.bymonth and d.month not in rule.bymonth:
        return False
    if rule.bymonthday:
        dim = _dim(d.year, d.month)
        if not any(md == d.day or (md < 0 and dim + 1 + md == d.day) for md in rule.bymonthday):
            return False
    return True


def _week_start(rule: _Rule, d: date) -> date:
    return d - timedelta(days=(d.weekday() - rule.wkst) % 7)


def _period(rule: _Rule, start_d: date, n: int) -> Tuple[date, List[date]]:
    """(first day of period n, its candidate dates sorted). May raise OverflowError or ValueError past year 9999."""
    step = n * rule.interval
    if rule.freq == "DAILY":
        d = start_d + timedelta(days=step)
        ok = _day_matches(rule, d) and (not rule.byday or d.weekday() in {w for _, w in rule.byday})
        return d, [d] if ok else []
    if rule.freq == "WEEKLY":
        ws = _week_start(rule, start_d) + timedelta(days=7 * step)
        weekdays = sorted({w for _, w in rule.byday} or {start_d.weekday()}, key=lambda w: (w - rule.wkst) % 7)
        days = [ws + timedelta(days=(w - rule.wkst) % 7) for w in weekdays]
        return ws, [d for d in days if _day_matches(rule, d)]
    if rule.freq == "MONTHLY":
        year, month0 = divmod(start_d.year * 12 + start_d.month - 1 + step, 12)
        first = date(year, month0 + 1, 1)
        if rule.bymonth and first.month not in rule.bymonth:
            return first, []
        return first, _month_dates(rule, start_d, year, month0 + 1)
    year = start_d.year + step
    first = date(year, 1, 1)
    if rule.bymonth:
        months = sorted(set(rule.bymonth))
    elif rule.bymonthday or rule.byday:
        months = list(range(1, 13))
    else:
        months = [start_d.month]
    days = []               # type: List[date]
    for month in months:
        days.extend(_month_dates(rule, start_d, year, month))
    return first, days


def _fast_forward(rule: _Rule, start_d: date, lo: date) -> int:
    """The period index to start at so the walk skips the years before `lo` (only when the rule has no COUNT)."""
    if rule.freq == "DAILY":
        units = (lo - start_d).days
    elif rule.freq == "WEEKLY":
        units = (lo - _week_start(rule, start_d)).days // 7
    elif rule.freq == "MONTHLY":
        units = (lo.year * 12 + lo.month) - (start_d.year * 12 + start_d.month)
    else:
        units = lo.year - start_d.year
    return max(0, units // rule.interval - 1)


def _after(wall: Union[date, datetime], until: Union[date, datetime]) -> bool:
    if isinstance(until, datetime):
        return wall > until if isinstance(wall, datetime) else wall > until.date()
    return (wall.date() if isinstance(wall, datetime) else wall) > until


def _iter_rule(rule: _Rule, start: Union[date, datetime], lo: date, hi: date,
               until: Optional[Union[date, datetime]], warn: Callable[[str], None]) -> Iterator[Any]:
    """The instances (wall-clock, same type as `start`) of `rule` whose date lies in lo..hi. COUNT counts from
    `start`; the walk stops at UNTIL, after `hi`, or at the iteration caps (with a warning)."""
    is_dt = isinstance(start, datetime)
    start_d = start.date() if isinstance(start, datetime) else start
    tod = start.time() if isinstance(start, datetime) else None
    n = 0 if rule.count is not None else _fast_forward(rule, start_d, lo)
    taken = 0               # instances counted toward COUNT
    given = 0
    for _ in range(MAX_PERIODS):
        try:
            first, days = _period(rule, start_d, n)
        except (OverflowError, ValueError):
            return
        if first > hi:
            return
        for d in days:
            if d < start_d:
                continue
            wall = datetime.combine(d, tod) if is_dt else d
            if until is not None and _after(wall, until):
                return
            taken += 1
            if rule.count is not None and taken > rule.count:
                return
            if d > hi:
                return
            if d >= lo:
                given += 1
                if given > MAX_RULE_INSTANCES:
                    warn("recurrence truncated at %d instances" % MAX_RULE_INSTANCES)
                    return
                yield wall
        n += 1
    warn("recurrence stopped after %d periods" % MAX_PERIODS)


# --- events ---------------------------------------------------------------------------------------------

class _Event:
    def __init__(self) -> None:
        self.uid = ""
        self.title = ""
        self.start = None       # type: Optional[_DT]
        self.end = None         # type: Optional[_DT]
        self.duration = None    # type: Optional[timedelta]
        self.rule = None        # type: Optional[_Rule]
        self.exdates = []       # type: List[_DT]
        self.rdates = []        # type: List[_DT]
        self.recurrence_id = None  # type: Optional[_DT]
        self.cancelled = False


Props = Dict[str, List[Tuple[Dict[str, str], str]]]


def _first(props: Props, name: str) -> Optional[Tuple[Dict[str, str], str]]:
    items = props.get(name)
    return items[0] if items else None


def _make_event(props: Props, ctx: _Context) -> _Event:
    """Raises ValueError (or similar) for a VEVENT that cannot be used."""
    ev = _Event()
    found = _first(props, "DTSTART")
    if found is None:
        raise ValueError("no DTSTART")
    ev.start = _parse_dt(found[1], found[0], ctx)
    found = _first(props, "DTEND")
    if found is not None:
        ev.end = _parse_dt(found[1], found[0], ctx)
    found = _first(props, "DURATION")
    if found is not None:
        ev.duration = _parse_duration(found[1])
    found = _first(props, "RECURRENCE-ID")
    if found is not None:
        ev.recurrence_id = _parse_dt(found[1], found[0], ctx)
    found = _first(props, "UID")
    ev.uid = found[1].strip() if found else ""
    found = _first(props, "SUMMARY")
    ev.title = _clean_title(found[1]) if found else ""
    found = _first(props, "STATUS")
    ev.cancelled = bool(found and found[1].strip().upper() == "CANCELLED")
    if ev.recurrence_id is None:
        found = _first(props, "RRULE")
        if found is not None:
            ev.rule = _parse_rule(found[1], ctx)
            if ev.rule.unsupported:
                ctx.result.warn("unsupported recurrence (%s): only the first instance is shown" % ev.rule.unsupported)
        for params, value in props.get("EXDATE", []):
            for item in value.split(","):
                if item.strip():
                    ev.exdates.append(_parse_dt(item, params, ctx))
        for params, value in props.get("RDATE", []):
            for item in value.split(","):
                if item.strip():
                    ev.rdates.append(_parse_dt(item.split("/")[0], params, ctx))
    return ev


def _instance_key(dt: _DT, ctx: _Context) -> Tuple[str, Any]:
    """What identifies one instance for EXDATE and RECURRENCE-ID matching: its UTC instant, or its date."""
    if dt.all_day:
        return ("d", dt.value)
    return ("t", ctx.to_utc(dt.value, dt.zone))      # type: ignore[arg-type]


class _Window:
    def __init__(self, today: date) -> None:
        self.first = today - timedelta(days=WINDOW_PAST_DAYS)
        self.last = today + timedelta(days=WINDOW_FUTURE_DAYS)
        self.start = datetime.combine(self.first, dtime.min)
        self.end = datetime.combine(self.last + _ONE_DAY, dtime.min)

    def overlaps(self, start: datetime, end: datetime) -> bool:
        if end > start:
            return start < self.end and end > self.start
        return self.start <= start < self.end


def _until_wall(rule: _Rule, ev: _Event, ctx: _Context) -> Optional[Union[date, datetime]]:
    """UNTIL expressed as a wall-clock value comparable with the event's own instances."""
    until, start = rule.until, ev.start
    if until is None or start is None:
        return None
    if start.all_day:
        return until.value.date() if isinstance(until.value, datetime) else until.value
    if until.all_day:
        return until.value
    if until.zone is _UTC_ZONE and start.zone is not _UTC_ZONE:
        return ctx.utc_to_wall(until.value, start.zone)      # type: ignore[arg-type]
    return until.value


def _expand_event(ev: _Event, ctx: _Context, window: _Window, overridden: Set[Tuple[str, Any]],
                  out: List[Dict[str, Any]], limit: int) -> None:
    start = ev.start
    assert start is not None
    all_day = start.all_day
    # length of one instance
    if all_day:
        if ev.end is not None:
            end_date = ev.end.value.date() if isinstance(ev.end.value, datetime) else ev.end.value
            days = (end_date - start.value).days                          # type: ignore[operator]
        elif ev.duration is not None:
            days = -(-int(ev.duration.total_seconds()) // 86400)
        else:
            days = 1
        days = max(1, min(days, 3660))
        length = timedelta(days=days)
    else:
        length = timedelta(0)
        if ev.end is not None and not ev.end.all_day:
            if start.zone is _FLOATING and ev.end.zone is _FLOATING:
                length = ev.end.value - start.value                       # type: ignore[operator]
            else:
                length = ctx.to_utc(ev.end.value, ev.end.zone) - ctx.to_utc(start.value, start.zone)  # type: ignore
        elif ev.duration is not None:
            length = ev.duration
        length = max(timedelta(0), min(length, timedelta(days=3660)))
    # which wall-clock instances to look at
    margin = length + timedelta(days=2)
    lo_date = window.first - margin
    hi_date = window.last + timedelta(days=2)
    wall_instances = []         # type: List[Any]
    rule = ev.rule
    if rule is not None and not rule.unsupported:
        wall_instances = _iter_rule(rule, start.value, lo_date, hi_date, _until_wall(rule, ev, ctx), ctx.result.warn)
    else:
        wall_instances = iter([start.value])
    extra = [r.value for r in ev.rdates if (r.all_day == all_day)]
    excluded = {_instance_key(x, ctx) for x in ev.exdates}
    excluded_days = {x.value for x in ev.exdates if x.all_day and not all_day}
    seen = set()                # type: Set[Any]
    for wall in _chain(wall_instances, extra):
        if wall in seen:
            continue
        seen.add(wall)
        key = ("d", wall) if all_day else ("t", ctx.to_utc(wall, start.zone))     # type: ignore[arg-type]
        day = wall if all_day else wall.date()
        if key in excluded or day in excluded_days or key in overridden or (not all_day and ("d", day) in overridden):
            continue
        if all_day:
            s_local = datetime.combine(wall, dtime.min)
            e_local = s_local + length
        elif start.zone is _FLOATING:
            s_local, e_local = wall, wall + length
        else:
            s_utc = ctx.to_utc(wall, start.zone)                            # type: ignore[arg-type]
            s_local, e_local = ctx.to_local(s_utc), ctx.to_local(s_utc + length)
        if window.overlaps(s_local, e_local):
            out.append({"title": ev.title, "start": s_local.isoformat(timespec="seconds"),
                        "end": e_local.isoformat(timespec="seconds"), "all_day": all_day})
            if len(out) >= limit:
                return


def _chain(first: Iterator[Any], extra: List[Any]) -> Iterator[Any]:
    for item in first:
        yield item
    for item in extra:
        yield item


# --- the whole file ----------------------------------------------------------------------------------------

def _read_components(lines: List[str], ctx: _Context, result: ParseResult
                     ) -> Tuple[List[Props], Dict[str, List[Dict[str, Any]]]]:
    """Walk the content lines once: the property maps of every VEVENT, and the raw VTIMEZONE definitions."""
    events = []             # type: List[Props]
    zones = {}              # type: Dict[str, List[Dict[str, Any]]]
    stack = []              # type: List[str]
    current = None          # type: Optional[Props]
    tz_id = None            # type: Optional[str]
    tz_comps = []           # type: List[Props]
    tz_sub = None           # type: Optional[Props]
    for line in lines:
        parsed = split_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        upper = value.strip().upper()
        if name == "BEGIN":
            stack.append(upper)
            if upper == "VEVENT" and (len(stack) == 1 or stack[-2] == "VCALENDAR"):
                if len(events) >= MAX_VEVENTS:
                    result.warn("more than %d events: the rest is ignored" % MAX_VEVENTS)
                    current = None
                else:
                    current = {}
                    events.append(current)
            elif upper == "VTIMEZONE":
                tz_id, tz_comps = None, []
            elif upper in ("STANDARD", "DAYLIGHT") and stack[-2:-1] == ["VTIMEZONE"]:
                tz_sub = {}
            continue
        if name == "END":
            top = stack.pop() if stack else ""
            if top == "VEVENT":
                current = None
            elif top in ("STANDARD", "DAYLIGHT") and tz_sub is not None:
                tz_comps.append(tz_sub)
                tz_sub = None
            elif top == "VTIMEZONE":
                if tz_id and tz_comps:
                    zones[tz_id] = [c for c in (_zone_component(p, ctx) for p in tz_comps) if c is not None]
                    if not zones[tz_id]:
                        del zones[tz_id]
                tz_id = None
            continue
        if current is not None and stack and stack[-1] == "VEVENT":
            current.setdefault(name, []).append((params, value))
        elif stack and stack[-1] == "VTIMEZONE" and name == "TZID":
            tz_id = value.strip()
        elif tz_sub is not None and stack and stack[-1] in ("STANDARD", "DAYLIGHT"):
            tz_sub.setdefault(name, []).append((params, value))
    return events, zones


def _zone_component(props: Props, ctx: _Context) -> Optional[Dict[str, Any]]:
    """One STANDARD / DAYLIGHT block as `{start, off_from, off_to, rule, rdates}`; None when it is unusable."""
    try:
        start = _parse_dt(props["DTSTART"][0][1], {}, ctx).value
        if not isinstance(start, datetime):
            return None
        rule = _parse_rule(props["RRULE"][0][1], ctx) if "RRULE" in props else None
        rdates = []         # type: List[datetime]
        for params, value in props.get("RDATE", []):
            for item in value.split(","):
                parsed = _parse_dt(item, {}, ctx).value
                if isinstance(parsed, datetime):
                    rdates.append(parsed)
        return {"start": start, "off_from": _parse_offset(props["TZOFFSETFROM"][0][1]),
                "off_to": _parse_offset(props["TZOFFSETTO"][0][1]), "rule": rule, "rdates": rdates}
    except Exception:  # noqa: BLE001  (a bad component is left out)
        return None


def parse_ics(text: str, today: date, local_tz: Optional[tzinfo] = None) -> ParseResult:
    """Parse an iCalendar document into the events of the window around `today` (a local date). Never raises.

    `local_tz` is the device zone; None means the system's local zone."""
    result = ParseResult()
    try:
        _parse(text if isinstance(text, str) else "", today, local_tz, result)
    except Exception as exc:  # noqa: BLE001  (whatever went wrong, the caller keeps what was found)
        result.warn("parsing stopped early (%s)" % type(exc).__name__)
    return result


def _parse(text: str, today: date, local_tz: Optional[tzinfo], result: ParseResult) -> None:
    ctx = _Context(local_tz, {}, result)
    raw_events, zones = _read_components(unfold(text), ctx, result)
    ctx.vtimezones = zones
    window = _Window(today)
    parsed = []             # type: List[_Event]
    for props in raw_events:
        try:
            parsed.append(_make_event(props, ctx))
        except Exception:  # noqa: BLE001  (a malformed VEVENT is skipped)
            result.skipped += 1
    # RECURRENCE-ID overrides: the instances they replace are left out of the master's expansion
    overridden = {}         # type: Dict[str, Set[Tuple[str, Any]]]
    for ev in parsed:
        if ev.recurrence_id is not None:
            try:
                overridden.setdefault(ev.uid, set()).add(_instance_key(ev.recurrence_id, ctx))
            except Exception:  # noqa: BLE001
                result.skipped += 1
    found = []              # type: List[Dict[str, Any]]
    for ev in parsed:
        if ev.cancelled:
            continue
        try:
            _expand_event(ev, ctx, window, overridden.get(ev.uid, set()) if ev.recurrence_id is None else set(),
                          found, MAX_EVENTS * 2)
        except Exception:  # noqa: BLE001  (e.g. a date outside the supported range)
            result.skipped += 1
        if len(found) >= MAX_EVENTS * 2:
            break
    found.sort(key=lambda e: (e["start"], e["end"], e["title"]))
    if len(found) > MAX_EVENTS:
        result.truncated = True
        result.warn("more than %d events in the window: the latest are left out" % MAX_EVENTS)
        found = found[:MAX_EVENTS]
    result.events = found
