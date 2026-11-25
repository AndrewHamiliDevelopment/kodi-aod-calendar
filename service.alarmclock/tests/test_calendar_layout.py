"""Pure layout maths of the calendar views: pill colors, text, month cells, rows, and the day view's sliding window."""
from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_layout as lay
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
    assert g.MONTH_PILL_H >= 24                                                # one line of the small font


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
    assert (text.top, text.height) == (pill.top, pill.height)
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
    plan = plan_of(ev_at("A", 10, 0, 5), ev_at("B", 10, 10, 5))              # 10 min apart, each drawn 28 min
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
