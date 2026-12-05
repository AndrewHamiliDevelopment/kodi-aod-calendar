"""Pure layout maths of the calendar views: pill colors, text, month cells, rows, and the day view's sliding window."""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta

import pytest

from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_layout as lay
from resources.lib.aod import formats
from resources.lib.aod.calendar_geometry import Rect
from tests.calendar_fakes import all_day_event, cache_of, event
from tests.helpers import T

PALETTE = ("#4FC3F7", "#81C784", "#F06292", "#BA68C8", "#FF8A65", "#DCE775", "#4DB6AC", "#9FA8DA")


# --- colors --------------------------------------------------------------------------------------------------

def test_parse_color():
    assert lay.parse_color("#4FC3F7") == (0x4F, 0xC3, 0xF7)
    assert lay.parse_color("4fc3f7") == (0x4F, 0xC3, 0xF7)
    assert lay.parse_color(" #000000 ") == (0, 0, 0)


@pytest.mark.parametrize("bad", [None, "", "#FFF", "#GGGGGG", "red", 12, "#1234567", ["#000000"]])
def test_parse_color_falls_back_to_white(bad):
    assert lay.parse_color(bad) == (255, 255, 255)


def test_luminance_and_contrast_extremes():
    assert lay.luminance((0, 0, 0)) == 0.0
    assert lay.luminance((255, 255, 255)) == pytest.approx(1.0)
    assert lay.contrast_ratio(1.0, 0.0) == pytest.approx(21.0)
    assert lay.contrast_ratio(0.0, 1.0) == pytest.approx(21.0)
    assert lay.contrast_ratio(0.5, 0.5) == pytest.approx(1.0)


@pytest.mark.parametrize("color", PALETTE)
def test_every_palette_color_gets_black_text_with_at_least_4_5_contrast(color):
    assert lay.text_color_for(color) == lay.BLACK_TEXT
    assert lay.contrast_ratio(lay.luminance(lay.parse_color(color)), 0.0) >= 4.5


@pytest.mark.parametrize("color", ["#000000", "#1565C0", "#B71C1C", "#311B92", "#2E7D32", "#212121"])
def test_dark_colors_get_white_text(color):
    assert lay.text_color_for(color) == lay.WHITE_TEXT


@pytest.mark.parametrize("color", ["#FFFFFF", "#FFEB3B", "#CCCCCC", "#FFB000"])
def test_light_colors_get_black_text(color):
    assert lay.text_color_for(color) == lay.BLACK_TEXT


def test_the_text_color_is_always_the_better_contrast_over_a_grid_of_colors():
    steps = (0, 51, 102, 153, 204, 255)
    for r in steps:
        for gr in steps:
            for b in steps:
                color = "#%02X%02X%02X" % (r, gr, b)
                lum = lay.luminance((r, gr, b))
                chosen = 0.0 if lay.text_color_for(color) == lay.BLACK_TEXT else 1.0
                other = 1.0 - chosen
                assert lay.contrast_ratio(lum, chosen) >= lay.contrast_ratio(lum, other), color


def test_the_text_color_for_garbage_is_for_a_white_fill():
    assert lay.text_color_for("nonsense") == lay.BLACK_TEXT and lay.text_color_for(None) == lay.BLACK_TEXT


def test_fill_color_is_opaque_argb():
    assert lay.fill_color("#4fc3f7") == "FF4FC3F7"
    assert lay.fill_color("bad") == "FFFFFFFF"


# --- text ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,clean", [("  a  b ", "a b"), ("a\nb\tc", "a b c"), ("x\x00y", "x y"), ("", ""),
                                       (None, ""), (5, ""), ("a b", "a b"), ("\r\n", "")])
def test_clean_text(raw, clean):
    assert lay.clean_text(raw) == clean


def test_truncate_keeps_short_text_and_cuts_with_an_ellipsis():
    assert lay.truncate("Standup", 10) == "Standup"
    assert lay.truncate("Standup", 7) == "Standup"
    assert lay.truncate("Standup daily", 8) == "Standup" + lay.ELLIPSIS
    assert len(lay.truncate("x" * 100, 12)) == 12


def test_truncate_edge_sizes():
    assert lay.truncate("abc", 0) == "" and lay.truncate("abc", -3) == ""
    assert lay.truncate("abc", 1) == lay.ELLIPSIS
    assert lay.truncate("", 5) == "" and lay.truncate(None, 5) == ""


def test_truncate_never_leaves_a_space_before_the_ellipsis():
    assert lay.truncate("Weekly planning meeting", 8) == "Weekly" + lay.ELLIPSIS


def test_truncate_counts_after_cleaning():
    assert lay.truncate("a\n\n\nb", 3) == "a b"


def test_chars_for_width_is_conservative_and_never_negative():
    assert lay.chars_for_width(220) == 220 // g.CHAR_PX
    assert lay.chars_for_width(5) == 0 and lay.chars_for_width(-40) == 0


def test_clock_text():
    assert lay.clock_text(T(2026, 11, 26, 9, 30), "24h") == "09:30"
    assert lay.clock_text(T(2026, 11, 26, 21, 5), "12h") == "9:05pm"
    assert lay.clock_text(T(2026, 11, 26, 0, 15), "12h") == "12:15am"
    assert lay.clock_text(T(2026, 11, 26, 12, 0), "12h") == "12:00pm"
    with pytest.raises(ValueError):
        lay.clock_text(T(2026, 11, 26, 9, 30), "bogus")


def test_hour_label():
    assert lay.hour_label(T(2026, 11, 26, 9), "24h") == "09:00"
    assert lay.hour_label(T(2026, 11, 26, 0), "12h") == "12am"
    assert lay.hour_label(T(2026, 11, 26, 13), "12h") == "1pm"
    with pytest.raises(ValueError):
        lay.hour_label(T(2026, 11, 26, 13), "x")


def test_parse_local():
    assert lay.parse_local("2026-11-26T10:00:00") == T(2026, 11, 26, 10)
    assert lay.parse_local("2026-11-26T10:00:00+02:00") == T(2026, 11, 26, 10)
    for bad in (None, "", "nope", 5):
        assert lay.parse_local(bad) is None


def test_timed_pill_text_has_the_start_time_then_the_title():
    ev = event("Standup", "2026-11-26T09:30:00", "2026-11-26T09:45:00")
    assert lay.pill_label(ev, "24h", 40) == "09:30 Standup"
    assert lay.pill_label(ev, "12h", 40) == "9:30am Standup"


def test_an_all_day_pill_is_just_the_title():
    assert lay.pill_label(all_day_event("Holiday", "2026-11-26"), "24h", 40) == "Holiday"


def test_a_long_title_is_cut_but_the_time_is_not():
    ev = event("A very long meeting title indeed", "2026-11-26T09:30:00", "2026-11-26T10:00:00")
    text = lay.pill_label(ev, "24h", 19)
    assert text == "09:30 A very long" + lay.ELLIPSIS and len(text) <= 19


def test_a_tiny_budget_keeps_what_fits_of_the_time():
    ev = event("Title", "2026-11-26T09:30:00", "2026-11-26T10:00:00")
    assert lay.pill_label(ev, "24h", 5) == "09:30"
    assert lay.pill_label(ev, "24h", 3) == "09" + lay.ELLIPSIS
    assert lay.pill_label(ev, "24h", 0) == ""


def test_an_untitled_event_gets_a_placeholder():
    assert lay.pill_label(event("", "2026-11-26T09:30:00", "2026-11-26T10:00:00"), "24h", 40) == "09:30 (no title)"
    assert lay.pill_label(all_day_event("  ", "2026-11-26"), "24h", 40) == "(no title)"
    assert lay.pill_label({"title": None, "all_day": True}, "24h", 40) == "(no title)"


def test_a_timed_event_with_a_bad_start_shows_only_the_title():
    assert lay.pill_label({"title": "Odd", "start": "garbage", "all_day": False}, "24h", 40) == "Odd"


def test_markup_in_a_title_is_left_for_the_driver_to_neutralise():
    ev = event("[B]x[/B]", "2026-11-26T09:30:00", "2026-11-26T10:00:00")
    assert lay.pill_label(ev, "24h", 40) == "09:30 [B]x[/B]"                   # formats.neutralise_label runs in the driver


# --- month cells ---------------------------------------------------------------------------------------------

def test_cap_events():
    assert lay.cap_events([1, 2], 3) == ([1, 2], 0)
    assert lay.cap_events([1, 2, 3], 3) == ([1, 2, 3], 0)
    assert lay.cap_events([1, 2, 3, 4, 5], 3) == ([1, 2, 3], 2)
    assert lay.cap_events([], 3) == ([], 0)
    assert lay.cap_events([1, 2], 0) == ([], 2)


def test_the_month_cap_is_three_and_the_pill_height_fits_one_line():
    assert g.MONTH_CAP == 3
    assert g.MONTH_PILL_H >= 30 and g.MONTH_PILL_H >= g.LINE_H + 6             # one line of the small font + descenders
    assert lay.text_rect(lay.month_pill_rect(0, 0)).height == g.MONTH_PILL_H   # the label is as tall as the pill (aligny center)


def test_month_days_orders_all_day_first_and_caps_with_a_count():
    cache = cache_of(
        event("Late", "2026-11-26T18:00:00", "2026-11-26T19:00:00"),
        event("Early", "2026-11-26T08:00:00", "2026-11-26T09:00:00"),
        all_day_event("Holiday", "2026-11-26"),
        event("Noon", "2026-11-26T12:00:00", "2026-11-26T13:00:00"),
        event("Other day", "2026-11-27T12:00:00", "2026-11-27T13:00:00"),
    )
    days = lay.month_days(cache, 2026, 11)
    shown, extra = days[26]
    assert [e["title"] for e in shown] == ["Holiday", "Early", "Noon"] and extra == 1
    assert [e["title"] for e in days[27][0]] == ["Other day"] and days[27][1] == 0
    assert set(days) == {26, 27}


def test_month_days_exactly_at_the_cap_has_no_plus():
    cache = cache_of(*[event("E%d" % i, "2026-11-05T%02d:00:00" % (8 + i), "2026-11-05T%02d:30:00" % (8 + i))
                       for i in range(3)])
    assert lay.month_days(cache, 2026, 11)[5][1] == 0


def test_month_days_a_multi_day_event_is_on_every_day_it_covers():
    cache = cache_of(all_day_event("Trip", "2026-11-10", days=3), event("Conf", "2026-11-12T22:00:00", "2026-11-13T02:00:00"))
    days = lay.month_days(cache, 2026, 11)
    assert sorted(days) == [10, 11, 12, 13]
    assert [e["title"] for e in days[12][0]] == ["Trip", "Conf"] and [e["title"] for e in days[13][0]] == ["Conf"]


def test_month_days_ignores_other_months_and_a_trip_that_ends_at_the_month_start():
    cache = cache_of(event("Oct", "2026-10-31T10:00:00", "2026-10-31T11:00:00"),
                     all_day_event("Ends at midnight", "2026-10-30", days=2),            # exclusive end: Nov 1 is not covered
                     event("Dec", "2026-12-01T00:00:00", "2026-12-01T01:00:00"))
    assert lay.month_days(cache, 2026, 11) == {}


def test_month_days_a_trip_that_spans_the_month_boundary():
    days = lay.month_days(cache_of(all_day_event("Long", "2026-10-30", days=4)), 2026, 11)
    assert sorted(days) == [1, 2]


def test_month_days_cap_is_a_parameter():
    cache = cache_of(*[event("E%d" % i, "2026-11-05T%02d:00:00" % (8 + i), "2026-11-05T%02d:30:00" % (8 + i))
                       for i in range(5)])
    assert len(lay.month_days(cache, 2026, 11, cap=2)[5][0]) == 2 and lay.month_days(cache, 2026, 11, cap=2)[5][1] == 3


@pytest.mark.parametrize("cache", [{}, {"events": None}, {"events": "x"}, None, [], cache_of()])
def test_month_days_of_an_empty_or_broken_cache(cache):
    assert lay.month_days(cache, 2026, 11) == {}


def test_month_days_skips_malformed_events_and_keeps_the_rest():
    cache = cache_of(None, 5, {"title": "no times"}, {"start": "x", "end": "y"},
                     event("Fine", "2026-11-05T09:00:00", "2026-11-05T10:00:00"))
    assert [e["title"] for e in lay.month_days(cache, 2026, 11)[5][0]] == ["Fine"]


def test_month_days_does_not_change_the_events():
    ev = event("A", "2026-11-05T09:00:00", "2026-11-05T10:00:00")
    snapshot = dict(ev)
    lay.month_days(cache_of(ev), 2026, 11)
    assert ev == snapshot


def test_month_days_in_december_and_february():
    assert sorted(lay.month_days(cache_of(event("NY", "2026-12-31T23:00:00", "2027-01-01T01:00:00")), 2026, 12)) == [31]
    assert sorted(lay.month_days(cache_of(event("Leap", "2028-02-29T09:00:00", "2028-02-29T10:00:00")), 2028, 2)) == [29]


def test_month_pill_rects_stay_inside_their_cell_and_stack_without_touching():
    from resources.lib.aod.calendar_grid import cell_rect
    for index in range(g.CELLS):
        box = cell_rect(index)
        previous = None
        for slot in range(g.MONTH_CAP):
            pill = lay.month_pill_rect(index, slot)
            assert pill.left >= box.left and pill.left + pill.width <= box.left + box.width
            assert pill.top >= box.top + g.NUM_HEIGHT and pill.top + pill.height <= box.top + box.height
            assert pill.height == g.MONTH_PILL_H
            if previous is not None:
                assert pill.top - (previous.top + previous.height) == g.PILL_GAP
            previous = pill


def test_month_pill_text_rect_is_inset_and_inside_the_pill():
    pill = lay.month_pill_rect(8, 1)
    text = lay.text_rect(pill)
    assert text.left == pill.left + g.PAD_X and text.width == pill.width - 2 * g.PAD_X
    assert (text.top, text.height) == (pill.top - g.TEXT_NUDGE_Y, pill.height)        # nudged up: room under descenders
    assert lay.text_rect(Rect(0, 0, 10, 20)).width == 0


# --- rows of pills ---------------------------------------------------------------------------------------------

def row(labels, width=600, limit=8, more=70, max_chars=28):
    return lay.plan_row(labels, 96, 116, 26, width, max_chars=max_chars, limit=limit, more_width=more)


def test_a_row_places_pills_left_to_right_by_text_width_with_a_gap():
    plan = row(["Holiday", "Birthday party"])
    first, second = plan.items
    assert first.pill == Rect(96, 116, 7 * g.CHAR_PX + 2 * g.PAD_X, 26)
    assert second.pill.left == first.pill.left + first.pill.width + g.ROW_GAP
    assert second.pill.width == 14 * g.CHAR_PX + 2 * g.PAD_X
    assert plan.hidden == 0 and plan.more_left == second.pill.left + second.pill.width + g.ROW_GAP


def test_an_empty_row():
    plan = row([])
    assert plan.items == [] and plan.hidden == 0 and plan.more_left == 96


def test_a_row_that_overflows_drops_the_last_pills_and_counts_them():
    plan = row(["abcdefghij"] * 8, width=500)
    assert 0 < len(plan.items) < 8 and plan.hidden == 8 - len(plan.items)
    last = plan.items[-1].pill
    assert last.left + last.width + g.ROW_GAP + 70 <= 96 + 500                         # the +N label fits after the last pill
    assert plan.more_left == last.left + last.width + g.ROW_GAP


def test_a_row_over_the_limit_counts_the_rest():
    plan = row(["a"] * 11, width=1728, limit=8)
    assert len(plan.items) == 8 and plan.hidden == 3


def test_the_pills_of_a_row_never_leave_the_row():
    for count in range(0, 12):
        plan = row(["Some title %d" % i for i in range(count)], width=700)
        for item in plan.items:
            assert item.pill.left >= 96 and item.pill.left + item.pill.width <= 96 + 700
        assert len(plan.items) + plan.hidden == count


def test_a_single_very_long_text_is_truncated_and_capped_in_width():
    plan = row(["x" * 200], width=300, max_chars=40)
    (item,) = plan.items
    assert len(item.text) == 40 and item.pill.width <= 300 - 70 - g.ROW_GAP


def test_row_text_is_truncated_to_max_chars():
    (item,) = row(["x" * 50], max_chars=10).items
    assert item.text == "x" * 9 + lay.ELLIPSIS


def test_a_row_with_a_zero_limit_shows_nothing_and_counts_everything():
    plan = row(["a", "b"], limit=0)
    assert plan.items == [] and plan.hidden == 2


def test_key_entries_need_at_least_two_enabled_calendars():
    one = [{"id": "a", "name": "Work", "color": "#4FC3F7", "enabled": True}]
    two = one + [{"id": "b", "name": "Home", "color": "#81C784"}]                  # `enabled` missing counts as enabled
    assert lay.key_entries(one) == [] and lay.key_entries([]) == []
    assert lay.key_entries(two) == [("Work", "#4FC3F7"), ("Home", "#81C784")]


def test_key_entries_skip_disabled_feeds_before_counting():
    feeds = [{"name": "A", "color": "#4FC3F7", "enabled": True}, {"name": "B", "color": "#81C784", "enabled": False}]
    assert lay.key_entries(feeds) == []
    assert lay.key_entries(feeds + [{"name": "C", "color": "#F06292"}]) == [("A", "#4FC3F7"), ("C", "#F06292")]


def test_key_entries_never_expose_the_url():
    feeds = [{"name": "A", "color": "#4FC3F7", "url": "https://example.com/secret-token/basic.ics"},
             {"name": "B", "color": "#81C784", "url": "https://example.org/other-secret.ics"}]
    assert "secret" not in repr(lay.key_entries(feeds))


def test_key_entries_tolerate_bad_data():
    assert lay.key_entries(None) == [] and lay.key_entries("x") == []
    got = lay.key_entries([None, 5, {"name": "", "color": 7}, {"name": "B\n[x]", "color": "#81C784"}])
    assert got == [("Calendar 3", "#FFFFFF"), ("B [x]", "#81C784")]


def test_key_entries_are_capped_at_eight():
    feeds = [{"name": "N%d" % i, "color": "#4FC3F7"} for i in range(12)]
    assert len(lay.key_entries(feeds)) == 8


def test_plan_key_shortens_names_until_all_fit():
    entries = [("A long calendar name %d" % i, "#4FC3F7") for i in range(8)]
    plan = lay.plan_key(entries)
    assert plan.hidden == 0 and len(plan.items) == 8
    assert all(item.pill.left + item.pill.width <= g.KEY_LEFT + g.KEY_WIDTH for item in plan.items)
    assert all(item.pill.top == g.KEY_TOP and item.pill.height == g.KEY_HEIGHT for item in plan.items)


def test_plan_key_keeps_short_names_whole():
    plan = lay.plan_key([("Work", "#4FC3F7"), ("Home", "#81C784")])
    assert [i.text for i in plan.items] == ["Work", "Home"]


def test_plan_key_of_nothing():
    assert lay.plan_key([]).items == []


# --- the sliding window --------------------------------------------------------------------------------------------

def test_the_window_starts_one_hour_before_the_current_minute():
    assert lay.window_start(T(2026, 11, 26, 10, 5, 33)) == T(2026, 11, 26, 9, 5)
    assert lay.window_start(T(2026, 11, 26, 10, 5, 0)) == T(2026, 11, 26, 9, 5)
    assert lay.window_start(T(2026, 11, 26, 0, 30, 59)) == T(2026, 11, 25, 23, 30)


def test_the_window_slides_once_a_minute_not_every_second():
    assert lay.window_start(T(2026, 11, 26, 10, 5, 1)) == lay.window_start(T(2026, 11, 26, 10, 5, 59))
    assert lay.window_start(T(2026, 11, 26, 10, 5, 59)) != lay.window_start(T(2026, 11, 26, 10, 6, 0))


def test_window_constants():
    assert g.WINDOW_MINUTES == 12 * 60 and g.WINDOW_BEFORE == 60
    assert g.TL_BOTTOM - g.TL_TOP == g.WINDOW_MINUTES * g.PX_PER_MINUTE


def test_window_days_one_or_two_dates():
    assert lay.window_days(T(2026, 11, 26, 6, 0)) == [date(2026, 11, 26)]
    assert lay.window_days(T(2026, 11, 26, 12, 0)) == [date(2026, 11, 26)]                 # ends at midnight, exclusive
    assert lay.window_days(T(2026, 11, 26, 12, 1)) == [date(2026, 11, 26), date(2026, 11, 27)]
    assert lay.window_days(T(2026, 11, 26, 23, 0)) == [date(2026, 11, 26), date(2026, 11, 27)]


def test_hour_marks_for_a_window_that_starts_on_the_hour():
    marks = lay.hour_marks(T(2026, 11, 26, 9, 0))
    assert len(marks) == 12 and marks[0] == (T(2026, 11, 26, 9), 0) and marks[-1] == (T(2026, 11, 26, 20), 660)


def test_hour_marks_for_a_window_between_hours():
    marks = lay.hour_marks(T(2026, 11, 26, 9, 5))
    assert marks[0] == (T(2026, 11, 26, 10), 55) and marks[-1] == (T(2026, 11, 26, 21), 715)
    assert len(marks) == 12 and [m for _, m in marks] == [55 + 60 * i for i in range(12)]


def test_hour_marks_cross_midnight_and_stay_inside_the_window():
    marks = lay.hour_marks(T(2026, 11, 26, 20, 30))
    assert [when.hour for when, _ in marks] == [21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7, 8]
    assert all(0 <= minutes < g.WINDOW_MINUTES for _, minutes in marks)


def test_hour_marks_never_exceed_the_label_pool():
    for minute in range(0, 120):
        assert len(lay.hour_marks(T(2026, 11, 26, 3, 0) + timedelta(minutes=minute))) <= g.HOUR_LABELS


def test_the_now_line_is_always_one_hour_into_the_timeline():
    assert lay.line_y(g.WINDOW_BEFORE) == g.TL_TOP + 60


def test_all_day_events_of_a_date():
    cache = cache_of(all_day_event("Holiday", "2026-11-26"), all_day_event("Trip", "2026-11-25", days=3),
                     all_day_event("Tomorrow", "2026-11-27"), event("Timed", "2026-11-26T09:00:00", "2026-11-26T10:00:00"))
    assert [e["title"] for e in lay.all_day_events(cache, date(2026, 11, 26))] == ["Trip", "Holiday"]    # by start
    assert sorted(e["title"] for e in lay.all_day_events(cache, date(2026, 11, 27))) == ["Tomorrow", "Trip"]
    assert lay.all_day_events(cache, date(2026, 11, 29)) == []


def test_window_events_are_the_timed_ones_of_both_dates_without_duplicates():
    over = event("Over midnight", "2026-11-26T23:00:00", "2026-11-27T01:00:00")
    cache = cache_of(over, event("Evening", "2026-11-26T20:00:00", "2026-11-26T21:00:00"),
                     event("Next morning", "2026-11-27T07:00:00", "2026-11-27T08:00:00"),
                     event("Two days later", "2026-11-29T07:00:00", "2026-11-29T08:00:00"),
                     all_day_event("Holiday", "2026-11-26"))
    got = lay.window_events(cache, T(2026, 11, 26, 19, 0))
    assert sorted(e["title"] for e in got) == ["Evening", "Next morning", "Over midnight"]
    assert sum(1 for e in got if e is over) == 1


# --- timed events: placement -------------------------------------------------------------------------------------

WS = T(2026, 11, 26, 9, 0)               # a window 09:00 .. 21:00 (the "now" line is at 10:00)


def ev_at(title, start_h, start_m, dur_min, day=26):
    start = T(2026, 11, day, start_h, start_m)
    end = start + timedelta(minutes=dur_min)
    return event(title, start.isoformat(), end.isoformat())


def plan_of(*events, **kw):
    return lay.plan_timed(list(events), WS, **kw)


def spans(plan):
    return {p.event["title"]: (p.column, p.columns, p.start, p.end) for p in plan.pills}


def test_a_lone_event_is_placed_by_start_and_duration_full_width():
    plan = plan_of(ev_at("Meeting", 10, 0, 90))
    assert spans(plan) == {"Meeting": (0, 1, 60.0, 150.0)}
    rect = lay.timed_pill_rect(plan.pills[0])
    assert rect == Rect(g.PILLS_LEFT, g.TL_TOP + 60 + 1, g.PILLS_WIDTH, 90 - 2)
    assert plan.more == []


def test_height_is_proportional_to_the_duration():
    short = lay.timed_pill_rect(plan_of(ev_at("A", 10, 0, 60)).pills[0])
    long = lay.timed_pill_rect(plan_of(ev_at("B", 10, 0, 120)).pills[0])
    assert long.height - short.height == 60 * g.PX_PER_MINUTE


def test_a_short_event_gets_the_minimum_height_that_fits_a_line():
    (pill,) = plan_of(ev_at("Quick", 10, 0, 5)).pills
    assert pill.end - pill.start == g.MIN_PILL_MINUTES
    assert lay.timed_pill_rect(pill).height >= g.MONTH_PILL_H


def test_a_zero_length_event_is_a_minimum_pill():
    (pill,) = plan_of(event("Instant", "2026-11-26T10:00:00", "2026-11-26T10:00:00")).pills
    assert (pill.start, pill.end) == (60.0, 60.0 + g.MIN_PILL_MINUTES)


def test_an_event_that_ends_before_it_starts_is_a_minimum_pill():
    (pill,) = plan_of(event("Odd", "2026-11-26T10:00:00", "2026-11-26T09:00:00")).pills
    assert pill.end - pill.start == g.MIN_PILL_MINUTES


def test_an_event_that_began_before_the_window_is_clipped_at_the_top():
    (pill,) = plan_of(ev_at("Early", 8, 0, 120)).pills                       # 08:00-10:00, window starts at 09:00
    assert (pill.start, pill.end) == (0.0, 60.0)


def test_an_event_that_ends_just_after_the_window_start_keeps_the_minimum_height():
    (pill,) = plan_of(ev_at("Edge", 8, 0, 70)).pills                         # ends 09:10
    assert (pill.start, pill.end) == (0.0, float(g.MIN_PILL_MINUTES))


def test_an_event_running_past_the_window_end_is_clipped_at_the_bottom():
    (pill,) = plan_of(ev_at("Late", 20, 0, 180)).pills                       # 20:00-23:00, window ends 21:00
    assert (pill.start, pill.end) == (660.0, 720.0)


def test_an_event_starting_at_the_very_bottom_is_moved_up_to_keep_its_height():
    (pill,) = plan_of(ev_at("Last minute", 20, 55, 30)).pills
    assert pill.end == 720.0 and pill.end - pill.start == g.MIN_PILL_MINUTES


@pytest.mark.parametrize("title,h,m,dur", [("over before", 7, 0, 60), ("ends exactly at start", 8, 0, 60),
                                           ("starts exactly at end", 21, 0, 30), ("after", 22, 0, 30),
                                           ("yesterday", 1, 0, 30)])
def test_events_outside_the_window_are_not_drawn_or_counted(title, h, m, dur):
    plan = plan_of(ev_at(title, h, m, dur))
    assert plan.pills == [] and plan.more == []


def test_an_event_starting_exactly_at_the_window_start_is_drawn():
    assert len(plan_of(ev_at("At start", 9, 0, 30)).pills) == 1


def test_a_zero_length_event_before_the_window_is_not_drawn():
    assert plan_of(event("Past", "2026-11-26T08:30:00", "2026-11-26T08:30:00")).pills == []


def test_all_day_and_malformed_events_are_ignored():
    plan = plan_of(all_day_event("Holiday", "2026-11-26"), None, 5, {"title": "x"},
                   {"start": "garbage", "end": "garbage", "title": "y", "all_day": False},
                   ev_at("Real", 10, 0, 30))
    assert [p.event["title"] for p in plan.pills] == ["Real"]


def test_two_overlapping_events_sit_side_by_side_sharing_the_width():
    plan = plan_of(ev_at("A", 10, 0, 60), ev_at("B", 10, 30, 60))
    assert spans(plan) == {"A": (0, 2, 60.0, 120.0), "B": (1, 2, 90.0, 150.0)}
    a, b = (lay.timed_pill_rect(p) for p in plan.pills)
    assert a.width == b.width == (g.PILLS_WIDTH - g.COLUMN_GAP) // 2
    assert b.left == a.left + a.width + g.COLUMN_GAP


def test_events_that_only_touch_do_not_overlap():
    plan = plan_of(ev_at("A", 10, 0, 60), ev_at("B", 11, 0, 60))
    assert spans(plan) == {"A": (0, 1, 60.0, 120.0), "B": (0, 1, 120.0, 180.0)}


def test_a_free_column_is_reused_inside_a_cluster():
    plan = plan_of(ev_at("Long", 10, 0, 120), ev_at("S1", 10, 0, 30), ev_at("S2", 10, 30, 30))
    got = spans(plan)
    assert {v[1] for v in got.values()} == {2}                                  # two columns, never three
    assert got["S1"][0] == got["S2"][0] != got["Long"][0]                       # the short ones share the free column


def test_overlap_is_decided_on_the_drawn_extents_not_the_real_ones():
    plan = plan_of(ev_at("A", 10, 0, 5), ev_at("B", 10, 10, 5))              # 10 min apart, each drawn 30 min
    assert spans(plan)["A"][1] == 2 and spans(plan)["B"][0] == 1


def test_three_overlapping_events_use_three_columns():
    plan = plan_of(ev_at("A", 10, 0, 120), ev_at("B", 10, 10, 120), ev_at("C", 10, 20, 120))
    assert [p.column for p in plan.pills] == [0, 1, 2] and all(p.columns == 3 for p in plan.pills)
    widths = {lay.timed_pill_rect(p).width for p in plan.pills}
    assert widths == {(g.PILLS_WIDTH - 2 * g.COLUMN_GAP) // 3}


def test_a_fourth_overlapping_event_is_not_drawn_and_counts_at_its_hour():
    plan = plan_of(ev_at("A", 10, 0, 120), ev_at("B", 10, 10, 120), ev_at("C", 10, 20, 120), ev_at("D", 10, 30, 120))
    assert [p.event["title"] for p in plan.pills] == ["A", "B", "C"]
    assert plan.more == [(60.0, 1)]                                          # the 10:00 band, one hidden event


def test_hidden_events_of_one_hour_share_one_count_and_other_hours_get_their_own():
    evs = [ev_at("A", 10, 0, 180), ev_at("B", 10, 5, 180), ev_at("C", 10, 10, 180),
           ev_at("H1", 10, 15, 30), ev_at("H2", 10, 40, 30), ev_at("H3", 11, 20, 30)]
    plan = plan_of(*evs)
    assert [p.event["title"] for p in plan.pills] == ["A", "B", "C"]
    assert plan.more == [(60.0, 2), (120.0, 1)]


def test_the_hour_band_of_a_hidden_event_that_began_before_the_window_is_the_top():
    evs = [ev_at("A", 8, 0, 180), ev_at("B", 8, 5, 180), ev_at("C", 8, 10, 180), ev_at("D", 8, 15, 180)]
    assert plan_of(*evs).more == [(0.0, 1)]


def test_clusters_are_independent():
    plan = plan_of(ev_at("A", 10, 0, 60), ev_at("B", 10, 30, 60), ev_at("C", 13, 0, 60))
    got = spans(plan)
    assert got["A"][1] == 2 and got["B"][1] == 2 and got["C"][:2] == (0, 1)


def test_a_chain_of_overlaps_is_one_cluster():
    plan = plan_of(ev_at("A", 10, 0, 60), ev_at("B", 10, 50, 60), ev_at("C", 11, 40, 60))
    assert {p.columns for p in plan.pills} == {2}
    assert [p.column for p in plan.pills] == [0, 1, 0]


def test_the_columns_limit_is_a_parameter():
    evs = [ev_at("A", 10, 0, 120), ev_at("B", 10, 10, 120), ev_at("C", 10, 20, 120)]
    plan = plan_of(*evs, columns=2)
    assert [p.event["title"] for p in plan.pills] == ["A", "B"] and plan.more == [(60.0, 1)]


def test_the_pool_limit_turns_the_last_pills_into_counts():
    evs = [ev_at("E%02d" % i, 9 + i // 2, 30 * (i % 2), 20) for i in range(12)]
    plan = plan_of(*evs, limit=5)
    assert [p.event["title"] for p in plan.pills] == ["E00", "E01", "E02", "E03", "E04"]
    assert sum(count for _, count in plan.more) == 7


def test_events_are_placed_in_start_order_whatever_the_input_order():
    plan = plan_of(ev_at("Later", 12, 0, 30), ev_at("Sooner", 10, 0, 30), ev_at("Middle", 11, 0, 30))
    assert [p.event["title"] for p in plan.pills] == ["Sooner", "Middle", "Later"]


def test_the_plan_does_not_change_the_events():
    ev = ev_at("A", 10, 0, 60)
    snapshot = dict(ev)
    plan_of(ev, ev_at("B", 10, 10, 60))
    assert ev == snapshot


def test_an_empty_window():
    plan = plan_of()
    assert plan.pills == [] and plan.more == []


def test_an_event_over_midnight_is_placed_in_a_window_that_crosses_it():
    start = T(2026, 11, 26, 20, 0)
    over = event("Night shift", "2026-11-26T23:00:00", "2026-11-27T02:00:00")
    (pill,) = lay.plan_timed([over], start).pills
    assert (pill.start, pill.end) == (180.0, 360.0)


def test_the_timed_pool_is_bounded_by_the_geometry():
    assert g.DAY_POOL <= 30 and g.D_PILL_IMG_FIRST + g.DAY_POOL <= g.D_PILL_LBL_FIRST


def test_the_plan_invariants_hold_for_random_days():
    rng = random.Random(20261126)
    for _ in range(60):
        window = WS + timedelta(minutes=rng.randrange(0, 600))
        events = []
        for i in range(rng.randrange(0, 60)):
            start = window + timedelta(minutes=rng.randrange(-300, 900))
            events.append(event("E%d" % i, start.isoformat(), (start + timedelta(minutes=rng.choice((0, 5, 15, 30, 60, 240)))).isoformat()))
        plan = lay.plan_timed(events, window)
        assert len(plan.pills) <= g.DAY_POOL
        rects = [lay.timed_pill_rect(p) for p in plan.pills]
        for rect in rects:
            assert rect.left >= g.PILLS_LEFT and rect.left + rect.width <= g.PILLS_RIGHT
            assert rect.top >= g.TL_TOP and rect.top + rect.height <= g.TL_BOTTOM
            assert rect.height >= g.MIN_PILL_MINUTES * g.PX_PER_MINUTE - 2
        for i, a in enumerate(rects):                                        # no two pills overlap
            for b in rects[i + 1:]:
                separate = (a.left + a.width <= b.left or b.left + b.width <= a.left
                            or a.top + a.height <= b.top or b.top + b.height <= a.top)
                assert separate, (a, b)
        drawn = {id(p.event) for p in plan.pills}
        visible = [e for e in events if lay._entry(e, window, g.WINDOW_MINUTES, g.MIN_PILL_MINUTES, 0) is not None]
        assert len(drawn) + sum(count for _, count in plan.more) == len(visible)
        assert len(plan.more) <= g.MORE_LABELS


def test_the_timed_pill_rect_columns_never_overlap_horizontally():
    for cols in (1, 2, 3):
        rects = [lay.timed_pill_rect(lay.TimedPill({}, c, cols, 0.0, 60.0)) for c in range(cols)]
        for a, b in zip(rects, rects[1:]):
            assert a.left + a.width + g.COLUMN_GAP == b.left
        assert rects[-1].left + rects[-1].width <= g.PILLS_RIGHT


def test_a_pill_at_the_top_of_the_timeline_sits_below_the_first_line():
    rect = lay.timed_pill_rect(lay.TimedPill({}, 0, 1, 0.0, 60.0))
    assert rect.top == g.TL_TOP + 1


def test_the_more_label_sits_in_the_strip_and_stays_inside_the_timeline():
    mid = lay.more_label_rect(120.0)
    assert (mid.left, mid.width) == (g.PILLS_RIGHT, g.MORE_WIDTH) and mid.top == g.TL_TOP + 120
    bottom = lay.more_label_rect(719.0)
    assert bottom.top + bottom.height == g.TL_BOTTOM
    assert mid.left + mid.width == g.SAFE_RIGHT


def test_all_timeline_geometry_is_inside_the_safe_area_and_above_the_color_key():
    assert g.SAFE_TOP <= g.TL_TOP - g.LINE_H // 2 and g.TL_BOTTOM < g.KEY_TOP
    assert g.KEY_TOP + g.KEY_HEIGHT < 930                                        # above the music band
    assert g.PILLS_RIGHT + g.MORE_WIDTH == g.SAFE_RIGHT
    assert g.ALLDAY_TOP + g.ALLDAY_HEIGHT <= g.TL_TOP - g.LINE_H // 2


# --- dim-aware text color -------------------------------------------------------------------------------------------------

DIMS = (0.0, 0.2, 0.4, 0.6, 0.8, 0.95)


def seen(fill, dim):
    """Independent restatement of the rule: (contrast of black text, contrast of white text) as seen under the overlay."""
    k = 1.0 - dim
    pill = lay.luminance(tuple(c * k for c in lay.parse_color(fill)))
    return lay.contrast_ratio(pill, 0.0), lay.contrast_ratio(lay.luminance((255.0 * k,) * 3), pill)


@pytest.mark.parametrize("color", PALETTE + ("#1565C0", "#000000", "#FFFFFF", "#FFB000", "#777777"))
def test_text_color_for_without_a_dim_is_the_plain_rule(color):
    assert lay.text_color_for(color) == lay.text_color_for(color, 0.0)
    black, white = seen(color, 0.0)
    assert lay.text_color_for(color) == (lay.BLACK_TEXT if black >= white else lay.WHITE_TEXT)


@pytest.mark.parametrize("dim", DIMS)
def test_the_text_color_is_the_better_contrast_as_seen_under_the_dim_overlay(dim):
    steps = (0, 64, 128, 192, 255)
    for r in steps:
        for gr in steps:
            for b in steps:
                color = "#%02X%02X%02X" % (r, gr, b)
                black, white = seen(color, dim)
                chosen = lay.text_color_for(color, dim)
                assert (black if chosen == lay.BLACK_TEXT else white) >= min(black, white) - 1e-9
                assert (black if chosen == lay.BLACK_TEXT else white) == pytest.approx(max(black, white))


def test_the_device_case_default_blue_under_a_60_percent_dim_measures_2_3_to_1_with_black_text():
    black, white = seen("#4FC3F7", 0.6)
    assert black == pytest.approx(2.33, abs=0.02) and white < black             # the best black or white can do there
    assert lay.text_color_for("#4FC3F7", 0.6) == lay.BLACK_TEXT


def test_under_a_dim_the_mid_tones_flip_to_white_text_that_measure_better():
    assert lay.text_color_for("#F06292", 0.0) == lay.BLACK_TEXT                  # pink: black on the bright screen ...
    assert lay.text_color_for("#F06292", 0.6) == lay.WHITE_TEXT                  # ... white once the overlay darkens it
    assert lay.text_color_for("#BA68C8", 0.4) == lay.WHITE_TEXT
    assert lay.text_color_for("#BA68C8", 0.0) == lay.BLACK_TEXT
    black, white = seen("#F06292", 0.6)
    assert white > black


def test_a_darker_overlay_never_makes_a_dark_pill_flip_back_to_black():
    for dim in DIMS:
        assert lay.text_color_for("#1565C0", dim) == lay.WHITE_TEXT


def test_a_full_dim_is_a_tie_and_black_wins_ties():
    assert lay.text_color_for("#4FC3F7", 1.0) == lay.BLACK_TEXT == lay.text_color_for("#000000", 1.0)


@pytest.mark.parametrize("bad,expect", [(None, 0.0), ("0.5", 0.0), (True, 0.0), (float("nan"), 0.0), (-1, 0.0),
                                        (7, 1.0), (0.25, 0.25), (1, 1.0)])
def test_clamp_dim(bad, expect):
    assert lay.clamp_dim(bad) == expect


def test_a_junk_dim_counts_as_no_dim():
    assert lay.text_color_for("#F06292", "dark") == lay.text_color_for("#F06292")


# --- pill_label for narrow pills -----------------------------------------------------------------------------------------

def test_a_narrow_pill_shows_the_time_only_when_less_than_min_title_characters_of_the_title_fit():
    ev = event("Busy", "2026-11-26T09:30:00", "2026-11-26T10:00:00")
    assert lay.pill_label(ev, "24h", 10, 3) == "09:30 Busy"
    assert lay.pill_label(ev, "24h", 9, 3) == "09:30 Bu…"                         # room 3: the title is cut, not dropped
    assert lay.pill_label(ev, "24h", 8, 3) == "09:30"                            # room 2 < 3: time only
    assert lay.pill_label(ev, "24h", 8) == "09:30 B…"                            # the default min_title is 1
    assert lay.pill_label(ev, "24h", 5, 3) == "09:30" and lay.pill_label(ev, "24h", 4, 3) == "09:…"


def test_min_title_does_not_touch_all_day_pills_or_12_hour_times():
    assert lay.pill_label(all_day_event("Holiday", "2026-11-26"), "24h", 4, 3) == "Hol…"
    ev = event("Busy", "2026-11-26T21:30:00", "2026-11-26T22:00:00")
    assert lay.pill_label(ev, "12h", 7, 3) == "9:30pm"


# --- half-hour marks and generalised hour marks ----------------------------------------------------------------------------

def test_half_marks_of_a_window_between_hours():
    marks = lay.half_marks(T(2026, 11, 26, 9, 5))
    assert [m for _, m in marks] == [25 + 60 * i for i in range(12)]
    assert marks[0][0] == T(2026, 11, 26, 9, 30) and marks[-1][0] == T(2026, 11, 26, 20, 30)
    assert all(when.minute == 30 for when, _ in marks)


def test_half_marks_of_a_window_that_starts_on_the_hour_or_on_the_half():
    on_hour = lay.half_marks(T(2026, 11, 26, 9, 0))
    assert [m for _, m in on_hour] == [30 + 60 * i for i in range(12)]
    on_half = lay.half_marks(T(2026, 11, 26, 9, 30))
    assert [m for _, m in on_half] == [60 * i for i in range(12)] and on_half[0][0] == T(2026, 11, 26, 9, 30)


def test_half_marks_fall_between_the_hour_marks():
    start = T(2026, 11, 26, 9, 5)
    hours = [m for _, m in lay.hour_marks(start)]
    halves = [m for _, m in lay.half_marks(start)]
    assert all(h - 30 in halves or h + 30 in halves for h in hours)
    assert sorted(hours + halves)[:4] == [25, 55, 85, 115]


def test_half_marks_never_exceed_their_pool_and_cross_midnight():
    for minute in range(0, 120):
        assert len(lay.half_marks(T(2026, 11, 26, 3, 0) + timedelta(minutes=minute))) <= g.HALF_LINES
    marks = lay.half_marks(T(2026, 11, 26, 20, 40))
    assert [when.hour for when, _ in marks][:5] == [21, 22, 23, 0, 1]


def test_marks_with_a_limit_and_an_inclusive_end():
    start = T(2026, 11, 26, 8, 0)
    assert [m for _, m in lay.hour_marks(start, 600)] == [60 * i for i in range(10)]                       # 18:00 excluded
    inclusive = lay.hour_marks(start, 600, g.WEEK_HOUR_MARKS, True)
    assert [m for _, m in inclusive] == [60 * i for i in range(11)] and inclusive[-1][0] == T(2026, 11, 26, 18)
    assert len(lay.hour_marks(start, 600, 3, True)) == 3


def test_a_24_hour_range_has_25_hour_marks_and_24_half_marks():
    midnight = T(2026, 11, 26)
    hours = lay.hour_marks(midnight, 1440, g.WEEK_HOUR_MARKS, True)
    halves = lay.half_marks(midnight, 1440, g.WEEK_HALF_MARKS, True)
    assert len(hours) == 25 and hours[-1] == (T(2026, 11, 27), 1440)
    assert len(halves) == 24 and halves[0][1] == 30 and halves[-1][1] == 1410


# --- plan_timed shared by both views -------------------------------------------------------------------------------------

def test_the_default_plan_is_the_day_views():
    evs = [ev_at("A", 10, 0, 120), ev_at("B", 10, 10, 120), ev_at("C", 10, 20, 120)]
    assert {p.columns for p in plan_of(*evs).pills} == {3}
    assert lay.plan_timed(evs, WS, columns=3).pills == plan_of(*evs).pills


def test_plan_timed_takes_a_window_length_columns_and_a_minimum_in_minutes_for_the_week():
    start = T(2026, 11, 26, 8, 0)                                             # a 10 hour range
    evs = [ev_at("A", 10, 0, 60), ev_at("B", 10, 30, 60), ev_at("C", 10, 40, 30)]
    plan = lay.plan_timed(evs, start, minutes=600, columns=2, min_minutes=26.0, limit=8, more_limit=4)
    assert [(p.event["title"], p.column, p.columns) for p in plan.pills] == [("A", 0, 2), ("B", 1, 2)]
    assert plan.more == [(120.0, 1)]                                          # C: the 10:00 band, 120 min into the range


def test_a_fractional_minimum_keeps_the_minimum_extent_at_a_coarse_scale():
    start = T(2026, 11, 26, 0, 0)
    (pill,) = lay.plan_timed([ev_at("Short", 10, 0, 5)], start, minutes=1440, min_minutes=62.5).pills
    assert (pill.start, pill.end) == (600.0, 662.5)


def test_hidden_bands_beyond_more_limit_merge_into_the_last_label():
    evs = [ev_at("A", 10, 0, 240), ev_at("B", 10, 5, 240),
           ev_at("H1", 10, 15, 30), ev_at("H2", 11, 15, 30), ev_at("H3", 12, 15, 30), ev_at("H4", 13, 15, 30)]
    full = plan_of(*evs, columns=2).more
    assert full == [(60.0, 1), (120.0, 1), (180.0, 1), (240.0, 1)]
    merged = plan_of(*evs, columns=2, more_limit=2).more
    assert merged == [(60.0, 1), (120.0, 3)]                                  # nothing is lost, the tail is summed
    assert plan_of(*evs, columns=2, more_limit=1).more == [(60.0, 4)]
    assert plan_of(*evs, columns=2, more_limit=0).more == []


def test_the_default_more_limit_is_the_day_views_label_count():
    assert lay.plan_timed.__kwdefaults__["more_limit"] == g.MORE_LABELS


# --- timed_pill_rect and line_y with an axis of their own -----------------------------------------------------------------

def test_timed_pill_rect_for_another_axis():
    pill = lay.TimedPill({}, 0, 1, 60.0, 180.0)
    assert lay.timed_pill_rect(pill, left=500, width=200, top=100, px_per_minute=0.5) == Rect(500, 100 + 30 + 1, 200, 58)


def test_timed_pill_rect_columns_in_a_narrow_area():
    a, b = (lay.timed_pill_rect(lay.TimedPill({}, c, 2, 0.0, 60.0), left=500, width=200, top=0, px_per_minute=1.0)
            for c in (0, 1))
    assert a.width == b.width == (200 - g.COLUMN_GAP) // 2 and b.left == a.left + a.width + g.COLUMN_GAP
    assert b.left + b.width <= 700


def test_line_y_for_another_axis():
    assert lay.line_y(60, 184, 2.0) == 304 and lay.line_y(0, 184, 0.5) == 184
    assert lay.line_y(60) == g.TL_TOP + 60


# --- the week view: the visible range ------------------------------------------------------------------------------------

WEEK = [date(2026, 11, 23) + timedelta(days=i) for i in range(7)]               # Mon .. Sun, Thursday is the 26th


def wk(*per_day):
    """Per-day timed event lists for WEEK from {(day offset): [events]}."""
    out = [[] for _ in WEEK]
    for offset, events in per_day:
        out[offset] = list(events)
    return out


def at(day, start, end, title="E"):
    d = WEEK[day].isoformat()
    return event(title, "%sT%s:00" % (d, start), "%sT%s:00" % (d, end))


def test_an_empty_week_shows_the_default_range():
    assert lay.week_range(WEEK, wk()) == g.WEEK_DEFAULT_RANGE == (480, 1080)


def test_the_range_runs_from_the_earliest_start_to_the_latest_end_rounded_out_to_the_half_hour():
    assert lay.week_range(WEEK, wk((0, [at(0, "08:10", "09:00")]), (4, [at(4, "17:20", "17:40")]))) == (480, 1080)
    assert lay.week_range(WEEK, wk((1, [at(1, "07:00", "08:00")]), (4, [at(4, "19:00", "20:00")]))) == (420, 1200)
    assert lay.week_range(WEEK, wk((2, [at(2, "06:59", "17:01")]))) == (390, 1050)


def test_a_range_shorter_than_8_hours_is_expanded_around_the_events():
    assert lay.week_range(WEEK, wk((3, [at(3, "09:30", "10:15")]))) == (360, 840)             # 06:00 - 14:00
    assert lay.week_range(WEEK, wk((3, [at(3, "10:00", "17:00")]))) == (570, 1050)           # 7 h: 09:30 - 17:30
    assert lay.week_range(WEEK, wk((3, [at(3, "09:00", "17:00")]))) == (540, 1020)           # exactly 8 h stays


def test_an_expanded_range_is_clamped_to_the_day():
    assert lay.week_range(WEEK, wk((0, [at(0, "00:00", "01:00")]))) == (0, 480)
    assert lay.week_range(WEEK, wk((0, [at(0, "23:00", "23:59")]))) == (960, 1440)
    assert lay.week_range(WEEK, wk((0, [at(0, "22:00", "23:30")]))) == (960, 1440)


def test_a_zero_length_event_still_gets_a_range_that_holds_it():
    lo, hi = lay.week_range(WEEK, wk((3, [at(3, "09:30", "09:30")])))
    assert lo <= 570 and hi >= 571 and hi - lo >= 480


def test_the_longest_range_is_24_hours():
    assert lay.week_range(WEEK, wk((0, [at(0, "00:00", "23:59")]))) == (0, 1440)
    assert lay.week_range(WEEK, wk((0, [at(0, "00:00", "00:30")]), (6, [at(6, "23:30", "23:59")]))) == (0, 1440)


def test_an_event_over_midnight_is_clipped_to_each_of_its_days():
    night = event("Night", "2026-11-25T22:00:00", "2026-11-26T02:00:00")
    assert lay.week_range(WEEK, wk((2, [night]), (3, [night]))) == (0, 1440)       # 22:00-24:00 on Wed, 00:00-02:00 on Thu
    early = event("Late", "2026-11-25T19:00:00", "2026-11-26T01:00:00")
    assert lay.week_range(WEEK, wk((2, [early]))) == (960, 1440)                    # only Wednesday is in the lists


def test_malformed_events_are_ignored_by_the_range():
    junk = [{"start": "x", "end": "y", "title": "bad"}, {"title": "none"}]
    assert lay.week_range(WEEK, wk((0, junk))) == g.WEEK_DEFAULT_RANGE


def test_the_range_is_on_the_half_hour_between_8_and_24_hours_and_holds_every_event():
    rng = random.Random(1126)
    for _ in range(200):
        per_day = [[] for _ in WEEK]
        spans = []
        for _ in range(rng.randrange(1, 6)):
            day = rng.randrange(7)
            start = rng.randrange(0, 1440)
            end = min(1440, start + rng.choice((0, 5, 30, 60, 240, 900)))
            per_day[day].append(at(day, "%02d:%02d" % divmod(start, 60), "%02d:%02d" % divmod(end, 60) if end < 1440
                                   else "23:59"))
            spans.append((start, min(end, 1439)))
        lo, hi = lay.week_range(WEEK, per_day)
        assert lo % 30 == 0 and hi % 30 == 0 and 0 <= lo < hi <= 1440
        assert 480 <= hi - lo <= 1440
        assert lo <= min(s for s, _ in spans) and hi >= max(e for _, e in spans)


def test_the_scale_is_the_grid_height_over_the_range():
    assert lay.week_scale(480, 1080) == pytest.approx(g.WEEK_GRID_H / 600.0)
    assert lay.week_scale(0, 1440) == pytest.approx(g.WEEK_GRID_H / 1440.0)
    assert lay.week_scale(0, 0) > 0                                                  # never a division by zero
    assert lay.week_scale(480, 1080) * 600 == pytest.approx(g.WEEK_GRID_H)


def test_the_minimum_pill_extent_in_minutes_follows_the_scale():
    assert lay.week_min_minutes(1.0) == g.MIN_EXTENT_PX
    assert lay.week_min_minutes(lay.week_scale(0, 1440)) * lay.week_scale(0, 1440) == pytest.approx(g.MIN_EXTENT_PX)


def test_the_grid_lines_stay_inside_the_grid_for_every_range():
    for lo, hi in ((480, 1080), (0, 1440), (0, 480), (960, 1440), (570, 1050)):
        assert lay.week_line_y(0, lo, hi) == g.WEEK_GRID_TOP
        assert lay.week_line_y(hi - lo, lo, hi) == g.WEEK_GRID_BOTTOM
        assert g.WEEK_GRID_BOTTOM < g.KEY_TOP


# --- the week view: columns, pills and labels ------------------------------------------------------------------------------

def test_the_seven_columns_tile_the_grid_exactly():
    lefts = [lay.week_column_left(i) for i in range(7)]
    assert lefts[0] == g.WEEK_GRID_LEFT and lefts[-1] + g.WEEK_COL_W == g.SAFE_RIGHT
    assert all(b - a == g.WEEK_COL_W for a, b in zip(lefts, lefts[1:]))


def test_the_pill_area_of_a_column_shrinks_when_the_column_has_a_count_strip():
    left, width = lay.week_area(3)
    assert (left, width) == (lay.week_column_left(3) + g.WEEK_COL_INSET, g.WEEK_COL_W - 2 * g.WEEK_COL_INSET)
    assert lay.week_area(3, True) == (left, width - g.WEEK_MORE_W)


def test_a_week_day_plan_places_two_events_side_by_side_in_their_column():
    thursday = date(2026, 11, 26)
    a = event("A", "2026-11-26T10:00:00", "2026-11-26T11:00:00")
    b = event("B", "2026-11-26T10:30:00", "2026-11-26T11:30:00")
    plan = lay.week_day_plan([a, b], thursday, 480, 1080)
    assert [(p.event["title"], p.column, p.columns, p.start, p.end) for p in plan.pills] == [
        ("A", 0, 2, 120.0, 180.0), ("B", 1, 2, 150.0, 210.0)]
    first, second = (lay.week_pill_rect(p, 3, 480, 1080) for p in plan.pills)
    assert first == Rect(890, 323, 113, 67) and second == Rect(1007, 358, 113, 67)
    assert second.left + second.width == lay.week_area(3)[0] + lay.week_area(3)[1]


def test_a_third_overlapping_event_is_counted_at_its_hour_and_leaves_room_for_the_count():
    thursday = date(2026, 11, 26)
    evs = [event("A", "2026-11-26T10:00:00", "2026-11-26T11:00:00"), event("B", "2026-11-26T10:30:00", "2026-11-26T11:30:00"),
           event("C", "2026-11-26T10:40:00", "2026-11-26T11:10:00")]
    plan = lay.week_day_plan(evs, thursday, 480, 1080)
    assert [p.event["title"] for p in plan.pills] == ["A", "B"] and plan.more == [(120.0, 1)]
    rects = [lay.week_pill_rect(p, 3, 480, 1080, True) for p in plan.pills]
    assert [r.width for r in rects] == [93, 93]
    strip = lay.week_more_rect(3, 120.0, 480, 1080)
    assert rects[1].left + rects[1].width <= strip.left and strip.left + strip.width <= lay.week_column_left(4)


def test_a_week_day_plan_is_bounded_by_the_pool_and_counts_the_rest():
    thursday = date(2026, 11, 26)
    evs = [event("E%d" % i, "2026-11-26T%02d:00:00" % (8 + i), "2026-11-26T%02d:20:00" % (8 + i)) for i in range(10)]
    plan = lay.week_day_plan(evs, thursday, 480, 1080)
    assert len(plan.pills) == g.WEEK_DAY_POOL and sum(c for _, c in plan.more) == 2
    assert len(plan.more) <= g.WEEK_MORE_PER_DAY


def test_a_week_day_plan_ignores_all_day_events():
    plan = lay.week_day_plan([all_day_event("Holiday", "2026-11-26"), event("A", "2026-11-26T10:00:00", "2026-11-26T11:00:00")],
                             date(2026, 11, 26), 480, 1080)
    assert [p.event["title"] for p in plan.pills] == ["A"]


def test_a_24_hour_week_pill_is_never_shorter_than_a_line_of_text():
    evs = [event("Q", "2026-11-26T10:00:00", "2026-11-26T10:05:00")]
    (pill,) = lay.week_day_plan(evs, date(2026, 11, 26), 0, 1440).pills
    assert lay.week_pill_rect(pill, 3, 0, 1440).height >= g.PILL_MIN_H


def test_week_pills_never_overlap_and_stay_inside_their_column_for_random_days():
    rng = random.Random(2611)
    for _ in range(40):
        lo, hi = rng.choice(((480, 1080), (0, 1440), (360, 840), (960, 1440)))
        events = []
        for i in range(rng.randrange(0, 25)):
            start = datetime(2026, 11, 26) + timedelta(minutes=rng.randrange(-60, 1500))
            events.append(event("E%d" % i, start.isoformat(),
                                (start + timedelta(minutes=rng.choice((0, 15, 60, 240)))).isoformat()))
        plan = lay.week_day_plan(events, date(2026, 11, 26), lo, hi)
        rects = [lay.week_pill_rect(p, 3, lo, hi, bool(plan.more)) for p in plan.pills]
        column = lay.week_column_left(3)
        for rect in rects:
            assert column <= rect.left and rect.left + rect.width <= column + g.WEEK_COL_W
            assert g.WEEK_GRID_TOP <= rect.top and rect.top + rect.height <= g.WEEK_GRID_BOTTOM
            assert rect.height >= g.PILL_MIN_H
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                assert (a.left + a.width <= b.left or b.left + b.width <= a.left
                        or a.top + a.height <= b.top or b.top + b.height <= a.top), (a, b)
        assert len(plan.pills) <= g.WEEK_DAY_POOL and len(plan.more) <= g.WEEK_MORE_PER_DAY


def test_the_week_count_label_sits_in_the_strip_and_stays_inside_the_grid():
    mid = lay.week_more_rect(3, 120.0, 480, 1080)
    assert (mid.left, mid.width) == (lay.week_column_left(4) - g.WEEK_COL_INSET - g.WEEK_MORE_W, g.WEEK_MORE_W)
    assert mid.top == g.WEEK_GRID_TOP + 138
    bottom = lay.week_more_rect(3, 599.0, 480, 1080)
    assert bottom.top + bottom.height == g.WEEK_GRID_BOTTOM


def test_the_now_line_is_in_todays_column_at_the_current_minute():
    rect = lay.week_now_rect(3, T(2026, 11, 26, 10, 7, 40), 480, 1080)
    assert rect == Rect(lay.week_column_left(3), 329, g.WEEK_COL_W, g.NOW_HEIGHT)
    later = lay.week_now_rect(3, T(2026, 11, 26, 10, 8), 480, 1080)
    assert later.top > rect.top                                                   # it moves down once a minute


def test_the_now_line_is_hidden_outside_the_visible_range_and_shown_at_its_ends():
    assert lay.week_now_rect(3, T(2026, 11, 26, 7, 59), 480, 1080) is None
    assert lay.week_now_rect(3, T(2026, 11, 26, 18, 1), 480, 1080) is None
    assert lay.week_now_rect(3, T(2026, 11, 26, 8, 0), 480, 1080).top == g.WEEK_GRID_TOP - g.NOW_HEIGHT // 2
    assert lay.week_now_rect(3, T(2026, 11, 26, 18, 0), 480, 1080) is not None


def test_header_geometry_of_a_day_column():
    head, today, marker = lay.week_head_rect(3), lay.week_today_rect(3), lay.week_marker_rect(3)
    assert head == Rect(888, g.WEEK_HEAD_TOP, 234, g.WEEK_HEAD_H)
    assert today.top == g.WEEK_HEAD_TOP and today.top + today.height == g.WEEK_GRID_BOTTOM
    assert head.left <= today.left and today.left + today.width <= head.left + head.width
    assert head.left <= marker.left and marker.left + marker.width <= head.left + head.width
    assert head.top <= marker.top and marker.top + marker.height <= head.top + head.height


def test_an_all_day_event_is_a_small_pill_in_its_column():
    assert lay.week_all_day([], 2) == (None, 0)
    item, extra = lay.week_all_day([all_day_event("Holiday", "2026-11-26")], 3)
    assert extra == 0 and item.text == "Holiday"
    assert item.pill == Rect(lay.week_area(3)[0], g.WEEK_ALLDAY_TOP, g.WEEK_COL_W - 2 * g.WEEK_COL_INSET, g.WEEK_ALLDAY_H)


def test_more_all_day_events_leave_room_for_a_count_and_truncate_the_title():
    evs = [all_day_event("A very long holiday title", "2026-11-26"), all_day_event("b", "2026-11-26"),
           all_day_event("c", "2026-11-26")]
    item, extra = lay.week_all_day(evs, 4)
    assert extra == 2 and item.text == "A very long ho…"
    strip = lay.week_all_day_more_rect(4)
    assert item.pill.left + item.pill.width == strip.left and strip.left + strip.width <= lay.week_column_left(5)
    assert lay.week_all_day([event("Timed", "2026-11-26T10:00:00", "2026-11-26T11:00:00")], 3) == (None, 0)
    item, _ = lay.week_all_day([{"all_day": True, "title": ""}], 0)
    assert item.text == lay.NO_TITLE


def test_the_range_text_of_a_week_inside_one_month_and_across_two():
    assert lay.week_range_text(WEEK, formats.ENGLISH) == "23 – 29 November"
    nov30 = [date(2026, 11, 30) + timedelta(days=i) for i in range(7)]
    assert lay.week_range_text(nov30, formats.ENGLISH) == "30 Nov – 6 Dec"
    dec28 = [date(2026, 12, 28) + timedelta(days=i) for i in range(7)]
    assert lay.week_range_text(dec28, formats.ENGLISH) == "28 Dec – 3 Jan"
    sunday = [date(2026, 11, 22) + timedelta(days=i) for i in range(7)]
    assert lay.week_range_text(sunday, formats.ENGLISH) == "22 – 28 November"


def test_the_range_text_uses_the_localized_names():
    class German:
        def month_long(self, i):
            return "Dezember" if i == 11 else "?"

        def month_short(self, i):
            return "Dez" if i == 11 else "?"

    dec = [date(2026, 12, 7) + timedelta(days=i) for i in range(7)]
    assert lay.week_range_text(dec, German()) == "7 – 13 Dezember"


def test_the_title_adds_the_iso_week_number_only_for_monday_first_weeks_when_wanted():
    assert lay.week_title(WEEK, formats.ENGLISH, "mon", True) == "23 – 29 November  ·  Week 48"
    assert lay.week_title(WEEK, formats.ENGLISH, "mon", False) == "23 – 29 November"
    assert lay.week_title(WEEK, formats.ENGLISH, "sun", True) == "23 – 29 November"
    dec28 = [date(2026, 12, 28) + timedelta(days=i) for i in range(7)]
    assert lay.week_title(dec28, formats.ENGLISH, "mon", True) == "28 Dec – 3 Jan  ·  Week 53"


def test_the_day_header_text():
    assert lay.week_head_text(date(2026, 11, 23), formats.ENGLISH) == "Mon 23"
    assert lay.week_head_text(date(2026, 11, 29), formats.ENGLISH) == "Sun 29"


def test_timed_events_filters_all_day_and_non_dicts():
    timed = event("T", "2026-11-26T10:00:00", "2026-11-26T11:00:00")
    assert lay.timed_events([all_day_event("H", "2026-11-26"), timed, None, 5]) == [timed]


# --- :30 labels, the density rule and the dim maths (1.2.1) ------------------------------------------------------------------

def test_half_label_24h_and_12h():
    assert lay.half_label(T(2026, 11, 26, 9, 30), "24h") == "09:30"
    assert lay.half_label(T(2026, 11, 26, 0, 30), "24h") == "00:30"
    assert lay.half_label(T(2026, 11, 26, 9, 30), "12h") == "9:30am"
    assert lay.half_label(T(2026, 11, 26, 0, 30), "12h") == "12:30am"
    assert lay.half_label(T(2026, 11, 26, 12, 30), "12h") == "12:30pm"
    assert lay.half_label(T(2026, 11, 26, 23, 30), "12h") == "11:30pm"
    with pytest.raises(ValueError):
        lay.half_label(T(2026, 11, 26, 9, 30), "x")


def test_half_labels_follow_the_hour_label_style():
    for hour in range(24):
        when = T(2026, 11, 26, hour, 30)
        assert lay.half_label(when, "24h").split(":")[0] == lay.hour_label(when, "24h").split(":")[0]
        assert lay.half_label(when, "12h") == lay.hour_label(when, "12h")[:-2] + ":30" + lay.hour_label(when, "12h")[-2:]


def test_the_day_view_always_shows_half_hour_labels():
    assert g.PX_PER_MINUTE * 30 >= g.HALF_LABEL_MIN_PX and lay.half_labels_shown(g.PX_PER_MINUTE) is True


def test_the_density_rule_is_28_px_per_half_hour():
    assert g.HALF_LABEL_MIN_PX == 28
    assert lay.half_labels_shown(28 / 30.0) is True and lay.half_labels_shown(27.9 / 30.0) is False
    assert lay.half_labels_shown(0.0) is False


def test_week_ranges_up_to_12_hours_show_half_hour_labels_and_longer_ones_do_not():
    for minutes in range(g.WEEK_MIN_MINUTES, 1440 + 1, g.WEEK_STEP):
        shown = lay.half_labels_shown(lay.week_scale(0, minutes))
        assert shown == (minutes <= 720), minutes
    assert lay.week_scale(0, 720) * 30 == pytest.approx(28.83, abs=0.01)
    assert lay.week_scale(0, 750) * 30 == pytest.approx(27.68, abs=0.01)


def test_the_label_pools_hold_every_label_the_rule_can_show():
    most = 0
    for start in (0, 30):
        for minutes in range(g.WEEK_MIN_MINUTES, 721, g.WEEK_STEP):
            marks = lay.half_marks(T(2026, 11, 26) + timedelta(minutes=start), minutes, 99, True)
            most = max(most, len(marks))
    assert most == g.WEEK_HALF_LABELS == 13
    day_most = max(len(lay.half_marks(T(2026, 11, 26, 3, 0) + timedelta(minutes=m))) for m in range(60))
    assert day_most == g.HALF_LABELS == 12


def test_the_grid_tints_as_seen_under_the_dim_overlay():
    assert lay.shown_level("FFFFFFFF", 0.0) == 255 and lay.shown_level("FFFFFFFF", 1.0) == 0
    assert lay.shown_level("26FFFFFF", 0.6) == 15 and lay.shown_level("1AFFFFFF", 0.6) == 10         # 1.2.0, as measured
    assert lay.shown_level(g.LINE_TINT, 0.6) == 32 and lay.shown_level(g.HALF_LINE_TINT, 0.6) == 19
    assert lay.shown_level(g.SOFT, 0.6) == 82 and lay.shown_level(g.HALF_LABEL_COLOR, 0.6) == 64
    assert lay.shown_level(g.LINE_TINT, "dark") == lay.shown_level(g.LINE_TINT, 0.0)                  # junk dim is 0


def test_the_half_hour_line_is_at_least_as_visible_as_the_1_2_0_hour_line():
    assert lay.shown_level(g.HALF_LINE_TINT, 0.6) >= lay.shown_level("26FFFFFF", 0.6)
    assert lay.shown_level(g.LINE_TINT, 0.6) > lay.shown_level(g.HALF_LINE_TINT, 0.6)


# --- room under descenders ---------------------------------------------------------------------------------------------------

FONT_BOX_PX = 28          # 1.2.0 on the device: "y" touched the bottom of a 28 px pill (0 px clearance), i.e. the glyph box


def descender_clearance(pill: Rect) -> int:
    """Pixels between the lowest descender and the pill's bottom edge, if the glyphs fill FONT_BOX_PX centred in the label."""
    label = lay.text_rect(pill)
    bottom = label.top + (label.height - FONT_BOX_PX) // 2 + FONT_BOX_PX
    return pill.top + pill.height - bottom


def test_every_kind_of_pill_leaves_two_pixels_under_descenders():
    month = lay.month_pill_rect(0, 0)
    day_pill = lay.timed_pill_rect(lay.TimedPill({}, 0, 1, 60.0, 60.0 + g.MIN_PILL_MINUTES))
    week_pill = lay.week_pill_rect(lay.TimedPill({}, 0, 1, 0.0, 30.0 / lay.week_scale(480, 1080)), 0, 480, 1080)
    for pill in (month, day_pill, week_pill, Rect(0, 0, 200, g.ALLDAY_HEIGHT), Rect(0, 0, 200, g.WEEK_ALLDAY_H),
                 Rect(0, 0, 200, g.KEY_HEIGHT)):
        assert descender_clearance(pill) >= 2, pill
    assert descender_clearance(Rect(0, 0, 200, 28)) == g.TEXT_NUDGE_Y                       # what 1.2.0's size would give


def test_the_label_stays_mostly_inside_its_pill():
    pill = lay.month_pill_rect(8, 1)
    label = lay.text_rect(pill)
    assert 0 < pill.top - label.top <= 2 and label.height == pill.height


def test_the_shortest_timed_pill_is_a_full_pill_inside_its_own_extent():
    for ppm in (1.0, 0.8, 0.48):
        pill = lay.TimedPill({}, 0, 1, 100.0, 100.0 + g.MIN_EXTENT_PX / ppm)
        rect = lay.timed_pill_rect(pill, px_per_minute=ppm)
        assert rect.height == g.PILL_MIN_H
        assert g.TL_TOP + round(100 * ppm) <= rect.top and rect.top + rect.height <= g.TL_TOP + round(pill.end * ppm)


def test_longer_pills_keep_a_one_pixel_gap_above_and_below():
    rect = lay.timed_pill_rect(lay.TimedPill({}, 0, 1, 60.0, 120.0))
    assert (rect.top, rect.height) == (g.TL_TOP + 61, 58)


def test_back_to_back_30_minute_events_stay_in_one_column_and_do_not_overlap():
    plan = plan_of(ev_at("A", 10, 0, 30), ev_at("B", 10, 30, 30), ev_at("C", 11, 0, 30))
    assert [p.column for p in plan.pills] == [0, 0, 0] and all(p.columns == 1 for p in plan.pills)
    rects = [lay.timed_pill_rect(p) for p in plan.pills]
    assert all(r.height == g.PILL_MIN_H for r in rects)
    assert all(b.top - (a.top + a.height) >= 0 for a, b in zip(rects, rects[1:]))          # touching at worst


def test_the_month_cell_still_holds_three_pills_and_the_plus_n_line():
    from resources.lib.aod.calendar_grid import cell_rect
    for index in (0, 20, 41):
        box = cell_rect(index)
        pills = [lay.month_pill_rect(index, slot) for slot in range(3)]
        assert all(p.height == 30 for p in pills)
        assert pills[0].top >= box.top + g.NUM_HEIGHT                                       # below the number / "+N" line
        assert pills[-1].top + pills[-1].height <= box.top + box.height
    assert cell_rect(41).top + cell_rect(41).height < g.KEY_TOP


# --- the "Updated" stamp (1.2.2) -------------------------------------------------------------------------------------------

STAMP_NOW = T(2026, 11, 26, 10, 5, 33)                 # a Thursday
DOT = " · "


def test_stamp_text_of_a_poll_today_is_just_the_clock_time():
    assert lay.stamp_text(T(2026, 11, 26, 9, 29, 58), 0, STAMP_NOW, "24h", formats.ENGLISH) == ("Updated 09:29", "")


def test_stamp_text_names_the_weekday_when_the_poll_was_not_today():
    assert lay.stamp_text(T(2026, 11, 25, 9, 29), 0, STAMP_NOW, "24h", formats.ENGLISH) == ("Updated Wed 09:29", "")
    assert lay.stamp_text(T(2026, 11, 22, 23, 59), 0, STAMP_NOW, "24h", formats.ENGLISH) == ("Updated Sun 23:59", "")


def test_stamp_text_today_is_decided_by_the_date_not_by_24_hours():
    just_before_midnight = T(2026, 11, 25, 23, 58)
    assert lay.stamp_text(just_before_midnight, 0, T(2026, 11, 26, 0, 1), "24h", formats.ENGLISH)[0] == "Updated Wed 23:58"
    assert lay.stamp_text(T(2026, 11, 26, 0, 0), 0, T(2026, 11, 26, 23, 59), "24h", formats.ENGLISH)[0] == "Updated 00:00"


def test_stamp_text_follows_the_12_hour_setting():
    assert lay.stamp_text(T(2026, 11, 26, 9, 29), 0, STAMP_NOW, "12h", formats.ENGLISH)[0] == "Updated 9:29 AM"
    assert lay.stamp_text(T(2026, 11, 26, 0, 5), 0, STAMP_NOW, "12h", formats.ENGLISH)[0] == "Updated 12:05 AM"
    assert lay.stamp_text(T(2026, 11, 26, 12, 0), 0, STAMP_NOW, "12h", formats.ENGLISH)[0] == "Updated 12:00 PM"
    assert lay.stamp_text(T(2026, 11, 25, 21, 7), 0, STAMP_NOW, "12h", formats.ENGLISH)[0] == "Updated Wed 9:07 PM"


def test_stamp_text_never_shows_seconds():
    assert lay.stamp_text(T(2026, 11, 26, 9, 29, 58), 0, STAMP_NOW, "24h")[0] == "Updated 09:29"


@pytest.mark.parametrize("failing,expect", [(0, ""), (1, DOT + "1 calendar not updating"),
                                            (2, DOT + "2 calendars not updating"),
                                            (8, DOT + "8 calendars not updating")])
def test_stamp_text_counts_the_calendars_that_are_not_updating(failing, expect):
    text, warn = lay.stamp_text(T(2026, 11, 26, 9, 29), failing, STAMP_NOW, "24h", formats.ENGLISH)
    assert text == "Updated 09:29" and warn == expect


def test_stamp_text_without_a_stamp_is_empty_even_when_calendars_fail():
    assert lay.stamp_text(None, 0, STAMP_NOW, "24h", formats.ENGLISH) == ("", "")
    assert lay.stamp_text(None, 3, STAMP_NOW, "24h", formats.ENGLISH) == ("", "")
    assert lay.stamp_text("2026-11-26T09:29:00", 0, STAMP_NOW, "24h", formats.ENGLISH) == ("", "")      # not a datetime


@pytest.mark.parametrize("bad", [-1, None, "2", 1.5, True])
def test_stamp_text_ignores_a_bad_failing_count(bad):
    assert lay.stamp_text(T(2026, 11, 26, 9, 29), bad, STAMP_NOW, "24h", formats.ENGLISH) == ("Updated 09:29", "")


def test_stamp_text_uses_the_localized_short_weekday_and_keeps_markup_out_of_it():
    class Names:
        def weekday_short(self, i):
            return "[B]Mi[/B]"

    text, _ = lay.stamp_text(T(2026, 11, 25, 9, 29), 0, STAMP_NOW, "24h", Names())
    assert text == "Updated (B)Mi(/B) 09:29"
    assert "[" not in text and "]" not in text


def test_stamp_text_without_names_falls_back_to_english():
    assert lay.stamp_text(T(2026, 11, 25, 9, 29), 0, STAMP_NOW, "24h", None)[0] == "Updated Wed 09:29"


def test_stamp_text_rejects_a_time_format_the_caller_did_not_validate():
    with pytest.raises(ValueError):
        lay.stamp_text(T(2026, 11, 26, 9, 29), 0, STAMP_NOW, "military", formats.ENGLISH)


def test_stamp_markup_draws_only_the_warning_in_red():
    assert lay.stamp_markup("Updated 09:29", "") == "Updated 09:29"
    assert lay.stamp_markup("Updated 09:29", DOT + "1 calendar not updating") == (
        "Updated 09:29[COLOR FFFF4D4D]" + DOT + "1 calendar not updating[/COLOR]")
    assert lay.stamp_markup("", "") == "" and lay.stamp_markup("", DOT + "1 calendar not updating") == ""
    assert g.STAMP_WARN_COLOR == "FFFF4D4D"


def test_every_stamp_text_fits_the_stamp_box():
    worst = []
    for fmt in ("24h", "12h"):
        for ok in (T(2026, 11, 26, 12, 59), T(2026, 11, 25, 12, 59)):
            for failing in (0, 1, 8):
                text, warn = lay.stamp_text(ok, failing, STAMP_NOW, fmt, formats.ENGLISH)
                worst.append(len(text + warn))
    assert max(worst) * g.CHAR_PX <= g.STAMP_RECT.width


def test_parse_stamp_accepts_naive_iso_text_only():
    assert lay.parse_stamp("2026-11-26T09:29:58") == T(2026, 11, 26, 9, 29, 58)
    for bad in (None, "", "yesterday", 5, ["2026-11-26T09:29:58"], "2026-11-26T09:29:58+00:00"):
        assert lay.parse_stamp(bad) is None


def test_stamp_from_cache_takes_the_newest_last_ok_and_counts_the_failed_feeds():
    feeds = [{"id": "a", "last_ok": "2026-11-26T09:00:00", "last_error": None},
             {"id": "b", "last_ok": "2026-11-26T09:45:10", "last_error": "HTTP 500"},
             {"id": "c", "last_ok": None, "last_error": "HTTP 404"}]
    assert lay.stamp_from_cache({"feeds": feeds}) == (T(2026, 11, 26, 9, 45, 10), 2)


@pytest.mark.parametrize("cache", [None, {}, {"feeds": None}, {"feeds": "x"}, {"feeds": []}, {"feeds": [None, 5, "x", {}]},
                                   {"feeds": [{"last_ok": "garbage", "last_error": ""}]}, "cache", []])
def test_stamp_from_cache_tolerates_anything(cache):
    assert lay.stamp_from_cache(cache) == (None, 0)
