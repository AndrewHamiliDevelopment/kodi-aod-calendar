"""Calendar AOD mode: pure grid / week / alarm-day maths and CalendarMode against fake controls."""
from __future__ import annotations

import calendar
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import pytest

from resources.lib import log
from resources.lib.aod import formats, modes_calendar
from resources.lib.aod.modes_calendar import (CalendarMode, alarm_days, grid_cell, month_grid, today_index,
                                              week_numbers, weekday_order)
from tests.helpers import T, make_alarm

FIXTURES = Path(__file__).parent / "fixtures"
GRIDS = json.loads((FIXTURES / "grids.json").read_text(encoding="utf-8"))
WEEKS = json.loads((FIXTURES / "weeks.json").read_text(encoding="utf-8"))


# --- fixtures -------------------------------------------------------------------------------

def test_grid_fixture_is_a_plain_list_with_the_required_cases():
    assert isinstance(GRIDS, list)
    keys = {(c["year"], c["month"], c["first"]) for c in GRIDS}
    for required in ((2026, 11, "mon"), (2026, 11, "sun"), (2026, 11, "sat"), (2026, 2, "mon"),
                     (2028, 2, "mon"), (2030, 12, "mon"), (2027, 2, "mon"), (2027, 1, "mon")):
        assert required in keys
    assert all(len(c["expect"]) == 42 for c in GRIDS)
    assert any(c["expect"][35:] != [None] * 7 for c in GRIDS)              # a six-row month
    assert any(c["expect"][28:] == [None] * 14 for c in GRIDS)             # a four-row month, padded


@pytest.mark.parametrize("case", GRIDS, ids=lambda c: "%d-%02d-%s" % (c["year"], c["month"], c["first"]))
def test_month_grid_fixture(case):
    assert month_grid(case["year"], case["month"], case["first"]) == case["expect"]


def test_week_fixture_has_the_required_cases():
    got = {(c["year"], c["month"]): c["expect"] for c in WEEKS}
    assert got[(2026, 11)] == [44, 45, 46, 47, 48, 49]
    assert got[(2027, 1)] == [53, 1, 2, 3, 4, 5]


@pytest.mark.parametrize("case", WEEKS, ids=lambda c: "%d-%02d" % (c["year"], c["month"]))
def test_week_numbers_fixture(case):
    assert week_numbers(case["year"], case["month"]) == case["expect"]


# --- month_grid -----------------------------------------------------------------------------

def test_november_2026_monday_first():                                  # Nov 1 2026 is a Sunday
    g = month_grid(2026, 11, "mon")
    assert len(g) == 42 and g[6] == 1 and g[35] == 30 and g[:6] == [None] * 6 and g[36:] == [None] * 6


def test_sunday_first():
    assert month_grid(2026, 11, "sun")[0] == 1


def test_saturday_first_starts_on_the_second_cell():
    assert month_grid(2026, 11, "sat")[1] == 1


def test_leap_february():
    assert sum(d is not None for d in month_grid(2028, 2, "mon")) == 29
    assert sum(d is not None for d in month_grid(2026, 2, "mon")) == 28


def test_every_grid_is_42_cells_with_consecutive_days_for_a_span_of_years():
    for year in (2024, 2025, 2026, 2027):
        for month in range(1, 13):
            for first in ("mon", "sun", "sat"):
                g = month_grid(year, month, first)
                days = [d for d in g if d is not None]
                assert len(g) == 42
                assert days == list(range(1, calendar.monthrange(year, month)[1] + 1))
                start = g.index(1)
                assert g[start:start + len(days)] == days                # no gaps inside the month


@pytest.mark.parametrize("bad", ["", "fri", "MON", None, 1])
def test_month_grid_rejects_an_unknown_first_day(bad):
    with pytest.raises(ValueError):
        month_grid(2026, 11, bad)


# --- week_numbers ---------------------------------------------------------------------------

def test_week_numbers_has_six_entries_always():
    for month in range(1, 13):
        assert len(week_numbers(2026, month)) == 6


def test_week_numbers_cross_the_year_boundary():
    assert week_numbers(2027, 1) == [53, 1, 2, 3, 4, 5]
    assert week_numbers(2030, 12)[-1] == 1                              # the last row is in January 2031


def test_week_numbers_match_isocalendar_of_each_rows_first_cell():
    for y, m in ((2026, 11), (2026, 3), (2028, 2)):
        first = date(y, m, 1)
        start = first.toordinal() - first.weekday()
        assert week_numbers(y, m) == [date.fromordinal(start + 7 * r).isocalendar()[1] for r in range(6)]


# --- alarm_days -----------------------------------------------------------------------------

def test_alarm_days():
    a = make_alarm(days=[1], time="06:30")
    assert alarm_days([a], 2026, 11) == {2, 9, 16, 23, 30}
    assert alarm_days([make_alarm(days=[], one_shot_date="2026-11-14")], 2026, 11) == {14}
    assert alarm_days([make_alarm(enabled=False)], 2026, 11) == set()


def test_one_shot_in_another_month_marks_nothing():
    assert alarm_days([make_alarm(days=[], one_shot_date="2026-12-14")], 2026, 11) == set()


def test_a_weekday_alarm_marks_every_weekday():
    got = alarm_days([make_alarm(days=[1, 2, 3, 4, 5])], 2026, 11)
    assert got == {d for d in range(1, 31) if date(2026, 11, d).isoweekday() <= 5}


def test_several_alarms_on_one_day_are_one_mark_and_disabled_ones_do_not_add():
    alarms = [make_alarm(id="a", days=[1]), make_alarm(id="b", days=[1], time="07:00"),
              make_alarm(id="c", days=[], one_shot_date="2026-11-09"),
              make_alarm(id="d", days=[2], enabled=False)]
    assert alarm_days(alarms, 2026, 11) == {2, 9, 16, 23, 30}


def test_malformed_alarms_are_skipped_not_fatal():
    good = make_alarm(days=[1])
    bad = [None, 5, "x", {}, {"enabled": True, "days": 3}, {"enabled": True, "one_shot_date": "garbage"}]
    assert alarm_days(bad + [good], 2026, 11) == {2, 9, 16, 23, 30}
    assert alarm_days([], 2026, 11) == set()


# --- weekday_order / grid_cell / today_index ------------------------------------------------

def test_weekday_order():
    assert weekday_order("mon") == list(range(7))
    assert weekday_order("sun") == [6, 0, 1, 2, 3, 4, 5]
    assert weekday_order("sat") == [5, 6, 0, 1, 2, 3, 4]


def test_weekday_order_rejects_unknown():
    with pytest.raises(ValueError):
        weekday_order("fri")


def test_grid_cell():
    assert grid_cell(0) == (0, 0) and grid_cell(6) == (0, 6) and grid_cell(7) == (1, 0)
    assert grid_cell(19) == (2, 5) and grid_cell(41) == (5, 6)


@pytest.mark.parametrize("bad", [-1, 42])
def test_grid_cell_out_of_range(bad):
    with pytest.raises(ValueError):
        grid_cell(bad)


def test_today_index_in_the_month():
    assert today_index(2026, 11, 1, "mon") == 6
    assert today_index(2026, 11, 14, "mon") == 19
    assert today_index(2026, 11, 30, "mon") == 35
    assert today_index(2026, 11, 1, "sun") == 0
    assert today_index(2026, 11, 1, "sat") == 1


def test_today_index_matches_the_grid():
    for first in ("mon", "sun", "sat"):
        g = month_grid(2026, 2, first)
        for day in (1, 14, 28):
            assert g[today_index(2026, 2, day, first)] == day


@pytest.mark.parametrize("day", [0, -3, 31, 32])
def test_today_index_outside_the_month_is_none(day):
    assert today_index(2026, 11, day, "mon") is None


# --- constants / geometry -------------------------------------------------------------------

def test_id_constants():
    m = modes_calendar
    assert (m.ID_GROUP, m.ID_MONTH, m.ID_WEEKDAY_FIRST, m.ID_DAY_FIRST, m.ID_WEEK_FIRST, m.ID_TODAY,
            m.ID_MARKER_FIRST, m.ID_TIME, m.ID_DATE, m.ID_NEXT) == (
        9200, 9201, 9202, 9210, 9260, 9270, 9280, 9330, 9331, 9332)


def test_today_position_follows_the_grid_geometry():
    assert modes_calendar.today_position(0) == (180, 270)
    assert modes_calendar.today_position(19) == (170 + 5 * 140 + 10, 270 + 2 * 110)


# --- CalendarMode ---------------------------------------------------------------------------

class FakeControl:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def _do(self, name, *args):
        if name in self.fail:
            raise RuntimeError("control failed: " + name)
        self.calls.append((name,) + args)

    def setImage(self, path):
        self._do("setImage", path)

    def setColorDiffuse(self, color):
        self._do("setColorDiffuse", color)

    def setVisible(self, flag):
        self._do("setVisible", flag)

    def setLabel(self, text):
        self._do("setLabel", text)

    def setPosition(self, x, y):
        self._do("setPosition", x, y)

    def named(self, name):
        return [c[1:] for c in self.calls if c[0] == name]

    def last(self, name):
        return self.named(name)[-1]


class FakeWindow:
    def __init__(self, fails=None):
        self.fails = fails or {}
        self.controls = {}

    def getControl(self, cid):
        if cid not in self.controls:
            self.controls[cid] = FakeControl(self.fails.get(cid, ()))
        return self.controls[cid]

    def total_calls(self, ids):
        return sum(len(self.getControl(c).calls) for c in ids)


M = modes_calendar
DAY_IDS = list(range(M.ID_DAY_FIRST, M.ID_DAY_FIRST + 42))
WEEK_IDS = list(range(M.ID_WEEK_FIRST, M.ID_WEEK_FIRST + 6))
MARKER_IDS = list(range(M.ID_MARKER_FIRST, M.ID_MARKER_FIRST + 42))
GRID_IDS = [M.ID_MONTH] + DAY_IDS + WEEK_IDS + [M.ID_TODAY] + MARKER_IDS

NOW = T(2026, 11, 14, 18, 30, 5)                                        # a Saturday


def cal_cfg(**over):
    cfg = {"first_day": "mon", "week_numbers": False, "mark_alarm_days": True, "time_format": "24h"}
    cfg.update(over)
    return cfg


def monday_alarm(**over):
    return make_alarm(days=[1], time="06:30", **over)


def make(cfg=None, alarms=None, window=None, snooze=None):
    window = window or FakeWindow()
    cfg = cfg or cal_cfg()
    alarms = [monday_alarm()] if alarms is None else alarms
    holder = {"snooze": snooze}
    mode = CalendarMode(window, cfg, alarms=alarms, names=formats.ENGLISH, addon_dir="/addon",
                        read_snooze=lambda: holder["snooze"])
    mode.apply(cfg, alarms)
    mode.holder = holder
    return mode, window


def labels(window, ids):
    return [window.getControl(c).last("setLabel")[0] for c in ids]


def visible(window, ids):
    return [window.getControl(c).last("setVisible")[0] for c in ids]


def test_apply_sets_weekday_headers_textures_and_tints():
    mode, w = make()
    assert [w.getControl(M.ID_WEEKDAY_FIRST + i).last("setLabel")[0] for i in range(7)] == [
        "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    white = "/addon/resources/media/white.png".replace("/", __import__("os").sep)
    today = w.getControl(M.ID_TODAY)
    assert today.named("setImage") == [(white,)] and today.named("setColorDiffuse") == [("40FFFFFF",)]
    for cid in MARKER_IDS:
        c = w.getControl(cid)
        assert c.named("setImage") == [(white,)] and c.named("setColorDiffuse") == [("FFFFB000",)]


@pytest.mark.parametrize("first,expect", [("sun", ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]),
                                          ("sat", ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"])])
def test_apply_orders_headers_by_first_day(first, expect):
    mode, w = make(cal_cfg(first_day=first))
    assert [w.getControl(M.ID_WEEKDAY_FIRST + i).last("setLabel")[0] for i in range(7)] == expect


def test_apply_without_names_uses_kodi_names(monkeypatch):
    class Stub:
        def weekday_short(self, i):
            return "w%d" % i

        def month_long(self, i):
            return "m%d" % i

    monkeypatch.setattr(formats, "KodiNames", Stub)
    w = FakeWindow()
    mode = CalendarMode(w, cal_cfg(), alarms=[], addon_dir="/a")
    mode.apply(cal_cfg(), [])
    assert w.getControl(M.ID_WEEKDAY_FIRST).last("setLabel") == ("w0",)


def test_apply_hides_highlight_and_markers_until_the_first_tick():
    mode, w = make()
    assert w.getControl(M.ID_TODAY).named("setVisible") == [(False,)]
    assert all(w.getControl(c).named("setVisible") == [(False,)] for c in MARKER_IDS)


def test_first_tick_builds_the_grid():
    mode, w = make()
    mode.tick(NOW)
    assert w.getControl(M.ID_MONTH).last("setLabel") == ("November 2026",)
    texts = labels(w, DAY_IDS)
    assert texts[6] == "1" and texts[35] == "30" and texts[:6] == [""] * 6 and texts[36:] == [""] * 6
    assert texts[19] == "14"


def test_first_tick_places_the_highlight_on_today():
    mode, w = make()
    mode.tick(NOW)
    today = w.getControl(M.ID_TODAY)
    assert today.last("setPosition") == (880, 490) and today.last("setVisible") == (True,)


def test_markers_only_on_alarm_days():
    mode, w = make()                                                    # Mondays: 2 9 16 23 30
    mode.tick(NOW)
    shown = {i - 5 for i, flag in enumerate(visible(w, MARKER_IDS)) if flag}
    assert shown == {2, 9, 16, 23, 30}


def test_markers_hidden_when_mark_alarm_days_is_off():
    mode, w = make(cal_cfg(mark_alarm_days=False))
    mode.tick(NOW)
    assert not any(visible(w, MARKER_IDS))


def test_markers_skip_a_disabled_alarm():
    mode, w = make(alarms=[monday_alarm(enabled=False)])
    mode.tick(NOW)
    assert not any(visible(w, MARKER_IDS))


def test_week_numbers_hidden_by_default():
    mode, w = make()
    mode.tick(NOW)
    assert labels(w, WEEK_IDS) == [""] * 6 and not any(visible(w, WEEK_IDS))


def test_week_numbers_shown_for_monday_first_when_enabled():
    mode, w = make(cal_cfg(week_numbers=True))
    mode.tick(NOW)
    assert labels(w, WEEK_IDS) == ["44", "45", "46", "47", "48", "49"] and all(visible(w, WEEK_IDS))


@pytest.mark.parametrize("first", ["sun", "sat"])
def test_week_numbers_hidden_unless_monday_first(first):
    mode, w = make(cal_cfg(week_numbers=True, first_day=first))
    mode.tick(NOW)
    assert labels(w, WEEK_IDS) == [""] * 6 and not any(visible(w, WEEK_IDS))


def test_sunday_first_grid_and_highlight():
    mode, w = make(cal_cfg(first_day="sun"))
    mode.tick(NOW)
    assert labels(w, DAY_IDS)[0] == "1"
    assert w.getControl(M.ID_TODAY).last("setPosition") == (1020, 380)                  # day 14 -> idx 13 -> row 1, column 6


def test_a_second_tick_the_same_day_does_not_touch_the_grid_but_updates_the_pane():
    mode, w = make()
    mode.tick(NOW)
    grid_before = w.total_calls(GRID_IDS)
    pane_before = w.total_calls([M.ID_TIME, M.ID_DATE, M.ID_NEXT])
    mode.tick(T(2026, 11, 14, 18, 31, 5))
    assert w.total_calls(GRID_IDS) == grid_before
    assert w.total_calls([M.ID_TIME, M.ID_DATE, M.ID_NEXT]) > pane_before
    assert w.getControl(M.ID_TIME).last("setLabel") == ("18:31",)


def test_a_tick_after_midnight_rebuilds_and_moves_the_highlight():
    mode, w = make()
    mode.tick(T(2026, 11, 14, 23, 59, 59))
    mode.tick(T(2026, 11, 15, 0, 0, 0))
    assert w.getControl(M.ID_TODAY).last("setPosition") == (170 + 6 * 140 + 10, 270 + 2 * 110)
    assert len(w.getControl(M.ID_TODAY).named("setPosition")) == 2


def test_month_rollover_changes_the_header_and_grid():
    mode, w = make()
    mode.tick(T(2026, 11, 30, 23, 59, 59))
    mode.tick(T(2026, 12, 1, 0, 0, 0))
    assert w.getControl(M.ID_MONTH).last("setLabel") == ("December 2026",)
    assert labels(w, DAY_IDS)[1] == "1"                                  # Dec 1 2026 is a Tuesday


def test_applying_new_alarms_rebuilds():
    mode, w = make()
    mode.tick(NOW)
    before = w.total_calls(MARKER_IDS)
    mode.apply(cal_cfg(), [make_alarm(days=[], one_shot_date="2026-11-20")])
    mode.tick(NOW)
    assert w.total_calls(MARKER_IDS) > before
    assert {i - 5 for i, flag in enumerate(visible(w, MARKER_IDS)) if flag} == {20}


def test_applying_the_same_config_forces_a_rebuild():
    mode, w = make()
    mode.tick(NOW)
    before = len(w.getControl(M.ID_MONTH).named("setLabel"))
    mode.apply(cal_cfg(), [monday_alarm()])
    mode.tick(NOW)
    assert len(w.getControl(M.ID_MONTH).named("setLabel")) == before + 1


def test_the_alarm_list_changing_without_apply_is_noticed_by_the_signature():
    alarms = [monday_alarm()]
    mode, w = make(alarms=alarms)
    mode.tick(NOW)
    before = w.total_calls(MARKER_IDS)
    alarms[0]["days"] = [2]                                              # same list object, edited in place
    mode.tick(NOW)
    assert w.total_calls(MARKER_IDS) > before


def test_right_pane_text_24h():
    mode, w = make()
    mode.tick(NOW)
    assert w.getControl(M.ID_TIME).last("setLabel") == ("18:30",)
    assert w.getControl(M.ID_DATE).last("setLabel") == ("Saturday, 14 November",)


def test_right_pane_time_12h_has_a_suffix():
    mode, w = make(cal_cfg(time_format="12h"))
    mode.tick(NOW)
    assert w.getControl(M.ID_TIME).last("setLabel") == ("6:30 PM",)
    mode.tick(T(2026, 11, 14, 0, 5))
    assert w.getControl(M.ID_TIME).last("setLabel") == ("12:05 AM",)


def test_next_alarm_line():
    mode, w = make()
    mode.tick(NOW)
    assert w.getControl(M.ID_NEXT).last("setLabel") == ("Alarm Mon 06:30",)


def test_next_alarm_line_is_empty_without_alarms():
    mode, w = make(alarms=[])
    mode.tick(NOW)
    assert w.getControl(M.ID_NEXT).last("setLabel") == ("",)


def test_next_alarm_line_while_snoozed():
    mode, w = make(snooze=T(2026, 11, 14, 18, 39))
    mode.tick(NOW)
    assert w.getControl(M.ID_NEXT).last("setLabel") == ("Snoozed until 18:39",)
    mode.holder["snooze"] = None
    mode.tick(NOW)
    assert w.getControl(M.ID_NEXT).last("setLabel") == ("Alarm Mon 06:30",)


def test_without_a_snooze_reader_there_is_no_snooze():
    w = FakeWindow()
    mode = CalendarMode(w, cal_cfg(), alarms=[monday_alarm()], names=formats.ENGLISH, addon_dir="/a")
    mode.apply(cal_cfg(), [monday_alarm()])
    mode.tick(NOW)
    assert w.getControl(M.ID_NEXT).last("setLabel") == ("Alarm Mon 06:30",)


def test_a_failing_snooze_reader_falls_back_to_the_next_alarm(monkeypatch):
    monkeypatch.setattr(log, "warning", lambda *a: None)
    monkeypatch.setattr(log, "error", lambda *a: None)
    w = FakeWindow()

    def boom():
        raise RuntimeError("no window")

    mode = CalendarMode(w, cal_cfg(), alarms=[monday_alarm()], names=formats.ENGLISH, addon_dir="/a",
                        read_snooze=boom)
    mode.apply(cal_cfg(), [monday_alarm()])
    mode.tick(NOW)
    assert w.getControl(M.ID_NEXT).last("setLabel") == ("Alarm Mon 06:30",)


def test_one_failing_control_does_not_stop_the_others(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    monkeypatch.setattr(log, "warning", lambda *a: errors.append(a))
    w = FakeWindow({M.ID_DAY_FIRST + 10: ("setLabel",), M.ID_TIME: ("setLabel",), M.ID_TODAY: ("setPosition",)})
    mode, _ = make(window=w)
    mode.tick(NOW)
    assert errors
    assert w.getControl(M.ID_DAY_FIRST + 11).named("setLabel")           # the next cell was drawn
    assert w.getControl(M.ID_MONTH).named("setLabel")
    assert w.getControl(M.ID_DATE).named("setLabel") and w.getControl(M.ID_NEXT).named("setLabel")
    assert w.getControl(M.ID_TODAY).named("setVisible")                  # later steps for the same control ran
    assert any(w.getControl(c).named("setVisible") for c in MARKER_IDS[1:])


def test_repeated_failures_of_one_control_log_once_until_it_recovers(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    monkeypatch.setattr(log, "warning", lambda *a: errors.append(a))
    w = FakeWindow({M.ID_TIME: ("setLabel",)})
    mode, _ = make(window=w)
    for minute in range(5):
        mode.tick(T(2026, 11, 14, 18, minute))
    assert len(errors) == 1
    assert any("Traceback" in str(part) for part in errors[0])
    w.getControl(M.ID_TIME).fail.clear()                                 # recovers ...
    mode.tick(T(2026, 11, 14, 18, 10))
    w.getControl(M.ID_TIME).fail.add("setLabel")                         # ... and fails again
    mode.tick(T(2026, 11, 14, 18, 11))
    assert len(errors) == 2


def test_a_failed_grid_rebuild_is_retried_on_the_next_tick(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    monkeypatch.setattr(log, "warning", lambda *a: None)
    w = FakeWindow({M.ID_DAY_FIRST + 3: ("setLabel",)})
    mode, _ = make(window=w)
    mode.tick(NOW)
    w.getControl(M.ID_DAY_FIRST + 3).fail.clear()
    mode.tick(NOW)
    assert w.getControl(M.ID_DAY_FIRST + 3).named("setLabel") == [("",)]


def test_a_bad_time_format_does_not_raise(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    monkeypatch.setattr(log, "warning", lambda *a: None)
    mode, w = make(cal_cfg(time_format="bogus"))
    mode.tick(NOW)
    assert w.getControl(M.ID_DATE).named("setLabel")


def week_state(w):
    return [(w.getControl(c).last("setLabel")[0], w.getControl(c).last("setVisible")[0]) for c in WEEK_IDS]


def test_week_numbers_of_unused_rows_are_blank_and_hidden_five_row_month():
    mode, w = make(cal_cfg(week_numbers=True))
    mode.tick(T(2026, 2, 10, 8, 0))                                     # Feb 2026 Mon-first: rows 0-4
    state = week_state(w)
    assert state[:5] == [("5", True), ("6", True), ("7", True), ("8", True), ("9", True)]
    assert state[5] == ("", False)


def test_week_numbers_of_unused_rows_are_blank_and_hidden_four_row_month():
    mode, w = make(cal_cfg(week_numbers=True))
    mode.tick(T(2027, 2, 10, 8, 0))                                     # Feb 2027 Mon-first: rows 0-3
    state = week_state(w)
    assert state[:4] == [("5", True), ("6", True), ("7", True), ("8", True)]
    assert state[4:] == [("", False), ("", False)]


def test_week_numbers_come_back_after_a_short_month():
    mode, w = make(cal_cfg(week_numbers=True))
    mode.tick(T(2027, 2, 28, 23, 59))
    mode.tick(T(2027, 3, 1, 0, 0))                                      # Mar 2027 Mon-first: 5 rows
    assert week_state(w)[4] == ("13", True) and week_state(w)[5] == ("", False)
    mode.tick(T(2026, 11, 14, 8, 0))                                    # Nov 2026: six rows again
    assert week_state(w) == [(str(n), True) for n in (44, 45, 46, 47, 48, 49)]


def test_a_failing_grid_key_does_not_skip_the_right_pane(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    mode, w = make()

    def boom(now):
        raise RuntimeError("key broke")

    mode._grid_key = boom
    mode.tick(NOW)
    mode.tick(NOW)
    assert w.getControl(M.ID_TIME).last("setLabel") == ("18:30",)
    assert len(errors) == 1                                             # logged once, then rate-limited


def test_each_weekday_header_has_its_own_failure_key(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))

    class Names:
        def weekday_short(self, i):
            if i == 0:
                raise RuntimeError("no name")
            return "d%d" % i

    w = FakeWindow()
    mode = CalendarMode(w, cal_cfg(), alarms=[], names=Names(), addon_dir="/a")
    mode.apply(cal_cfg(), [])
    mode.apply(cal_cfg(), [])
    assert len(errors) == 1                                             # column 1's success does not reset column 0
