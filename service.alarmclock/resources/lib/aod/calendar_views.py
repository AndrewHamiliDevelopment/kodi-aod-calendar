"""The Kodi side of the calendar views: thin drivers that apply the answers of calendar_layout to the control pools.

`Surface` wraps the window's controls (every call is guarded: a failure is logged once per key until it works again,
and never raised), `MonthView`, `DayView` and `WeekView` know which control is which. All decisions (what text, which color, where,
how many) are made in calendar_layout and calendar_grid, which are tested without Kodi.

Pools are generated into aod.xml (tools/generate_calendar_xml.py); nothing is created here. A pill is an image control
(the rounded texture, tinted with the calendar's color) plus a label control above it.
"""
from __future__ import annotations

import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from resources.lib import calendar_cache, log
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_layout as lay
from resources.lib.aod import formats
from resources.lib.aod.calendar_grid import (alarm_dates, alarm_days, alarm_signature, cell_rect, month_grid,
                                             today_index, week_dates, week_numbers, weekday_order)
from resources.lib.aod.calendar_geometry import Rect

MONTH_FORMAT = "MMMM yyyy"
FAILED = object()


@dataclass(frozen=True)
class Textures:
    white: str          # white.png: markers, lines
    pill: str           # pill.png: every rounded shape


@dataclass(frozen=True)
class Body:
    """What a view draws its body from (the header texts are the mode's business)."""
    now: datetime
    cfg: Dict[str, Any]
    cache: Dict[str, Any]
    alarms: list
    names: Any
    time_format: str                         # "24h" or "12h" (already validated)
    key: List[Tuple[str, str]]               # color key entries; [] when there is nothing to show


class Surface:
    """Guarded access to the controls of one window."""

    def __init__(self, window, dim_level: float = 0.0) -> None:
        self._window = window
        self._failing = set()                # type: set
        self.dim_level = lay.clamp_dim(dim_level)     # the AOD dim overlay: pill text colors are chosen as seen under it

    def call(self, key: str, fn: Callable[[], Any], default: Any = FAILED) -> Any:
        """Run fn; on failure log once per key until it succeeds again, and return `default`."""
        try:
            result = fn()
        except Exception:
            if key not in self._failing:
                self._failing.add(key)
                log.error("calendar %s failed: %s", key, traceback.format_exc())
            return default
        self._failing.discard(key)
        return result

    def do(self, key: str, fn: Callable[[], None]) -> bool:
        return self.call(key, fn) is not FAILED

    def control(self, cid: int):
        return self._window.getControl(cid)

    def label(self, cid: int, text: str) -> bool:
        return self.do("label %d" % cid, lambda: self.control(cid).setLabel(formats.neutralise_label(text)))

    def markup_label(self, cid: int, text: str) -> bool:
        """Set a label whose text is ALREADY safe markup (calendar_layout.stamp_markup). Everything else goes through
        `label`, which strips `[` and `]`; this is the only caller that must keep them."""
        return self.do("label %d" % cid, lambda: self.control(cid).setLabel(text if isinstance(text, str) else ""))

    def show(self, cid: int, flag: bool) -> bool:
        return self.do("visibility %d" % cid, lambda: self.control(cid).setVisible(bool(flag)))

    def texture(self, cid: int, path: str, tint: Optional[str]) -> bool:
        def draw() -> None:
            control = self.control(cid)
            control.setImage(path)
            if tint is not None:
                control.setColorDiffuse(tint)

        return self.do("texture %d" % cid, draw)

    def place(self, cid: int, rect: Rect) -> bool:
        def move() -> None:
            control = self.control(cid)
            control.setPosition(rect.left, rect.top)
            control.setWidth(rect.width)
            control.setHeight(rect.height)

        return self.do("place %d" % cid, move)

    def move(self, cid: int, left: int, top: int) -> bool:
        return self.do("position %d" % cid, lambda: self.control(cid).setPosition(left, top))

    def pill(self, img: int, lbl: int, text: str, color: str, rect: Optional[Rect] = None) -> bool:
        """Show a pill: tinted with `color`, the text in black or white (whichever contrasts once the dim overlay is on
        top of both), at `rect` if given (its label inset inside it)."""
        ok = True
        if rect is not None:
            ok &= self.place(img, rect)
            ok &= self.place(lbl, lay.text_rect(rect))
        tint, text_color = lay.fill_color(color), lay.text_color_for(color, self.dim_level)
        ok &= self.do("tint %d" % img, lambda: self.control(img).setColorDiffuse(tint))
        ok &= self.do("text %d" % lbl, lambda: self.control(lbl).setLabel(
            formats.neutralise_label(text), font=g.FONT_SMALL, textColor=text_color))
        return bool(ok & self.show(img, True) & self.show(lbl, True))

    def half_label(self, label: int, y: int, when: datetime, time_format: str, labelled: bool) -> bool:
        """The :30 label next to the half-hour line at `y` (the same column as the hour labels), or hidden when the
        scale is too tight for it (`labelled` False): the line stays either way."""
        if not labelled:
            return bool(self.show(label, False))
        text = self.call("half label", lambda: lay.half_label(when, time_format), "")
        return bool(self.move(label, g.HOUR_LABEL_LEFT, y - g.LINE_H // 2) & self.label(label, text)
                    & self.show(label, True))

    def hide_pill(self, img: int, lbl: int) -> bool:
        return bool(self.show(img, False) & self.show(lbl, False))

    def draw_row(self, img_first: int, lbl_first: int, pool: int, plan: lay.RowPlan, colors: Sequence[str]) -> bool:
        """The pills of a RowPlan in the pool controls (the unused ones hidden)."""
        ok = True
        for i in range(pool):
            if i < len(plan.items):
                item = plan.items[i]
                ok &= self.pill(img_first + i, lbl_first + i, item.text, colors[i], item.pill)
            else:
                ok &= self.hide_pill(img_first + i, lbl_first + i)
        return bool(ok)

    def hide_row(self, img_first: int, lbl_first: int, pool: int) -> bool:
        ok = True
        for i in range(pool):
            ok &= self.hide_pill(img_first + i, lbl_first + i)
        return bool(ok)


def _draw_key(surface: Surface, entries: List[Tuple[str, str]], img_first: int, lbl_first: int) -> bool:
    """The color key: each calendar's name in a pill of its color."""
    if not entries:
        return surface.hide_row(img_first, lbl_first, g.KEY_MAX)
    plan = surface.call("key plan", lambda: lay.plan_key(entries), None)
    if plan is None:
        return surface.hide_row(img_first, lbl_first, g.KEY_MAX)
    return surface.draw_row(img_first, lbl_first, g.KEY_MAX, plan, [color for _, color in entries])


def _prepare_key(surface: Surface, tex: Textures, img_first: int, lbl_first: int) -> None:
    for i in range(g.KEY_MAX):
        surface.texture(img_first + i, tex.pill, None)
    surface.hide_row(img_first, lbl_first, g.KEY_MAX)


# --- month view --------------------------------------------------------------------------------------------------------

class MonthView:
    name = "month"
    header_ids = (g.M_TIME, g.M_DATE, g.M_NEXT)
    stamp_id = g.M_STAMP

    def __init__(self, surface: Surface) -> None:
        self._s = surface

    def apply(self, tex: Textures, cfg: Dict[str, Any], names: Any) -> None:
        """Textures and tints, everything hidden until the first rebuild, the weekday names."""
        s = self._s
        s.texture(g.M_TODAY, tex.pill, g.HIGHLIGHT_TINT)
        s.show(g.M_TODAY, False)
        for i in range(g.CELLS):
            s.texture(g.M_BOX_FIRST + i, tex.pill, g.BOX_TINT)
            s.show(g.M_BOX_FIRST + i, False)
            s.texture(g.M_MARK_FIRST + i, tex.white, g.MARKER_TINT)
            s.show(g.M_MARK_FIRST + i, False)
            for slot in range(g.MONTH_CAP):
                n = i * g.MONTH_CAP + slot
                s.texture(g.M_PILL_IMG_FIRST + n, tex.pill, None)
                s.hide_pill(g.M_PILL_IMG_FIRST + n, g.M_PILL_LBL_FIRST + n)
        _prepare_key(s, tex, g.M_KEY_IMG_FIRST, g.M_KEY_LBL_FIRST)
        self._weekday_names(cfg.get("first_day", "mon"), names)

    def _weekday_names(self, first_day: str, names: Any) -> None:
        s = self._s
        order = s.call("weekday order", lambda: weekday_order(first_day), None)
        if order is None or names is None:
            return
        for column, weekday in enumerate(order):
            text = s.call("weekday name %d" % column, lambda weekday=weekday: names.weekday_short(weekday), "")
            s.label(g.M_WEEKDAY_FIRST + column, text)

    def key(self, now: datetime, cfg: Dict[str, Any], alarms: list) -> tuple:
        """What the month body depends on besides the cache, the time format and the color key."""
        return (now.year, now.month, now.day, cfg.get("first_day", "mon"), bool(cfg.get("week_numbers")),
                bool(cfg.get("mark_alarm_days")), tuple(alarm_signature(a) for a in alarms))

    def rebuild(self, body: Body) -> bool:
        """Set every control of the month; True when all of them succeeded (otherwise the next tick retries)."""
        s, now, cfg = self._s, body.now, body.cfg
        first_day = cfg.get("first_day", "mon")
        ok = True
        title = s.call("month header", lambda: formats.format_date(now.date(), MONTH_FORMAT, body.names), None)
        ok &= title is not None and s.label(g.M_TITLE, title)
        cells = s.call("month grid", lambda: month_grid(now.year, now.month, first_day), None)
        if cells is None:
            return False
        for i, value in enumerate(cells):
            ok &= s.label(g.M_NUM_FIRST + i, "" if value is None else str(value))
            ok &= s.show(g.M_BOX_FIRST + i, value is not None)
        ok &= self._weeks(cells, now, first_day, bool(cfg.get("week_numbers")))
        ok &= self._today(now, first_day)
        marked = set()
        if cfg.get("mark_alarm_days"):
            marked = s.call("alarm days", lambda: alarm_days(body.alarms, now.year, now.month), set())
        for i, value in enumerate(cells):
            ok &= s.show(g.M_MARK_FIRST + i, value is not None and value in marked)
        ok &= self._pills(cells, body)
        ok &= _draw_key(s, body.key, g.M_KEY_IMG_FIRST, g.M_KEY_LBL_FIRST)
        return bool(ok)

    def _weeks(self, cells, now: datetime, first_day: str, wanted: bool) -> bool:
        s = self._s
        weeks = None
        if wanted and first_day == "mon":
            weeks = s.call("week numbers", lambda: week_numbers(now.year, now.month), None)
        ok = True
        for row in range(g.ROWS):
            used = any(value is not None for value in cells[row * g.COLUMNS:(row + 1) * g.COLUMNS])
            number = weeks[row] if weeks is not None and used else None
            ok &= s.label(g.M_WEEK_FIRST + row, "" if number is None else str(number))
            ok &= s.show(g.M_WEEK_FIRST + row, number is not None)
        return bool(ok)

    def _today(self, now: datetime, first_day: str) -> bool:
        s = self._s
        index = s.call("today index", lambda: today_index(now.year, now.month, now.day, first_day), None)
        if index is None:
            return s.show(g.M_TODAY, False)
        box = cell_rect(index)
        return bool(s.move(g.M_TODAY, box.left, box.top) & s.show(g.M_TODAY, True))

    def _pills(self, cells, body: Body) -> bool:
        s = self._s
        days = s.call("month events", lambda: lay.month_days(body.cache, body.now.year, body.now.month), {})
        ok = True
        for index, day in enumerate(cells):
            shown, extra = days.get(day, ([], 0)) if day is not None else ([], 0)
            for slot in range(g.MONTH_CAP):
                n = index * g.MONTH_CAP + slot
                img, lbl = g.M_PILL_IMG_FIRST + n, g.M_PILL_LBL_FIRST + n
                if slot < len(shown):
                    event = shown[slot]
                    chars = lay.chars_for_width(lay.text_rect(lay.month_pill_rect(index, slot)).width)
                    text = s.call("pill text", lambda event=event: lay.pill_label(event, body.time_format, chars), "")
                    ok &= s.pill(img, lbl, text, event.get("color"))
                else:
                    ok &= s.hide_pill(img, lbl)
            ok &= s.label(g.M_PLUS_FIRST + index, "+%d" % extra if extra else "")
        return bool(ok)


# --- day view ----------------------------------------------------------------------------------------------------------

class DayView:
    name = "day"
    header_ids = (g.D_TIME, g.D_DATE, g.D_NEXT)
    stamp_id = g.D_STAMP

    def __init__(self, surface: Surface) -> None:
        self._s = surface

    def apply(self, tex: Textures, cfg: Dict[str, Any], names: Any) -> None:
        s = self._s
        s.texture(g.D_NOW, tex.white, g.NOW_TINT)
        s.move(g.D_NOW, g.LINE_LEFT, lay.line_y(g.WINDOW_BEFORE) - g.NOW_HEIGHT // 2)
        for i in range(g.HOUR_LABELS):
            s.texture(g.D_LINE_FIRST + i, tex.white, g.LINE_TINT)
            s.show(g.D_LINE_FIRST + i, False)
            s.show(g.D_HOUR_FIRST + i, False)
        for i in range(g.HALF_LINES):
            s.texture(g.D_HALF_FIRST + i, tex.white, g.HALF_LINE_TINT)
            s.show(g.D_HALF_FIRST + i, False)
        for i in range(g.HALF_LABELS):
            s.show(g.D_HALF_LBL_FIRST + i, False)
        for i in range(g.ALLDAY_MAX):
            s.texture(g.D_ALLDAY_IMG_FIRST + i, tex.pill, None)
        s.hide_row(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST, g.ALLDAY_MAX)
        s.label(g.D_ALLDAY_MORE, "")
        for i in range(g.DAY_POOL):
            s.texture(g.D_PILL_IMG_FIRST + i, tex.pill, None)
        s.hide_row(g.D_PILL_IMG_FIRST, g.D_PILL_LBL_FIRST, g.DAY_POOL)
        for i in range(g.MORE_LABELS):
            s.label(g.D_MORE_FIRST + i, "")
        _prepare_key(s, tex, g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST)

    def key(self, now: datetime, cfg: Dict[str, Any], alarms: list) -> tuple:
        """The day body moves once a minute (the window start) and rolls over with the date."""
        return (lay.window_start(now), now.date())

    def rebuild(self, body: Body) -> bool:
        s, now = self._s, body.now
        start = lay.window_start(now)
        ok = self._hours(start, body.time_format)
        ok &= self._all_day(body)
        plan = s.call("day plan", lambda: lay.plan_timed(lay.window_events(body.cache, start), start),
                      lay.DayPlan([], []))
        ok &= self._timed(plan, body.time_format)
        ok &= self._more(plan)
        ok &= _draw_key(s, body.key, g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST)
        return bool(ok)

    def _hours(self, start: datetime, time_format: str) -> bool:
        s = self._s
        marks = s.call("hour marks", lambda: lay.hour_marks(start), [])
        ok = True
        for i in range(g.HOUR_LABELS):
            line, label = g.D_LINE_FIRST + i, g.D_HOUR_FIRST + i
            if i >= len(marks):
                ok &= s.show(line, False) & s.show(label, False)
                continue
            when, minutes = marks[i]
            y = lay.line_y(minutes)
            text = s.call("hour label", lambda when=when: lay.hour_label(when, time_format), "")
            ok &= s.move(line, g.LINE_LEFT, y) & s.move(label, g.HOUR_LABEL_LEFT, y - g.LINE_H // 2)
            ok &= s.label(label, text) & s.show(line, True) & s.show(label, True)
        halves = s.call("half marks", lambda: lay.half_marks(start), [])
        labelled = lay.half_labels_shown(g.PX_PER_MINUTE)
        for i in range(g.HALF_LINES):
            line, label = g.D_HALF_FIRST + i, g.D_HALF_LBL_FIRST + i
            if i < len(halves):
                when, minutes = halves[i]
                y = lay.line_y(minutes)
                ok &= s.move(line, g.LINE_LEFT, y) & s.show(line, True)
                ok &= self._s.half_label(label, y, when, time_format, labelled)
            else:
                ok &= s.show(line, False) & s.show(label, False)
        return bool(ok)


    def _all_day(self, body: Body) -> bool:
        s = self._s
        events = s.call("all-day events", lambda: lay.all_day_events(body.cache, body.now.date()), [])
        labels = [lay.clean_text(e.get("title")) or lay.NO_TITLE for e in events]
        plan = s.call("all-day plan", lambda: lay.plan_row(
            labels, g.ALLDAY_LEFT, g.ALLDAY_TOP, g.ALLDAY_HEIGHT, g.ALLDAY_WIDTH, max_chars=g.ALLDAY_MAX_CHARS,
            limit=g.ALLDAY_MAX, more_width=g.ALLDAY_MORE_WIDTH), lay.RowPlan([], 0, g.ALLDAY_LEFT))
        ok = s.draw_row(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST, g.ALLDAY_MAX, plan,
                        [e.get("color") for e in events])
        if plan.hidden:
            ok &= s.move(g.D_ALLDAY_MORE, plan.more_left, g.ALLDAY_TOP)
        return bool(ok & s.label(g.D_ALLDAY_MORE, "+%d" % plan.hidden if plan.hidden else ""))

    def _timed(self, plan: lay.DayPlan, time_format: str) -> bool:
        s = self._s
        ok = True
        for i in range(g.DAY_POOL):
            img, lbl = g.D_PILL_IMG_FIRST + i, g.D_PILL_LBL_FIRST + i
            if i >= len(plan.pills):
                ok &= s.hide_pill(img, lbl)
                continue
            pill = plan.pills[i]
            rect = lay.timed_pill_rect(pill)
            chars = lay.chars_for_width(lay.text_rect(rect).width)
            text = s.call("pill text", lambda pill=pill: lay.pill_label(pill.event, time_format, chars), "")
            ok &= s.pill(img, lbl, text, pill.event.get("color"), rect)
        return bool(ok)

    def _more(self, plan: lay.DayPlan) -> bool:
        s = self._s
        ok = True
        for i in range(g.MORE_LABELS):
            label = g.D_MORE_FIRST + i
            if i < len(plan.more):
                minutes, count = plan.more[i]
                rect = lay.more_label_rect(minutes)
                ok &= s.move(label, rect.left, rect.top)
                ok &= s.label(label, "+%d" % count)
            else:
                ok &= s.label(label, "")
        return bool(ok)


# --- week view ---------------------------------------------------------------------------------------------------------------

class WeekView:
    """Seven day columns under one time axis fitted to the week's timed events (see calendar_layout, "the week view")."""
    name = "week"
    header_ids = (g.W_TIME, g.W_DATE, g.W_NEXT)
    stamp_id = g.W_STAMP

    def __init__(self, surface: Surface) -> None:
        self._s = surface

    def apply(self, tex: Textures, cfg: Dict[str, Any], names: Any) -> None:
        s = self._s
        s.texture(g.W_TODAY, tex.pill, g.HIGHLIGHT_TINT)
        s.show(g.W_TODAY, False)
        s.texture(g.W_NOW, tex.white, g.NOW_TINT)
        s.show(g.W_NOW, False)
        for i in range(g.WEEK_HOUR_MARKS):
            s.texture(g.W_LINE_FIRST + i, tex.white, g.LINE_TINT)
            s.show(g.W_LINE_FIRST + i, False)
            s.show(g.W_HOUR_FIRST + i, False)
        for i in range(g.WEEK_HALF_MARKS):
            s.texture(g.W_HALF_FIRST + i, tex.white, g.HALF_LINE_TINT)
            s.show(g.W_HALF_FIRST + i, False)
        for i in range(g.WEEK_HALF_LABELS):
            s.show(g.W_HALF_LBL_FIRST + i, False)
        for i in range(g.WEEK_DAYS):
            s.texture(g.W_MARK_FIRST + i, tex.white, g.MARKER_TINT)
            s.show(g.W_MARK_FIRST + i, False)
            s.texture(g.W_ALLDAY_IMG_FIRST + i, tex.pill, None)
            s.label(g.W_ALLDAY_MORE_FIRST + i, "")
        s.hide_row(g.W_ALLDAY_IMG_FIRST, g.W_ALLDAY_LBL_FIRST, g.WEEK_DAYS)
        pool = g.WEEK_DAYS * g.WEEK_DAY_POOL
        for i in range(pool):
            s.texture(g.W_PILL_IMG_FIRST + i, tex.pill, None)
        s.hide_row(g.W_PILL_IMG_FIRST, g.W_PILL_LBL_FIRST, pool)
        for i in range(g.WEEK_DAYS * g.WEEK_MORE_PER_DAY):
            s.label(g.W_MORE_FIRST + i, "")
        _prepare_key(s, tex, g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST)

    def date_text(self, now: datetime, cfg: Dict[str, Any], names: Any) -> str:
        """The header's date label: "23 – 29 November" (+ "Week 48" when wanted)."""
        first_day = cfg.get("first_day", "mon")
        return lay.week_title(week_dates(now.date(), first_day), names, first_day, bool(cfg.get("week_numbers")))

    def key(self, now: datetime, cfg: Dict[str, Any], alarms: list) -> tuple:
        """The week body moves once a minute (the now line) and changes with the week, the date and the options."""
        first_day = cfg.get("first_day", "mon")
        return (week_dates(now.date(), first_day)[0], now.date(), now.hour * 60 + now.minute, first_day,
                bool(cfg.get("week_numbers")), bool(cfg.get("mark_alarm_days")),
                tuple(alarm_signature(a) for a in alarms))

    def rebuild(self, body: Body) -> bool:
        s, now = self._s, body.now
        days = s.call("week days", lambda: week_dates(now.date(), body.cfg.get("first_day", "mon")), None)
        if days is None:
            return False
        per_day = s.call("week events", lambda: [calendar_cache.events_for_day(body.cache, d) for d in days],
                         [[] for _ in days])
        timed = [lay.timed_events(events) for events in per_day]
        lo, hi = s.call("week range", lambda: lay.week_range(days, timed), g.WEEK_DEFAULT_RANGE)
        ok = self._heads(days, body)
        ok &= self._hours(lo, hi, body.time_format)
        ok &= self._all_day(per_day)
        ok &= self._timed(days, timed, lo, hi, body.time_format)
        ok &= self._now(days.index(now.date()), now, lo, hi)
        ok &= _draw_key(s, body.key, g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST)
        return bool(ok)

    def _heads(self, days: List[Any], body: Body) -> bool:
        s = self._s
        ok = s.place(g.W_TODAY, lay.week_today_rect(days.index(body.now.date()))) & s.show(g.W_TODAY, True)
        marked = set()
        if body.cfg.get("mark_alarm_days"):
            marked = s.call("alarm days", lambda: alarm_dates(body.alarms, days), set())
        for i, day in enumerate(days):
            text = s.call("week head", lambda day=day: lay.week_head_text(day, body.names), "")
            ok &= s.label(g.W_HEAD_FIRST + i, text) & s.show(g.W_MARK_FIRST + i, day in marked)
        return bool(ok)

    def _hours(self, lo: int, hi: int, time_format: str) -> bool:
        s = self._s
        start = datetime(2000, 1, 1) + timedelta(minutes=lo)       # only its hours matter (the labels)
        hours = s.call("week hour marks", lambda: lay.hour_marks(start, hi - lo, g.WEEK_HOUR_MARKS, True), [])
        halves = s.call("week half marks", lambda: lay.half_marks(start, hi - lo, g.WEEK_HALF_MARKS, True), [])
        ok = True
        for i in range(g.WEEK_HOUR_MARKS):
            line, label = g.W_LINE_FIRST + i, g.W_HOUR_FIRST + i
            if i >= len(hours):
                ok &= s.show(line, False) & s.show(label, False)
                continue
            when, minutes = hours[i]
            y = lay.week_line_y(minutes, lo, hi)
            text = s.call("hour label", lambda when=when: lay.hour_label(when, time_format), "")
            ok &= s.move(line, g.WEEK_GRID_LEFT, y) & s.move(label, g.HOUR_LABEL_LEFT, y - g.LINE_H // 2)
            ok &= s.label(label, text) & s.show(line, True) & s.show(label, True)
        labelled = lay.half_labels_shown(lay.week_scale(lo, hi))
        for i in range(g.WEEK_HALF_MARKS):
            line = g.W_HALF_FIRST + i
            if i < len(halves):
                when, minutes = halves[i]
                y = lay.week_line_y(minutes, lo, hi)
                ok &= s.move(line, g.WEEK_GRID_LEFT, y) & s.show(line, True)
            else:
                ok &= s.show(line, False)
        for i in range(g.WEEK_HALF_LABELS):
            label = g.W_HALF_LBL_FIRST + i
            if i < len(halves):
                when, minutes = halves[i]
                y = lay.week_line_y(minutes, lo, hi)
                ok &= self._s.half_label(label, y, when, time_format, labelled)
            else:
                ok &= s.show(label, False)
        return bool(ok)


    def _all_day(self, per_day: List[Any]) -> bool:
        s = self._s
        ok = True
        for i, events in enumerate(per_day):
            img, lbl, more = g.W_ALLDAY_IMG_FIRST + i, g.W_ALLDAY_LBL_FIRST + i, g.W_ALLDAY_MORE_FIRST + i
            shown = [e for e in events if e.get("all_day") is True]
            found = s.call("week all-day", lambda events=events, i=i: lay.week_all_day(events, i), (None, 0))
            item, extra = found
            if item is None:
                ok &= s.hide_pill(img, lbl) & s.label(more, "")
                continue
            ok &= s.pill(img, lbl, item.text, shown[0].get("color"), item.pill)
            if extra:
                rect = lay.week_all_day_more_rect(i)
                ok &= s.move(more, rect.left, rect.top)
            ok &= s.label(more, "+%d" % extra if extra else "")
        return bool(ok)

    def _timed(self, days: List[Any], timed: List[Any], lo: int, hi: int, time_format: str) -> bool:
        s = self._s
        ok = True
        for i, day in enumerate(days):
            plan = s.call("week plan", lambda i=i, day=day: lay.week_day_plan(timed[i], day, lo, hi),
                          lay.DayPlan([], []))
            more = bool(plan.more)
            for slot in range(g.WEEK_DAY_POOL):
                n = i * g.WEEK_DAY_POOL + slot
                img, lbl = g.W_PILL_IMG_FIRST + n, g.W_PILL_LBL_FIRST + n
                if slot >= len(plan.pills):
                    ok &= s.hide_pill(img, lbl)
                    continue
                pill = plan.pills[slot]
                rect = lay.week_pill_rect(pill, i, lo, hi, more)
                chars = lay.chars_for_width(lay.text_rect(rect).width)
                text = s.call("pill text", lambda pill=pill, chars=chars: lay.pill_label(
                    pill.event, time_format, chars, g.WEEK_MIN_TITLE_CHARS), "")
                ok &= s.pill(img, lbl, text, pill.event.get("color"), rect)
            for j in range(g.WEEK_MORE_PER_DAY):
                label = g.W_MORE_FIRST + i * g.WEEK_MORE_PER_DAY + j
                if j < len(plan.more):
                    minutes, count = plan.more[j]
                    rect = lay.week_more_rect(i, minutes, lo, hi)
                    ok &= s.move(label, rect.left, rect.top) & s.label(label, "+%d" % count)
                else:
                    ok &= s.label(label, "")
        return bool(ok)

    def _now(self, index: int, now: datetime, lo: int, hi: int) -> bool:
        s = self._s
        rect = lay.week_now_rect(index, now, lo, hi)
        if rect is None:
            return s.show(g.W_NOW, False)
        return bool(s.place(g.W_NOW, rect) & s.show(g.W_NOW, True))
