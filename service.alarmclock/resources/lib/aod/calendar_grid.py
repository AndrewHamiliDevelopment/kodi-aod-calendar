"""Pure date maths of the calendar's month and week views: no Kodi, no clock.

The month grid is always 42 cells (6 rows x 7 columns); the skin (tools/generate_calendar_xml.py) has the controls of
every cell, so a rebuild only sets texts and moves or hides things. The week view's seven days come from `week_dates`.
Geometry comes from calendar_geometry.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Iterable, List, Optional, Set, Tuple

from resources.lib import scheduler
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod.calendar_geometry import Rect

CELLS, COLUMNS, ROWS = g.CELLS, g.COLUMNS, g.ROWS

_LEAD_SHIFT = {"mon": 0, "sun": 1, "sat": 2}          # grid columns the first weekday sits left of Monday


def _shift(first_day) -> int:
    if first_day not in _LEAD_SHIFT:
        raise ValueError("unknown first_day: %r" % (first_day,))
    return _LEAD_SHIFT[first_day]


def _lead(year: int, month: int, first_day: str) -> int:
    """Number of empty cells before day 1 in the grid."""
    return (date(year, month, 1).weekday() + _shift(first_day)) % 7


def month_grid(year: int, month: int, first_day: str) -> List[Optional[int]]:
    """42 cells: the day number, or None for the padding before and after the month."""
    lead = _lead(year, month, first_day)
    days = calendar.monthrange(year, month)[1]
    cells: List[Optional[int]] = [None] * lead + list(range(1, days + 1))
    return cells + [None] * (CELLS - len(cells))


def week_numbers(year: int, month: int) -> List[int]:
    """The 6 ISO week numbers of a Monday-first grid (the first day of each row, padding days included)."""
    first = date(year, month, 1)
    start = first.toordinal() - first.weekday()
    return [date.fromordinal(start + 7 * row).isocalendar()[1] for row in range(ROWS)]


def alarm_dates(alarms, days: Iterable[date]) -> Set[date]:
    """The given dates on which an enabled alarm fires; malformed alarms are skipped."""
    days = list(days)
    marked: Set[date] = set()
    for alarm in alarms or []:
        try:
            if not alarm.get("enabled", True):
                continue
            for day in days:
                if day not in marked and scheduler.fires_on(alarm, day):
                    marked.add(day)
        except Exception:
            continue
    return marked


def alarm_days(alarms, year: int, month: int) -> Set[int]:
    """Days of the month on which an enabled alarm fires; malformed alarms are skipped."""
    days_in_month = calendar.monthrange(year, month)[1]
    return {d.day for d in alarm_dates(alarms, (date(year, month, n) for n in range(1, days_in_month + 1)))}


def week_dates(day: date, first_day: str) -> List[date]:
    """The seven dates of the calendar week that contains `day`, starting on `first_day` (mon, sun or sat)."""
    start = day - timedelta(days=(day.weekday() + _shift(first_day)) % 7)
    return [start + timedelta(days=i) for i in range(g.WEEK_DAYS)]


def week_number(days: List[date]) -> int:
    """The ISO week number of a Monday-first week (`days` as returned by week_dates)."""
    return days[0].isocalendar()[1]


def weekday_order(first_day: str) -> List[int]:
    """Weekday indexes (0 = Monday) of the header row, left to right."""
    shift = _shift(first_day)
    return [(i - shift) % 7 for i in range(7)]


def grid_cell(index: int) -> Tuple[int, int]:
    """(row, column) of a grid index."""
    if not 0 <= index < CELLS:
        raise ValueError("grid index out of range: %r" % (index,))
    return divmod(index, COLUMNS)


def today_index(year: int, month: int, day: int, first_day: str) -> Optional[int]:
    """Grid index of that day of the month, or None when the month has no such day."""
    if not 1 <= day <= calendar.monthrange(year, month)[1]:
        return None
    return _lead(year, month, first_day) + day - 1


def cell_left(column: int) -> int:
    return g.GRID_LEFT + g.CELL_WIDTH * column


def cell_top(row: int) -> int:
    return g.GRID_TOP + g.ROW_PITCH * row


def cell_rect(index: int) -> Rect:
    """The day box of a grid index: a cell, inset on both sides so neighbours do not touch."""
    row, column = grid_cell(index)
    return Rect(cell_left(column) + g.BOX_INSET, cell_top(row), g.CELL_WIDTH - 2 * g.BOX_INSET, g.CELL_HEIGHT)


def today_position(index: int) -> Tuple[int, int]:
    """Where today's highlight goes for a grid index (left and top inside the calendar group)."""
    box = cell_rect(index)
    return box.left, box.top


def alarm_signature(alarm) -> object:
    """What of an alarm decides its marker days (a change makes the grid rebuild)."""
    try:
        return (alarm.get("enabled", True), tuple(alarm.get("days") or ()), alarm.get("one_shot_date"))
    except Exception:
        return repr(alarm)
