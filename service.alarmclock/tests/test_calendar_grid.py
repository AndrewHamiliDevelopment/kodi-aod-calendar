"""Calendar month view: the pure grid / week / alarm-day maths (calendar_grid, also importable from modes_calendar)."""
from __future__ import annotations

import calendar
import json
from datetime import date
from pathlib import Path

import pytest

from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_grid, modes_calendar
from resources.lib.aod.calendar_grid import (alarm_days, cell_rect, grid_cell, month_grid, today_index, week_numbers,
                                             weekday_order)
from tests.helpers import make_alarm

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


# --- geometry -------------------------------------------------------------------------------

def test_the_pure_grid_functions_are_also_reachable_from_modes_calendar():
    for name in ("month_grid", "week_numbers", "alarm_days", "weekday_order", "grid_cell", "today_index",
                 "today_position", "cell_left", "cell_top"):
        assert getattr(modes_calendar, name) is getattr(calendar_grid, name)


def test_cell_geometry_is_full_width_and_seven_columns():
    assert (g.GRID_LEFT, g.CELL_WIDTH) == (144, 240)
    assert calendar_grid.cell_left(0) == 144 and calendar_grid.cell_left(6) == 144 + 6 * 240
    assert calendar_grid.cell_left(6) + g.CELL_WIDTH == g.SAFE_RIGHT                       # up to the safe area's edge


def test_the_grid_stays_above_the_music_band_and_the_color_key_sits_between():
    bottom = calendar_grid.cell_top(5) + g.CELL_HEIGHT
    assert bottom < g.KEY_TOP and g.KEY_TOP + g.KEY_HEIGHT < 930                           # the band group 9400 starts at 930


def test_cell_rects_are_inset_and_never_touch():
    boxes = [cell_rect(i) for i in range(42)]
    for a in boxes:
        assert a.left >= g.SAFE_LEFT and a.left + a.width <= g.SAFE_RIGHT
    assert cell_rect(1).left - (cell_rect(0).left + cell_rect(0).width) == 2 * g.BOX_INSET
    assert cell_rect(7).top - (cell_rect(0).top + cell_rect(0).height) == g.ROW_PITCH - g.CELL_HEIGHT > 0


def test_today_position_is_the_boxes_top_left():
    assert modes_calendar.today_position(0) == (146, g.GRID_TOP)
    assert modes_calendar.today_position(19) == (144 + 5 * 240 + 2, g.GRID_TOP + 2 * g.ROW_PITCH)


def test_week_number_gutter_is_left_of_the_grid():
    assert g.WEEK_LEFT >= g.SAFE_LEFT and g.WEEK_LEFT + g.WEEK_WIDTH <= g.GRID_LEFT


# --- the week view's days --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("today,first,start", [
    (date(2026, 11, 26), "mon", date(2026, 11, 23)),             # a Thursday
    (date(2026, 11, 26), "sun", date(2026, 11, 22)),
    (date(2026, 11, 26), "sat", date(2026, 11, 21)),
    (date(2026, 11, 23), "mon", date(2026, 11, 23)),             # the first day itself
    (date(2026, 11, 29), "mon", date(2026, 11, 23)),             # the last day of a Monday-first week
    (date(2026, 11, 29), "sun", date(2026, 11, 29)),             # a Sunday starts a Sunday-first week
    (date(2026, 11, 28), "sat", date(2026, 11, 28)),
    (date(2026, 11, 27), "sat", date(2026, 11, 21)),
    (date(2026, 12, 31), "mon", date(2026, 12, 28)),             # across the year
    (date(2028, 3, 1), "mon", date(2028, 2, 28)),                # across a leap day
])
def test_week_dates_start_on_the_first_day_and_contain_today(today, first, start):
    days = calendar_grid.week_dates(today, first)
    assert days[0] == start and len(days) == 7
    assert today in days
    assert [d.toordinal() for d in days] == list(range(start.toordinal(), start.toordinal() + 7))


def test_the_week_rolls_over_when_it_ends():
    assert calendar_grid.week_dates(date(2026, 11, 29), "mon")[0] == date(2026, 11, 23)
    assert calendar_grid.week_dates(date(2026, 11, 30), "mon")[0] == date(2026, 11, 30)
    assert calendar_grid.week_dates(date(2026, 11, 30), "mon")[-1] == date(2026, 12, 6)


@pytest.mark.parametrize("first", ["mon", "sun", "sat"])
def test_week_dates_weekday_order_follows_the_month_headers(first):
    days = calendar_grid.week_dates(date(2026, 11, 26), first)
    assert [d.weekday() for d in days] == weekday_order(first)


def test_week_dates_rejects_an_unknown_first_day():
    with pytest.raises(ValueError):
        calendar_grid.week_dates(date(2026, 11, 26), "tue")


def test_the_iso_week_number_of_a_monday_first_week():
    assert calendar_grid.week_number(calendar_grid.week_dates(date(2026, 11, 26), "mon")) == 48
    assert calendar_grid.week_number(calendar_grid.week_dates(date(2026, 12, 31), "mon")) == 53     # 2026 has 53 weeks
    assert calendar_grid.week_number(calendar_grid.week_dates(date(2027, 1, 4), "mon")) == 1


def test_alarm_dates_are_the_days_an_enabled_alarm_fires():
    week = calendar_grid.week_dates(date(2026, 11, 26), "mon")
    assert calendar_grid.alarm_dates([make_alarm(days=[1, 5])], week) == {date(2026, 11, 23), date(2026, 11, 27)}
    assert calendar_grid.alarm_dates([make_alarm(days=[1], enabled=False)], week) == set()
    assert calendar_grid.alarm_dates([], week) == set() and calendar_grid.alarm_dates(None, week) == set()


def test_alarm_dates_cover_a_week_that_spans_two_months():
    week = calendar_grid.week_dates(date(2026, 11, 30), "mon")                    # Nov 30 .. Dec 6
    assert calendar_grid.alarm_dates([make_alarm(days=[1, 2])], week) == {date(2026, 11, 30), date(2026, 12, 1)}


def test_alarm_dates_skip_malformed_alarms_and_keep_the_good_ones():
    week = calendar_grid.week_dates(date(2026, 11, 26), "mon")
    got = calendar_grid.alarm_dates([None, 5, {"enabled": True}, make_alarm(days=[3])], week)
    assert got == {date(2026, 11, 25)}


def test_alarm_days_of_a_month_agree_with_alarm_dates():
    assert alarm_days([make_alarm(days=[1])], 2026, 11) == {2, 9, 16, 23, 30}
