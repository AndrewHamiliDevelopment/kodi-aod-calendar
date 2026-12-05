"""The month, day and week view drivers against fake controls: what each control is told, for a given cache and time."""
from __future__ import annotations

import pytest

from resources.lib import log
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_grid as grid
from resources.lib.aod import calendar_layout as lay
from resources.lib.aod import formats
from resources.lib.aod.calendar_geometry import Rect
from resources.lib.aod.calendar_views import Body, DayView, MonthView, Surface, Textures, WeekView
from tests.calendar_fakes import FakeWindow, all_day_event, cache_of, day_pill, event, month_pill, week_pill
from tests.helpers import T, make_alarm

def test_every_view_names_its_own_stamp_control():
    s = Surface(FakeWindow())
    assert (MonthView(s).stamp_id, DayView(s).stamp_id, WeekView(s).stamp_id) == (g.M_STAMP, g.D_STAMP, g.W_STAMP)


def test_markup_label_keeps_the_color_markup_that_label_strips():
    w = FakeWindow()
    s = Surface(w)
    s.markup_label(g.D_STAMP, "Updated 09:29[COLOR FFFF4D4D] · 1 calendar not updating[/COLOR]")
    assert w.getControl(g.D_STAMP).label == "Updated 09:29[COLOR FFFF4D4D] · 1 calendar not updating[/COLOR]"
    s.label(g.D_NEXT, "[COLOR red]x[/COLOR]")
    assert w.getControl(g.D_NEXT).label == "(COLOR red)x(/COLOR)"                        # everything else stays neutralised


def test_markup_label_failure_is_reported_and_never_raised(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    s = Surface(FakeWindow({g.D_STAMP: ("setLabel",)}))
    assert s.markup_label(g.D_STAMP, "Updated 09:29") is False
    assert s.markup_label(g.D_STAMP, "Updated 09:30") is False
    assert len(errors) == 1                                                              # logged once per control


def test_markup_label_of_a_non_string_clears_the_label():
    w = FakeWindow()
    Surface(w).markup_label(g.D_STAMP, None)
    assert w.getControl(g.D_STAMP).label == ""


TEX = Textures(white="/a/white.png", pill="/a/pill.png")
BLACK, WHITE = "FF000000", "FFFFFFFF"
BLUE = "#4FC3F7"
DARK = "#1565C0"
NOV_26 = T(2026, 11, 26, 10, 5, 33)                    # a Thursday; Nov 1 2026 is a Sunday


def cfg(**over):
    out = {"first_day": "mon", "week_numbers": False, "mark_alarm_days": True, "time_format": "24h"}
    out.update(over)
    return out


def body(now=NOV_26, cache=None, config=None, alarms=(), time_format="24h", key=()):
    return Body(now=now, cfg=config or cfg(), cache=cache or cache_of(), alarms=list(alarms), names=formats.ENGLISH,
                time_format=time_format, key=list(key))


def month(window=None, config=None):
    window = window or FakeWindow()
    view = MonthView(Surface(window))
    view.apply(TEX, config or cfg(), formats.ENGLISH)
    return view, window


def day(window=None):
    window = window or FakeWindow()
    view = DayView(Surface(window))
    view.apply(TEX, cfg(), formats.ENGLISH)
    return view, window


def idx(day_of_month):
    """Grid index of a day of November 2026, Monday first."""
    return 5 + day_of_month


# --- Surface ---------------------------------------------------------------------------------------------------

def test_a_pill_is_tinted_with_its_color_and_the_text_is_black_or_white():
    w = FakeWindow()
    s = Surface(w)
    assert s.pill(1, 2, "Hello", BLUE)
    assert w.pill(1, 2) == ("Hello", "FF4FC3F7", BLACK, True, None)
    assert s.pill(3, 4, "Dark", DARK)
    assert w.pill(3, 4)[1:3] == ("FF1565C0", WHITE)
    assert w.getControl(2).font == g.FONT_SMALL


def test_a_pill_with_a_rect_moves_both_controls_and_insets_the_label():
    w = FakeWindow()
    Surface(w).pill(1, 2, "x", BLUE, Rect(300, 400, 200, 26))
    assert w.pill(1, 2)[4] == (300, 400, 200, 26)
    assert (w.getControl(2).position, w.getControl(2).size) == ((300 + g.PAD_X, 400 - g.TEXT_NUDGE_Y), [200 - 2 * g.PAD_X, 26])


def test_pill_text_cannot_inject_label_markup():
    w = FakeWindow()
    Surface(w).pill(1, 2, "[COLOR red]hi[/COLOR] $INFO[System.Time]", BLUE)
    assert "[" not in w.getControl(2).label and "]" not in w.getControl(2).label


def test_a_failing_control_is_logged_once_and_reported(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    w = FakeWindow({1: ("setColorDiffuse",)})
    s = Surface(w)
    assert s.pill(1, 2, "x", BLUE) is False
    assert s.pill(1, 2, "x", BLUE) is False
    assert len(errors) == 1 and "Traceback" in str(errors[0])
    assert w.getControl(2).label == "x"                  # the label was still drawn


# --- month view ----------------------------------------------------------------------------------------------------

def test_month_apply_sets_textures_tints_and_hides_everything_until_the_first_rebuild():
    view, w = month()
    assert w.getControl(g.M_TODAY).image == "/a/pill.png" and w.getControl(g.M_TODAY).tint == g.HIGHLIGHT_TINT
    assert w.getControl(g.M_TODAY).visible is False
    for i in range(g.CELLS):
        box, mark = w.getControl(g.M_BOX_FIRST + i), w.getControl(g.M_MARK_FIRST + i)
        assert (box.image, box.tint, box.visible) == ("/a/pill.png", g.BOX_TINT, False)
        assert (mark.image, mark.tint, mark.visible) == ("/a/white.png", "FFFFB000", False)
        for slot in range(g.MONTH_CAP):
            n = i * g.MONTH_CAP + slot
            assert w.getControl(g.M_PILL_IMG_FIRST + n).image == "/a/pill.png"
            assert w.getControl(g.M_PILL_IMG_FIRST + n).visible is False and w.getControl(g.M_PILL_LBL_FIRST + n).visible is False
    for i in range(g.KEY_MAX):
        assert w.getControl(g.M_KEY_IMG_FIRST + i).visible is False


@pytest.mark.parametrize("first,expect", [("mon", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]),
                                          ("sun", ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]),
                                          ("sat", ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"])])
def test_month_apply_orders_the_weekday_names_by_first_day(first, expect):
    view, w = month(config=cfg(first_day=first))
    assert [w.getControl(g.M_WEEKDAY_FIRST + i).label for i in range(7)] == expect


def test_month_rebuild_with_an_empty_cache_draws_the_grid_and_no_pills():
    view, w = month()
    assert view.rebuild(body()) is True
    assert w.getControl(g.M_TITLE).label == "November 2026"
    nums = [w.getControl(g.M_NUM_FIRST + i).label for i in range(g.CELLS)]
    assert nums[6] == "1" and nums[35] == "30" and nums[:6] == [""] * 6 and nums[36:] == [""] * 6
    assert [w.getControl(g.M_BOX_FIRST + i).visible for i in range(g.CELLS)] == [6 <= i <= 35 for i in range(g.CELLS)]
    for i in range(g.CELLS):
        assert w.getControl(g.M_PLUS_FIRST + i).label == ""
        for slot in range(g.MONTH_CAP):
            assert month_pill(w, i, slot)[3] is False


def test_month_rebuild_places_the_highlight_on_todays_box():
    view, w = month()
    view.rebuild(body())
    box = grid.cell_rect(idx(26))
    today = w.getControl(g.M_TODAY)
    assert today.position == (box.left, box.top) and today.visible is True


def test_month_rebuild_marks_alarm_days_in_amber():
    view, w = month()
    view.rebuild(body(alarms=[make_alarm(days=[1], time="06:30")]))                  # Mondays: 2 9 16 23 30
    shown = {i - 5 for i in range(g.CELLS) if w.getControl(g.M_MARK_FIRST + i).visible}
    assert shown == {2, 9, 16, 23, 30}
    assert w.getControl(g.M_MARK_FIRST).tint == "FFFFB000"


def test_month_rebuild_without_mark_alarm_days_shows_no_marker():
    view, w = month()
    view.rebuild(body(config=cfg(mark_alarm_days=False), alarms=[make_alarm(days=[1])]))
    assert not any(w.getControl(g.M_MARK_FIRST + i).visible for i in range(g.CELLS))


def test_month_week_numbers_only_for_monday_first_and_only_for_used_rows():
    view, w = month()
    view.rebuild(body(config=cfg(week_numbers=True)))
    assert [(w.getControl(g.M_WEEK_FIRST + r).label, w.getControl(g.M_WEEK_FIRST + r).visible) for r in range(6)] == [
        (str(n), True) for n in (44, 45, 46, 47, 48, 49)]
    view, w = month(config=cfg(first_day="sun"))
    view.rebuild(body(config=cfg(week_numbers=True, first_day="sun")))
    assert not any(w.getControl(g.M_WEEK_FIRST + r).visible for r in range(6))
    view, w = month()
    view.rebuild(body(now=T(2027, 2, 10, 8), config=cfg(week_numbers=True)))             # four rows in February 2027
    assert [w.getControl(g.M_WEEK_FIRST + r).visible for r in range(6)] == [True] * 4 + [False] * 2


def test_month_pill_shows_the_start_time_and_title_in_the_calendars_color():
    view, w = month()
    cache = cache_of(event("Standup", "2026-11-26T09:30:00", "2026-11-26T09:45:00"))
    view.rebuild(body(cache=cache))
    assert month_pill(w, idx(26), 0)[:4] == ("09:30 Standup", "FF4FC3F7", BLACK, True)
    assert month_pill(w, idx(26), 1)[3] is False and month_pill(w, idx(26), 2)[3] is False
    assert w.getControl(g.M_PLUS_FIRST + idx(26)).label == ""
    assert month_pill(w, idx(25), 0)[3] is False                                       # other days stay empty


def test_month_pill_text_color_follows_the_calendar_color():
    view, w = month()
    view.rebuild(body(cache=cache_of(event("Light", "2026-11-26T09:00:00", "2026-11-26T10:00:00", BLUE),
                                     event("Dark", "2026-11-26T11:00:00", "2026-11-26T12:00:00", DARK))))
    assert month_pill(w, idx(26), 0)[1:3] == ("FF4FC3F7", BLACK)
    assert month_pill(w, idx(26), 1)[1:3] == ("FF1565C0", WHITE)


def test_an_all_day_pill_is_just_the_title_and_comes_first():
    view, w = month()
    cache = cache_of(event("Early", "2026-11-26T08:00:00", "2026-11-26T09:00:00"), all_day_event("Holiday", "2026-11-26"))
    view.rebuild(body(cache=cache))
    assert month_pill(w, idx(26), 0)[0] == "Holiday" and month_pill(w, idx(26), 1)[0] == "08:00 Early"


def test_month_day_with_more_events_than_the_cap_shows_three_pills_and_a_count():
    view, w = month()
    cache = cache_of(*[event("E%d" % i, "2026-11-26T%02d:00:00" % (8 + i), "2026-11-26T%02d:30:00" % (8 + i))
                       for i in range(5)])
    view.rebuild(body(cache=cache))
    assert [month_pill(w, idx(26), s)[0] for s in range(3)] == ["08:00 E0", "09:00 E1", "10:00 E2"]
    assert w.getControl(g.M_PLUS_FIRST + idx(26)).label == "+2"


def test_month_day_at_exactly_the_cap_has_no_count():
    view, w = month()
    cache = cache_of(*[event("E%d" % i, "2026-11-26T%02d:00:00" % (8 + i), "2026-11-26T%02d:30:00" % (8 + i))
                       for i in range(3)])
    view.rebuild(body(cache=cache))
    assert w.getControl(g.M_PLUS_FIRST + idx(26)).label == ""
    assert all(month_pill(w, idx(26), s)[3] for s in range(3))


def test_month_multi_day_event_is_a_pill_on_every_day():
    view, w = month()
    view.rebuild(body(cache=cache_of(all_day_event("Trip", "2026-11-10", days=3))))
    for d in (10, 11, 12):
        assert month_pill(w, idx(d), 0)[:2] == ("Trip", "FF4FC3F7")
    assert month_pill(w, idx(13), 0)[3] is False and month_pill(w, idx(9), 0)[3] is False


def test_month_pill_text_is_truncated_to_the_pill_width():
    view, w = month()
    view.rebuild(body(cache=cache_of(event("A" * 120, "2026-11-26T09:30:00", "2026-11-26T10:00:00"))))
    text = month_pill(w, idx(26), 0)[0]
    limit = (g.CELL_WIDTH - 2 * g.PILL_INSET_X - 2 * g.PAD_X) // g.CHAR_PX
    assert len(text) == limit and text.startswith("09:30 AAA") and text.endswith("…")


def test_month_pill_markup_in_a_title_is_neutralised():
    view, w = month()
    view.rebuild(body(cache=cache_of(event("[B]Bold[/B]", "2026-11-26T09:30:00", "2026-11-26T10:00:00"))))
    assert month_pill(w, idx(26), 0)[0] == "09:30 (B)Bold(/B)"


def test_month_pill_time_in_12_hour_format():
    view, w = month()
    view.rebuild(body(cache=cache_of(event("Lunch", "2026-11-26T13:15:00", "2026-11-26T14:00:00")), time_format="12h"))
    assert month_pill(w, idx(26), 0)[0] == "1:15pm Lunch"


def test_month_rebuild_redraws_and_hides_pills_that_are_gone():
    view, w = month()
    view.rebuild(body(cache=cache_of(event("Standup", "2026-11-26T09:30:00", "2026-11-26T10:00:00"))))
    view.rebuild(body(cache=cache_of()))
    assert month_pill(w, idx(26), 0)[3] is False


def test_the_month_pool_has_one_pill_per_cap_slot_and_cell():
    assert g.MONTH_CAP * g.CELLS <= 210 and g.M_PILL_IMG_FIRST + 210 <= g.M_PILL_LBL_FIRST


def test_month_color_key_shows_each_calendar_in_a_pill_of_its_color():
    view, w = month()
    view.rebuild(body(key=[("Work", BLUE), ("Family", DARK)]))
    first, second = (w.pill(g.M_KEY_IMG_FIRST + i, g.M_KEY_LBL_FIRST + i) for i in range(2))
    assert first[:4] == ("Work", "FF4FC3F7", BLACK, True) and second[:4] == ("Family", "FF1565C0", WHITE, True)
    assert first[4][1] == g.KEY_TOP and first[4][3] == g.KEY_HEIGHT and second[4][0] > first[4][0] + first[4][2]
    assert w.pill(g.M_KEY_IMG_FIRST + 2, g.M_KEY_LBL_FIRST + 2)[3] is False


def test_month_color_key_is_hidden_without_entries():
    view, w = month()
    view.rebuild(body(key=[("Work", BLUE), ("Family", DARK)]))
    view.rebuild(body(key=[]))
    assert not any(w.getControl(g.M_KEY_IMG_FIRST + i).visible for i in range(g.KEY_MAX))


def test_month_key_is_the_data_the_body_depends_on():
    view, _ = month()
    assert view.key(NOV_26, cfg(), []) == view.key(T(2026, 11, 26, 22, 0), cfg(), [])           # not the time of day
    assert view.key(NOV_26, cfg(), []) != view.key(T(2026, 11, 27, 0, 0), cfg(), [])             # the date
    assert view.key(NOV_26, cfg(), []) != view.key(NOV_26, cfg(first_day="sun"), [])
    assert view.key(NOV_26, cfg(), []) != view.key(NOV_26, cfg(week_numbers=True), [])
    assert view.key(NOV_26, cfg(), []) != view.key(NOV_26, cfg(), [make_alarm()])


# --- day view ------------------------------------------------------------------------------------------------------

def test_day_apply_places_the_now_line_and_hides_every_pool():
    view, w = day()
    now = w.getControl(g.D_NOW)
    assert (now.image, now.tint) == ("/a/white.png", g.NOW_TINT)
    assert now.position == (g.LINE_LEFT, g.TL_TOP + g.WINDOW_BEFORE - g.NOW_HEIGHT // 2)
    for i in range(g.DAY_POOL):
        assert day_pill(w, i)[3] is False
    for i in range(g.HOUR_LABELS):
        assert w.getControl(g.D_LINE_FIRST + i).visible is False and w.getControl(g.D_HOUR_FIRST + i).visible is False
    assert w.getControl(g.D_LINE_FIRST).tint == g.LINE_TINT


def test_day_hour_lines_and_labels_follow_the_window():
    view, w = day()
    assert view.rebuild(body()) is True                                                 # window 09:05 .. 21:05
    labels = [w.getControl(g.D_HOUR_FIRST + i).label for i in range(g.HOUR_LABELS)]
    assert labels == ["%02d:00" % h for h in range(10, 22)]
    assert w.getControl(g.D_LINE_FIRST).position == (g.LINE_LEFT, g.TL_TOP + 55)
    assert w.getControl(g.D_HOUR_FIRST).position == (g.HOUR_LABEL_LEFT, g.TL_TOP + 55 - g.LINE_H // 2)
    assert w.getControl(g.D_LINE_FIRST + 11).position[1] == g.TL_TOP + 715
    assert all(w.getControl(g.D_LINE_FIRST + i).visible and w.getControl(g.D_HOUR_FIRST + i).visible
               for i in range(g.HOUR_LABELS))


def test_day_hour_labels_in_12_hour_format():
    view, w = day()
    view.rebuild(body(time_format="12h"))
    assert w.getControl(g.D_HOUR_FIRST).label == "10am" and w.getControl(g.D_HOUR_FIRST + 2).label == "12pm"
    assert w.getControl(g.D_HOUR_FIRST + 11).label == "9pm"


def test_day_lines_slide_up_one_pixel_a_minute():
    view, w = day()
    view.rebuild(body(now=T(2026, 11, 26, 10, 5, 33)))
    first = w.getControl(g.D_LINE_FIRST).position[1]
    view.rebuild(body(now=T(2026, 11, 26, 10, 6, 2)))
    assert w.getControl(g.D_LINE_FIRST).position[1] == first - 1


def test_day_a_timed_event_is_a_pill_at_its_start_with_a_height_for_its_duration():
    view, w = day()
    cache = cache_of(event("Meeting", "2026-11-26T11:00:00", "2026-11-26T12:30:00", DARK))
    view.rebuild(body(cache=cache))                                                     # window starts 09:05
    label, tint, text_color, visible, rect = day_pill(w, 0)
    assert (label, tint, text_color, visible) == ("11:00 Meeting", "FF1565C0", WHITE, True)
    assert rect == (g.PILLS_LEFT, g.TL_TOP + 115 + 1, g.PILLS_WIDTH, 90 - 2)
    assert w.getControl(g.D_PILL_LBL_FIRST).position == (g.PILLS_LEFT + g.PAD_X, g.TL_TOP + 116 - g.TEXT_NUDGE_Y)
    assert w.getControl(g.D_PILL_LBL_FIRST).size == [g.PILLS_WIDTH - 2 * g.PAD_X, 88]
    assert day_pill(w, 1)[3] is False


def test_day_a_short_event_gets_the_minimum_height():
    view, w = day()
    view.rebuild(body(cache=cache_of(event("Quick", "2026-11-26T11:00:00", "2026-11-26T11:05:00"))))
    assert day_pill(w, 0)[4][3] == g.PILL_MIN_H


def test_day_overlapping_events_sit_side_by_side():
    view, w = day()
    cache = cache_of(event("A", "2026-11-26T11:00:00", "2026-11-26T12:00:00"),
                     event("B", "2026-11-26T11:30:00", "2026-11-26T12:30:00", DARK))
    view.rebuild(body(cache=cache))
    a, b = day_pill(w, 0)[4], day_pill(w, 1)[4]
    assert a[2] == b[2] == (g.PILLS_WIDTH - g.COLUMN_GAP) // 2
    assert b[0] == a[0] + a[2] + g.COLUMN_GAP and b[1] > a[1]


def test_day_a_fourth_overlapping_event_becomes_a_count_at_its_hour():
    view, w = day()
    cache = cache_of(*[event("E%d" % i, "2026-11-26T11:%02d:00" % (i * 5), "2026-11-26T13:00:00") for i in range(4)])
    view.rebuild(body(cache=cache))
    assert [day_pill(w, i)[3] for i in range(4)] == [True, True, True, False]
    more = w.getControl(g.D_MORE_FIRST)
    assert more.label == "+1" and more.position == (g.PILLS_RIGHT, g.TL_TOP + 115)
    assert w.getControl(g.D_MORE_FIRST + 1).label == ""


def test_day_events_outside_the_window_are_not_drawn():
    view, w = day()
    view.rebuild(body(cache=cache_of(event("Past", "2026-11-26T06:00:00", "2026-11-26T07:00:00"),
                                     event("Tonight", "2026-11-26T22:00:00", "2026-11-26T23:00:00"))))
    assert not any(day_pill(w, i)[3] for i in range(g.DAY_POOL))


def test_day_the_window_shows_events_after_midnight():
    view, w = day()
    cache = cache_of(event("Early flight", "2026-11-27T01:00:00", "2026-11-27T02:00:00"))
    view.rebuild(body(now=T(2026, 11, 26, 22, 0), cache=cache))                         # window 21:00 .. 09:00
    assert day_pill(w, 0)[0] == "01:00 Early flight"
    assert day_pill(w, 0)[4][1] == g.TL_TOP + 240 + 1


def test_day_the_all_day_row_holds_small_pills_of_todays_all_day_events():
    view, w = day()
    cache = cache_of(all_day_event("Holiday", "2026-11-26"), all_day_event("Trip", "2026-11-25", days=3, color=DARK),
                     all_day_event("Tomorrow", "2026-11-27"))
    view.rebuild(body(cache=cache))
    first = w.pill(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST)
    second = w.pill(g.D_ALLDAY_IMG_FIRST + 1, g.D_ALLDAY_LBL_FIRST + 1)
    assert first[:4] == ("Trip", "FF1565C0", WHITE, True)                                # started first
    assert second[:4] == ("Holiday", "FF4FC3F7", BLACK, True)
    assert first[4][:2] == (g.ALLDAY_LEFT, g.ALLDAY_TOP) and first[4][3] == g.ALLDAY_HEIGHT
    assert second[4][0] == first[4][0] + first[4][2] + g.ROW_GAP
    assert w.pill(g.D_ALLDAY_IMG_FIRST + 2, g.D_ALLDAY_LBL_FIRST + 2)[3] is False
    assert w.getControl(g.D_ALLDAY_MORE).label == ""


def test_day_too_many_all_day_events_give_a_count_after_the_last_pill():
    view, w = day()
    cache = cache_of(*[all_day_event("All day event number %02d" % i, "2026-11-26") for i in range(12)])
    view.rebuild(body(cache=cache))
    shown = [w.pill(g.D_ALLDAY_IMG_FIRST + i, g.D_ALLDAY_LBL_FIRST + i) for i in range(g.ALLDAY_MAX)]
    visible = [p for p in shown if p[3]]
    assert 0 < len(visible) < 12
    more = w.getControl(g.D_ALLDAY_MORE)
    assert more.label == "+%d" % (12 - len(visible))
    last = visible[-1][4]
    assert more.position == (last[0] + last[2] + g.ROW_GAP, g.ALLDAY_TOP)
    assert more.position[0] + g.ALLDAY_MORE_WIDTH <= g.SAFE_RIGHT


def test_day_timed_events_are_not_in_the_all_day_row():
    view, w = day()
    view.rebuild(body(cache=cache_of(event("Meeting", "2026-11-26T11:00:00", "2026-11-26T12:00:00"))))
    assert w.pill(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST)[3] is False


def test_day_the_all_day_row_rolls_to_the_next_date_at_midnight():
    view, w = day()
    cache = cache_of(all_day_event("Today", "2026-11-26"), all_day_event("Tomorrow", "2026-11-27"))
    view.rebuild(body(now=T(2026, 11, 26, 23, 59, 30), cache=cache))
    assert w.pill(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST)[0] == "Today"
    view.rebuild(body(now=T(2026, 11, 27, 0, 0, 5), cache=cache))
    assert w.pill(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST)[0] == "Tomorrow"
    assert w.pill(g.D_ALLDAY_IMG_FIRST + 1, g.D_ALLDAY_LBL_FIRST + 1)[3] is False


def test_day_markup_in_titles_is_neutralised():
    view, w = day()
    view.rebuild(body(cache=cache_of(event("[B]x[/B]", "2026-11-26T11:00:00", "2026-11-26T12:00:00"),
                                     all_day_event("[COLOR red]y", "2026-11-26"))))
    assert day_pill(w, 0)[0] == "11:00 (B)x(/B)"
    assert w.pill(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST)[0] == "(COLOR red)y"


def test_day_with_an_empty_cache_draws_the_lines_and_no_pills():
    view, w = day()
    assert view.rebuild(body()) is True
    assert not any(day_pill(w, i)[3] for i in range(g.DAY_POOL))
    assert not any(w.getControl(g.D_ALLDAY_IMG_FIRST + i).visible for i in range(g.ALLDAY_MAX))
    assert all(w.getControl(g.D_MORE_FIRST + i).label == "" for i in range(g.MORE_LABELS))
    assert w.getControl(g.D_LINE_FIRST).visible is True


def test_day_pills_that_are_gone_are_hidden_again():
    view, w = day()
    view.rebuild(body(cache=cache_of(event("A", "2026-11-26T11:00:00", "2026-11-26T12:00:00"))))
    view.rebuild(body())
    assert day_pill(w, 0)[3] is False


def test_day_the_pool_is_bounded_and_the_rest_is_counted():
    view, w = day()
    cache = cache_of(*[event("E%d" % i, "2026-11-26T%02d:%02d:00" % (9 + i // 3, 20 * (i % 3)),
                             "2026-11-26T%02d:%02d:00" % (9 + i // 3, 20 * (i % 3) + 15)) for i in range(36)])
    view.rebuild(body(cache=cache))
    assert all(day_pill(w, i)[3] for i in range(g.DAY_POOL))
    drawn = [c for c in w.controls if g.D_PILL_IMG_FIRST <= c < g.D_PILL_LBL_FIRST]
    assert max(drawn) == g.D_PILL_IMG_FIRST + g.DAY_POOL - 1
    counts = [w.getControl(g.D_MORE_FIRST + i).label for i in range(g.MORE_LABELS)]
    assert sum(int(c[1:]) for c in counts if c) == 36 - g.DAY_POOL


def test_day_color_key():
    view, w = day()
    view.rebuild(body(key=[("Work", BLUE), ("Family", DARK)]))
    assert w.pill(g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST)[:4] == ("Work", "FF4FC3F7", BLACK, True)
    assert w.pill(g.D_KEY_IMG_FIRST + 1, g.D_KEY_LBL_FIRST + 1)[:4] == ("Family", "FF1565C0", WHITE, True)
    view.rebuild(body())
    assert not any(w.getControl(g.D_KEY_IMG_FIRST + i).visible for i in range(g.KEY_MAX))


def test_day_key_changes_once_a_minute_and_at_midnight():
    view, _ = day()
    same = view.key(T(2026, 11, 26, 10, 5, 1), cfg(), [])
    assert view.key(T(2026, 11, 26, 10, 5, 59), cfg(), []) == same
    assert view.key(T(2026, 11, 26, 10, 6, 0), cfg(), []) != same
    assert view.key(T(2026, 11, 26, 23, 59, 59), cfg(), []) != view.key(T(2026, 11, 27, 0, 0, 0), cfg(), [])


def test_day_a_failing_control_does_not_stop_the_others(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    w = FakeWindow({g.D_HOUR_FIRST + 3: ("setLabel",), g.D_PILL_IMG_FIRST: ("setPosition",)})
    view, _ = day(w)
    cache = cache_of(event("A", "2026-11-26T11:00:00", "2026-11-26T12:00:00"), event("B", "2026-11-26T13:00:00", "2026-11-26T14:00:00"))
    assert view.rebuild(body(cache=cache)) is False                                    # the caller retries on the next tick
    assert errors
    assert w.getControl(g.D_HOUR_FIRST + 4).label == "14:00"                          # the next label was drawn
    assert day_pill(w, 1)[0] == "13:00 B"


# --- dim-aware text under the AOD overlay ------------------------------------------------------------------------------

PINK = "#F06292"


def test_a_surface_chooses_the_text_color_as_seen_under_its_dim_level():
    w = FakeWindow()
    Surface(w).pill(1, 2, "x", PINK)
    assert w.pill(1, 2)[2] == BLACK                                              # no dim: black on pink
    dimmed = Surface(w, 0.6)
    dimmed.pill(3, 4, "x", PINK)
    assert w.pill(3, 4)[2] == WHITE and w.pill(3, 4)[1] == "FFF06292"            # the fill is untouched, the text flips
    dimmed.pill(5, 6, "x", BLUE)
    assert w.pill(5, 6)[2] == BLACK


def test_the_dim_level_of_a_surface_can_be_changed_and_is_clamped():
    w = FakeWindow()
    s = Surface(w)
    s.dim_level = lay.clamp_dim(0.6)
    s.pill(1, 2, "x", PINK)
    assert w.pill(1, 2)[2] == WHITE
    assert Surface(w, 9).dim_level == 1.0 and Surface(w, "dark").dim_level == 0.0


# --- day view: half-hour lines -------------------------------------------------------------------------------------------------

def test_day_apply_prepares_the_half_hour_lines_fainter_than_the_hour_lines():
    view, w = day()
    for i in range(g.HALF_LINES):
        line = w.getControl(g.D_HALF_FIRST + i)
        assert (line.image, line.tint, line.visible) == ("/a/white.png", g.HALF_LINE_TINT, False)
    assert g.HALF_LINE_TINT != g.LINE_TINT


def test_day_half_hour_lines_sit_at_30_minutes_between_the_hour_lines():
    view, w = day()
    view.rebuild(body())                                                                 # window 09:05 .. 21:05
    ys = [w.getControl(g.D_HALF_FIRST + i).position[1] for i in range(g.HALF_LINES)]
    assert ys == [g.TL_TOP + 25 + 60 * i for i in range(12)]                             # 09:30, 10:30 ... 20:30
    hours = [w.getControl(g.D_LINE_FIRST + i).position[1] for i in range(g.HOUR_LABELS)]
    assert hours[0] == g.TL_TOP + 55 and all(a < b < c for a, b, c in zip(ys, hours, ys[1:] + [10 ** 6]))
    assert all(w.getControl(g.D_HALF_FIRST + i).visible for i in range(g.HALF_LINES))
    assert w.getControl(g.D_HALF_FIRST).position[0] == g.LINE_LEFT


def test_day_half_hour_lines_slide_with_the_window():
    view, w = day()
    view.rebuild(body(now=T(2026, 11, 26, 10, 5, 33)))
    first = w.getControl(g.D_HALF_FIRST).position[1]
    view.rebuild(body(now=T(2026, 11, 26, 10, 6, 2)))
    assert w.getControl(g.D_HALF_FIRST).position[1] == first - 1


def test_day_half_hour_lines_when_the_window_starts_on_the_half():
    view, w = day()
    view.rebuild(body(now=T(2026, 11, 26, 10, 30, 0)))                                 # window 09:30 .. 21:30
    ys = [w.getControl(g.D_HALF_FIRST + i).position[1] for i in range(g.HALF_LINES)]
    assert ys == [g.TL_TOP + 60 * i for i in range(12)]                                  # 09:30 on the very top edge
    assert all(w.getControl(g.D_HALF_FIRST + i).visible for i in range(g.HALF_LINES))


def test_day_half_hour_lines_fill_the_pool_from_the_start_for_every_minute():
    view, w = day()
    for minute in range(0, 60, 7):
        view.rebuild(body(now=T(2026, 11, 26, 10, minute, 0)))
        shown = [i for i in range(g.HALF_LINES) if w.getControl(g.D_HALF_FIRST + i).visible]
        assert shown == list(range(len(shown))) and len(shown) <= g.HALF_LINES


# --- week view ----------------------------------------------------------------------------------------------------------

def week(window=None, config=None, dim=0.0):
    window = window or FakeWindow()
    view = WeekView(Surface(window, dim))
    view.apply(TEX, config or cfg(), formats.ENGLISH)
    return view, window


THU = 3                                                                                  # NOV_26 is day 3 of Mon 23 .. Sun 29


def thu(title, start, end, color=BLUE):
    return event(title, "2026-11-26T%s:00" % start, "2026-11-26T%s:00" % end, color)


def shown_pills(w, day_index):
    out = []
    for slot in range(g.WEEK_DAY_POOL):
        pill = week_pill(w, day_index, slot)
        if pill[3]:
            out.append(pill)
    return out


def more_labels(w, day_index):
    return [w.getControl(g.W_MORE_FIRST + day_index * g.WEEK_MORE_PER_DAY + j).label for j in range(g.WEEK_MORE_PER_DAY)]


def test_week_apply_sets_textures_and_tints_and_hides_everything_until_the_first_rebuild():
    view, w = week()
    assert (w.getControl(g.W_TODAY).image, w.getControl(g.W_TODAY).tint, w.getControl(g.W_TODAY).visible) == (
        "/a/pill.png", g.HIGHLIGHT_TINT, False)
    assert (w.getControl(g.W_NOW).image, w.getControl(g.W_NOW).tint, w.getControl(g.W_NOW).visible) == (
        "/a/white.png", g.NOW_TINT, False)
    for i in range(g.WEEK_HOUR_MARKS):
        line = w.getControl(g.W_LINE_FIRST + i)
        assert (line.image, line.tint, line.visible) == ("/a/white.png", g.LINE_TINT, False)
        assert w.getControl(g.W_HOUR_FIRST + i).visible is False
    for i in range(g.WEEK_HALF_MARKS):
        half = w.getControl(g.W_HALF_FIRST + i)
        assert (half.image, half.tint, half.visible) == ("/a/white.png", g.HALF_LINE_TINT, False)
    for i in range(g.WEEK_DAYS):
        mark = w.getControl(g.W_MARK_FIRST + i)
        assert (mark.image, mark.tint, mark.visible) == ("/a/white.png", "FFFFB000", False)
        assert w.pill(g.W_ALLDAY_IMG_FIRST + i, g.W_ALLDAY_LBL_FIRST + i)[3] is False
        assert w.getControl(g.W_ALLDAY_MORE_FIRST + i).label == ""
        assert [week_pill(w, i, s)[3] for s in range(g.WEEK_DAY_POOL)] == [False] * g.WEEK_DAY_POOL
        assert more_labels(w, i) == [""] * g.WEEK_MORE_PER_DAY
    assert w.getControl(g.W_PILL_IMG_FIRST).image == "/a/pill.png"
    for i in range(g.KEY_MAX):
        assert w.getControl(g.W_KEY_IMG_FIRST + i).visible is False


def test_week_rebuild_with_an_empty_cache_draws_the_frame_and_no_pills():
    view, w = week()
    assert view.rebuild(body()) is True
    assert [w.getControl(g.W_HEAD_FIRST + i).label for i in range(7)] == [
        "Mon 23", "Tue 24", "Wed 25", "Thu 26", "Fri 27", "Sat 28", "Sun 29"]
    today = w.getControl(g.W_TODAY)
    assert today.visible is True and today.position == (lay.week_column_left(THU) + g.WEEK_COL_INSET, g.WEEK_HEAD_TOP)
    assert today.size == [g.WEEK_COL_W - 2 * g.WEEK_COL_INSET, g.WEEK_GRID_BOTTOM - g.WEEK_HEAD_TOP]
    assert all(not shown_pills(w, i) for i in range(7))
    assert all(w.pill(g.W_ALLDAY_IMG_FIRST + i, g.W_ALLDAY_LBL_FIRST + i)[3] is False for i in range(7))
    assert not any(w.getControl(g.W_MARK_FIRST + i).visible for i in range(7))


def test_week_with_no_timed_events_shows_08_to_18_with_hour_and_half_hour_lines():
    view, w = week()
    view.rebuild(body())
    labels = [w.getControl(g.W_HOUR_FIRST + i).label for i in range(g.WEEK_HOUR_MARKS) if w.getControl(g.W_HOUR_FIRST + i).visible]
    assert labels == ["%02d:00" % h for h in range(8, 19)]
    ys = [w.getControl(g.W_LINE_FIRST + i).position[1] for i in range(11)]
    assert ys[0] == g.WEEK_GRID_TOP and ys[-1] == g.WEEK_GRID_BOTTOM and ys == sorted(ys)
    assert [w.getControl(g.W_LINE_FIRST + i).visible for i in range(g.WEEK_HOUR_MARKS)] == [True] * 11 + [False] * 14
    assert w.getControl(g.W_LINE_FIRST).position[0] == g.WEEK_GRID_LEFT
    halves = [i for i in range(g.WEEK_HALF_MARKS) if w.getControl(g.W_HALF_FIRST + i).visible]
    assert halves == list(range(10))                                                     # 08:30 .. 17:30
    hy = [w.getControl(g.W_HALF_FIRST + i).position[1] for i in halves]
    assert all(a < b < c for a, b, c in zip(ys, hy, ys[1:]))                             # each half line between two hours
    assert hy[0] == lay.week_line_y(30, 480, 1080)
    first_label = w.getControl(g.W_HOUR_FIRST)
    assert first_label.position == (g.HOUR_LABEL_LEFT, g.WEEK_GRID_TOP - g.LINE_H // 2)


def test_week_the_last_hour_label_stays_above_the_color_key():
    view, w = week()
    view.rebuild(body())
    last = w.getControl(g.W_HOUR_FIRST + 10)
    assert last.position[1] + g.LINE_H <= g.KEY_TOP


def test_week_hour_labels_in_12_hour_format():
    view, w = week()
    view.rebuild(body(time_format="12h"))
    assert [w.getControl(g.W_HOUR_FIRST + i).label for i in (0, 4, 5, 10)] == ["8am", "12pm", "1pm", "6pm"]


def test_week_the_range_follows_the_weeks_timed_events():
    view, w = week()
    cache = cache_of(event("Early", "2026-11-23T07:15:00", "2026-11-23T09:00:00"),
                     event("Late", "2026-11-27T19:10:00", "2026-11-27T20:20:00"))
    view.rebuild(body(cache=cache))                                                      # 07:00 .. 20:30 (13.5 h)
    shown = [w.getControl(g.W_HOUR_FIRST + i).label for i in range(g.WEEK_HOUR_MARKS) if w.getControl(g.W_HOUR_FIRST + i).visible]
    assert shown == ["%02d:00" % h for h in range(7, 21)]
    assert sum(1 for i in range(g.WEEK_HALF_MARKS) if w.getControl(g.W_HALF_FIRST + i).visible) == 14
    assert w.getControl(g.W_LINE_FIRST).position[1] == g.WEEK_GRID_TOP


def test_week_a_24_hour_range_uses_every_line_in_the_pool():
    view, w = week()
    cache = cache_of(event("All day long", "2026-11-24T00:00:00", "2026-11-24T23:59:00"))
    view.rebuild(body(cache=cache))
    assert all(w.getControl(g.W_LINE_FIRST + i).visible for i in range(g.WEEK_HOUR_MARKS))
    assert all(w.getControl(g.W_HALF_FIRST + i).visible for i in range(g.WEEK_HALF_MARKS))
    assert w.getControl(g.W_HOUR_FIRST + 24).label == "00:00"
    assert w.getControl(g.W_LINE_FIRST + 24).position[1] == g.WEEK_GRID_BOTTOM
    assert w.getControl(g.W_LINE_FIRST + 24).position[1] + 1 < g.KEY_TOP


def test_week_follows_first_day():
    view, w = week(config=cfg(first_day="sun"))
    view.rebuild(body(config=cfg(first_day="sun")))
    assert [w.getControl(g.W_HEAD_FIRST + i).label for i in range(7)] == [
        "Sun 22", "Mon 23", "Tue 24", "Wed 25", "Thu 26", "Fri 27", "Sat 28"]
    assert w.getControl(g.W_TODAY).position[0] == lay.week_column_left(4) + g.WEEK_COL_INSET
    view, w = week(config=cfg(first_day="sat"))
    view.rebuild(body(config=cfg(first_day="sat")))
    assert w.getControl(g.W_HEAD_FIRST).label == "Sat 21"
    assert w.getControl(g.W_TODAY).position[0] == lay.week_column_left(5) + g.WEEK_COL_INSET


def test_week_rolls_to_the_next_week_when_the_week_ends():
    view, w = week()
    view.rebuild(body(now=T(2026, 11, 29, 23, 59, 59)))
    assert w.getControl(g.W_HEAD_FIRST).label == "Mon 23" and w.getControl(g.W_TODAY).position[0] == lay.week_column_left(6) + 2
    view.rebuild(body(now=T(2026, 11, 30, 0, 0, 0)))
    assert [w.getControl(g.W_HEAD_FIRST + i).label for i in (0, 1, 6)] == ["Mon 30", "Tue 1", "Sun 6"]
    assert w.getControl(g.W_TODAY).position[0] == lay.week_column_left(0) + 2


def test_week_marks_the_days_an_enabled_alarm_fires_in_amber():
    view, w = week()
    view.rebuild(body(alarms=[make_alarm(days=[1]), make_alarm(days=[3], enabled=False), make_alarm(days=[5])]))
    assert [w.getControl(g.W_MARK_FIRST + i).visible for i in range(7)] == [True, False, False, False, True, False, False]
    assert w.getControl(g.W_MARK_FIRST).tint == "FFFFB000"


def test_week_marks_alarm_days_across_a_month_boundary():
    view, w = week()
    view.rebuild(body(now=T(2026, 12, 2, 10, 0), alarms=[make_alarm(days=[1, 2])]))            # Nov 30 .. Dec 6
    assert [w.getControl(g.W_MARK_FIRST + i).visible for i in range(7)] == [True, True, False, False, False, False, False]


def test_week_without_mark_alarm_days_shows_no_marker():
    view, w = week()
    view.rebuild(body(config=cfg(mark_alarm_days=False), alarms=[make_alarm(days=[1])]))
    assert not any(w.getControl(g.W_MARK_FIRST + i).visible for i in range(7))


def test_week_a_timed_event_is_a_pill_in_its_day_column_at_its_start():
    view, w = week()
    view.rebuild(body(cache=cache_of(thu("Meeting", "11:00", "12:30", DARK))))              # range 07:30 .. 15:30
    label, tint, text_color, visible, rect = week_pill(w, THU, 0)
    assert (label, tint, text_color, visible) == ("11:00 Meeting", "FF1565C0", WHITE, True)
    lo, hi = 450, 930
    scale = lay.week_scale(lo, hi)
    assert rect == (lay.week_area(THU)[0], g.WEEK_GRID_TOP + int(round((660 - lo) * scale)) + 1, lay.week_area(THU)[1],
                    int(round(90 * scale)) - 2)
    assert w.getControl(g.W_PILL_LBL_FIRST + THU * g.WEEK_DAY_POOL).position == (rect[0] + g.PAD_X, rect[1] - g.TEXT_NUDGE_Y)
    assert not any(shown_pills(w, i) for i in range(7) if i != THU)
    assert more_labels(w, THU) == [""] * g.WEEK_MORE_PER_DAY


def test_week_two_overlapping_events_sit_side_by_side_and_show_just_the_time():
    view, w = week()
    cache = cache_of(thu("Alpha", "10:00", "11:00"), thu("Beta", "10:30", "11:30"))
    view.rebuild(body(cache=cache))
    first, second = week_pill(w, THU, 0), week_pill(w, THU, 1)
    assert first[0] == "10:00" and second[0] == "10:30"                                  # a title would not fit in 97 px
    assert first[4][2] == second[4][2] == (g.WEEK_COL_W - 2 * g.WEEK_COL_INSET - g.COLUMN_GAP) // 2
    assert second[4][0] == first[4][0] + first[4][2] + g.COLUMN_GAP
    assert second[4][0] + second[4][2] == lay.week_area(THU)[0] + lay.week_area(THU)[1]


def test_week_a_pill_alone_in_its_column_has_room_for_the_title_and_12_hour_times():
    view, w = week()
    view.rebuild(body(cache=cache_of(thu("Dentist appointment", "14:30", "15:30")), time_format="12h"))
    assert week_pill(w, THU, 0)[0] == "2:30pm Dentist app…"                              # 19 characters fit 214 px


def test_week_a_third_overlapping_event_becomes_a_count_and_the_pills_make_room_for_it():
    view, w = week()
    cache = cache_of(thu("A", "10:00", "11:00"), thu("B", "10:30", "11:30"), thu("C", "10:40", "11:10"))
    view.rebuild(body(cache=cache))
    pills = shown_pills(w, THU)
    assert len(pills) == 2
    assert pills[0][4][2] == (g.WEEK_COL_W - 2 * g.WEEK_COL_INSET - g.WEEK_MORE_W - g.COLUMN_GAP) // 2
    assert more_labels(w, THU)[0] == "+1" and more_labels(w, THU)[1:] == [""] * 3
    strip = w.getControl(g.W_MORE_FIRST + THU * g.WEEK_MORE_PER_DAY)
    assert strip.position[0] >= pills[1][4][0] + pills[1][4][2]
    assert strip.position[0] + 40 <= lay.week_column_left(THU + 1)
    assert all(not any(more_labels(w, i)) for i in range(7) if i != THU)


def test_week_the_pool_per_day_is_bounded_and_the_rest_is_counted():
    view, w = week()
    cache = cache_of(*[thu("E%d" % i, "%02d:00" % (8 + i), "%02d:20" % (8 + i)) for i in range(10)])
    view.rebuild(body(cache=cache))
    assert len(shown_pills(w, THU)) == g.WEEK_DAY_POOL
    assert sum(int(t[1:]) for t in more_labels(w, THU) if t) == 2


def test_week_an_event_over_midnight_is_clipped_to_each_day():
    view, w = week()
    cache = cache_of(event("Night", "2026-11-25T22:00:00", "2026-11-26T02:00:00"))
    view.rebuild(body(cache=cache))                                                      # 00:00 - 24:00 range
    wed, thu_pill = shown_pills(w, 2)[0], shown_pills(w, THU)[0]
    assert wed[0] == thu_pill[0] == "22:00 Night"
    assert wed[4][1] + wed[4][3] <= g.WEEK_GRID_BOTTOM and thu_pill[4][1] >= g.WEEK_GRID_TOP
    assert wed[4][1] > g.WEEK_GRID_TOP + 600 and thu_pill[4][1] < g.WEEK_GRID_TOP + 20            # Wed at the bottom, Thu at the top
    assert min(wed[4][3], thu_pill[4][3]) >= g.PILL_MIN_H


def test_week_a_short_event_gets_the_minimum_height_even_on_a_24_hour_range():
    view, w = week()
    cache = cache_of(event("Long", "2026-11-24T00:00:00", "2026-11-24T23:59:00"), thu("Quick", "10:00", "10:05"))
    view.rebuild(body(cache=cache))
    assert week_pill(w, THU, 0)[4][3] >= g.PILL_MIN_H


def test_week_all_day_events_are_one_pill_per_day_with_a_count_for_more():
    view, w = week()
    cache = cache_of(all_day_event("Holiday", "2026-11-27"), all_day_event("Other", "2026-11-27"),
                     all_day_event("Trip", "2026-11-24", days=3, color=DARK))
    view.rebuild(body(cache=cache))
    pills = [w.pill(g.W_ALLDAY_IMG_FIRST + i, g.W_ALLDAY_LBL_FIRST + i) for i in range(7)]
    assert [p[3] for p in pills] == [False, True, True, True, True, False, False]
    assert [p[0] for p in pills if p[3]] == ["Trip", "Trip", "Trip", "Holiday"]
    assert pills[1][1:3] == ("FF1565C0", WHITE)
    more = [w.getControl(g.W_ALLDAY_MORE_FIRST + i).label for i in range(7)]
    assert more == ["", "", "", "", "+1", "", ""]
    strip = w.getControl(g.W_ALLDAY_MORE_FIRST + 4)
    assert strip.position == (lay.week_all_day_more_rect(4).left, g.WEEK_ALLDAY_TOP)
    assert pills[4][4][0] + pills[4][4][2] == strip.position[0]                          # the pill leaves room for the count
    assert pills[1][4][2] == g.WEEK_COL_W - 2 * g.WEEK_COL_INSET


def test_week_the_now_line_is_in_todays_column_and_moves_once_a_minute():
    view, w = week()
    view.rebuild(body(now=T(2026, 11, 26, 10, 7, 40)))
    now = w.getControl(g.W_NOW)
    assert now.visible is True and now.position == (lay.week_column_left(THU), 329)
    assert now.size == [g.WEEK_COL_W, g.NOW_HEIGHT]
    view.rebuild(body(now=T(2026, 11, 26, 10, 8, 2)))
    assert w.getControl(g.W_NOW).position[1] > 329


def test_week_the_now_line_hides_when_now_is_outside_the_visible_range():
    view, w = week()
    view.rebuild(body(now=T(2026, 11, 26, 10, 0)))
    assert w.getControl(g.W_NOW).visible is True
    view.rebuild(body(now=T(2026, 11, 26, 22, 30)))                                      # the range is 08:00 - 18:00
    assert w.getControl(g.W_NOW).visible is False
    view.rebuild(body(now=T(2026, 11, 26, 6, 0)))
    assert w.getControl(g.W_NOW).visible is False


def test_week_the_now_line_follows_a_fitted_range():
    view, w = week()
    cache = cache_of(event("Early", "2026-11-23T06:00:00", "2026-11-23T07:00:00"))             # range 02:30 .. 10:30
    now = T(2026, 11, 26, 6, 30)
    view.rebuild(body(cache=cache, now=now))
    rect = lay.week_now_rect(THU, now, 150, 630)
    assert w.getControl(g.W_NOW).visible is True and w.getControl(g.W_NOW).position == (rect.left, rect.top)


def test_week_text_colors_are_chosen_as_seen_under_the_dim_overlay():
    cache = cache_of(thu("Pink", "10:00", "11:00", PINK))
    view, w = week(dim=0.0)
    view.rebuild(body(cache=cache))
    assert week_pill(w, THU, 0)[1:3] == ("FFF06292", BLACK)
    view, w = week(dim=0.6)
    view.rebuild(body(cache=cache))
    assert week_pill(w, THU, 0)[1:3] == ("FFF06292", WHITE)


def test_week_color_key():
    view, w = week()
    view.rebuild(body(key=[("Work", BLUE), ("Family", DARK)]))
    assert w.pill(g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST)[:4] == ("Work", "FF4FC3F7", BLACK, True)
    assert w.pill(g.W_KEY_IMG_FIRST + 1, g.W_KEY_LBL_FIRST + 1)[:4] == ("Family", "FF1565C0", WHITE, True)
    assert w.pill(g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST)[4][1] == g.KEY_TOP
    view.rebuild(body())
    assert not any(w.getControl(g.W_KEY_IMG_FIRST + i).visible for i in range(g.KEY_MAX))


def test_week_date_text_is_the_range_and_the_week_number():
    view, _ = week()
    assert view.date_text(NOV_26, cfg(), formats.ENGLISH) == "23 – 29 November"
    assert view.date_text(NOV_26, cfg(week_numbers=True), formats.ENGLISH) == "23 – 29 November  ·  Week 48"
    assert view.date_text(NOV_26, cfg(week_numbers=True, first_day="sun"), formats.ENGLISH) == "22 – 28 November"
    assert view.date_text(T(2026, 11, 30, 9), cfg(), formats.ENGLISH) == "30 Nov – 6 Dec"


def test_week_key_changes_with_the_minute_the_week_the_date_and_the_options():
    view, _ = week()
    base = view.key(T(2026, 11, 26, 10, 5, 1), cfg(), [])
    assert view.key(T(2026, 11, 26, 10, 5, 59), cfg(), []) == base                      # not within a minute
    assert view.key(T(2026, 11, 26, 10, 6, 0), cfg(), []) != base                       # the now line
    assert view.key(T(2026, 11, 27, 10, 5, 1), cfg(), []) != base                       # the date (today's column)
    assert view.key(T(2026, 11, 30, 10, 5, 1), cfg(), []) != base                       # the next week
    assert view.key(T(2026, 11, 26, 10, 5, 1), cfg(first_day="sun"), []) != base
    assert view.key(T(2026, 11, 26, 10, 5, 1), cfg(week_numbers=True), []) != base
    assert view.key(T(2026, 11, 26, 10, 5, 1), cfg(mark_alarm_days=False), []) != base
    assert view.key(T(2026, 11, 26, 10, 5, 1), cfg(), [make_alarm()]) != base


def test_week_a_bad_first_day_does_not_draw_and_reports_failure(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    view, _ = week()
    assert view.rebuild(body(config=cfg(first_day="tue"))) is False


def test_week_a_failing_control_does_not_stop_the_others(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    w = FakeWindow({g.W_HOUR_FIRST + 2: ("setLabel",), g.W_PILL_IMG_FIRST + THU * g.WEEK_DAY_POOL: ("setPosition",)})
    view, _ = week(w)
    cache = cache_of(thu("A", "10:00", "11:00"), thu("B", "13:00", "14:00"))
    assert view.rebuild(body(cache=cache)) is False                                     # the caller retries on the next tick
    assert errors
    assert w.getControl(g.W_HOUR_FIRST + 3).label.endswith(":00")                       # the next label was drawn
    assert week_pill(w, THU, 1)[0] == "13:00 B"


def test_week_malformed_events_do_not_break_the_week():
    view, w = week()
    cache = {"version": 1, "feeds": [], "events": [{"title": "x"}, "junk", None,
                                                    {"start": "bad", "end": "bad", "title": "y"},
                                                    thu("Fine", "10:00", "11:00")]}
    assert view.rebuild(body(cache=cache)) is True
    assert [p[0] for p in shown_pills(w, THU)] == ["10:00 Fine"]


# --- :30 labels and clearer lines (1.2.1) ------------------------------------------------------------------------------------

def half_labels(w, first, count):
    """(text, visible, y) of a pool of :30 labels; y is None for a label that was hidden and never placed."""
    out = []
    for i in range(count):
        c = w.getControl(first + i)
        out.append((c.label, c.visible, c.position[1] if c.position else None))
    return out


def week_half(w):
    return half_labels(w, g.W_HALF_LBL_FIRST, g.WEEK_HALF_LABELS)


def week_half_lines_visible(w):
    return sum(1 for i in range(g.WEEK_HALF_MARKS) if w.getControl(g.W_HALF_FIRST + i).visible)


def week_with_range(start, end):
    """A rebuilt week view whose single timed event fixes the visible range to start..end (hh:mm on Tuesday)."""
    view, w = week()
    view.rebuild(body(cache=cache_of(event("Span", "2026-11-24T%s:00" % start, "2026-11-24T%s:00" % end))))
    return w


def test_day_apply_hides_the_half_hour_labels_until_the_first_rebuild():
    view, w = day()
    assert [w.getControl(g.D_HALF_LBL_FIRST + i).visible for i in range(g.HALF_LABELS)] == [False] * g.HALF_LABELS


def test_day_every_half_hour_gets_a_label_next_to_its_line():
    view, w = day()
    view.rebuild(body())                                                                 # window 09:05 .. 21:05
    got = half_labels(w, g.D_HALF_LBL_FIRST, g.HALF_LABELS)
    assert [text for text, _, _ in got] == ["%02d:30" % h for h in range(9, 21)]          # 09:30 ... 20:30
    assert all(visible for _, visible, _ in got)
    for i, (_, _, y) in enumerate(got):
        assert y == w.getControl(g.D_HALF_FIRST + i).position[1] - g.LINE_H // 2
        assert w.getControl(g.D_HALF_LBL_FIRST + i).position[0] == g.HOUR_LABEL_LEFT


def test_day_half_hour_labels_never_crowd_the_hour_labels():
    view, w = day()
    view.rebuild(body())
    ys = sorted([w.getControl(g.D_HOUR_FIRST + i).position[1] for i in range(g.HOUR_LABELS)]
                + [y for _, _, y in half_labels(w, g.D_HALF_LBL_FIRST, g.HALF_LABELS)])
    assert all(b - a >= g.HALF_LABEL_MIN_PX for a, b in zip(ys, ys[1:]))
    assert lay.half_labels_shown(g.PX_PER_MINUTE) is True                                # 30 px per half hour


def test_day_half_hour_labels_in_12_hour_format():
    view, w = day()
    view.rebuild(body(time_format="12h", now=T(2026, 11, 26, 11, 5)))                  # window 10:05 .. 22:05
    texts = [text for text, visible, _ in half_labels(w, g.D_HALF_LBL_FIRST, g.HALF_LABELS) if visible]
    assert texts[:3] == ["10:30am", "11:30am", "12:30pm"] and texts[-1] == "9:30pm"


def test_day_half_hour_labels_follow_the_window_and_hide_with_their_line():
    view, w = day()
    view.rebuild(body(now=T(2026, 11, 26, 10, 5)))
    first = w.getControl(g.D_HALF_LBL_FIRST).position[1]
    view.rebuild(body(now=T(2026, 11, 26, 10, 6)))
    assert w.getControl(g.D_HALF_LBL_FIRST).position[1] == first - 1
    view.rebuild(body(now=T(2026, 11, 26, 10, 30)))                                    # window starts on :30
    assert w.getControl(g.D_HALF_LBL_FIRST).label == "09:30"
    for minute in range(0, 60, 7):
        view.rebuild(body(now=T(2026, 11, 26, 10, minute)))
        for i in range(g.HALF_LABELS):
            assert w.getControl(g.D_HALF_LBL_FIRST + i).visible == w.getControl(g.D_HALF_FIRST + i).visible


def test_day_labels_stay_inside_the_timeline_band():
    view, w = day()
    for minute in (0, 30, 59):
        view.rebuild(body(now=T(2026, 11, 26, 10, minute)))
        for _, visible, y in half_labels(w, g.D_HALF_LBL_FIRST, g.HALF_LABELS):
            if visible:
                assert y + g.LINE_H <= g.TL_BOTTOM + g.LINE_H // 2 < g.KEY_TOP


def test_week_apply_hides_the_half_hour_labels_until_the_first_rebuild():
    view, w = week()
    assert [v for _, v, _ in week_half(w)] == [False] * g.WEEK_HALF_LABELS


def test_week_default_range_labels_every_half_hour():
    view, w = week()
    view.rebuild(body())                                                                 # 08:00 .. 18:00
    got = week_half(w)
    assert [t for t, v, _ in got if v] == ["%02d:30" % h for h in range(8, 18)]
    assert [v for _, v, _ in got] == [True] * 10 + [False] * 3
    for i in range(10):
        assert got[i][2] == w.getControl(g.W_HALF_FIRST + i).position[1] - g.LINE_H // 2
        assert w.getControl(g.W_HALF_LBL_FIRST + i).position[0] == g.HOUR_LABEL_LEFT


def test_week_half_hour_labels_in_12_hour_format():
    view, w = week()
    view.rebuild(body(time_format="12h"))
    assert [t for t, v, _ in week_half(w) if v][:4] == ["8:30am", "9:30am", "10:30am", "11:30am"]
    assert week_half(w)[4][0] == "12:30pm" and week_half(w)[9][0] == "5:30pm"


def test_week_a_12_hour_range_still_labels_every_half_hour():
    w = week_with_range("08:00", "20:00")                                                # 720 min: 28.8 px per half hour
    assert [t for t, v, _ in week_half(w) if v] == ["%02d:30" % h for h in range(8, 20)]
    assert lay.half_labels_shown(lay.week_scale(480, 1200)) is True


def test_week_a_12_hour_range_from_a_half_hour_uses_all_13_labels():
    w = week_with_range("08:30", "20:30")
    assert [t for t, v, _ in week_half(w)] == ["%02d:30" % h for h in range(8, 21)]
    assert all(v for _, v, _ in week_half(w))
    last_y = week_half(w)[-1][2]
    assert last_y + g.LINE_H <= g.KEY_TOP                                                # the :30 at the grid's bottom edge


def test_week_beyond_12_hours_drops_the_half_hour_labels_and_keeps_the_lines():
    w = week_with_range("08:00", "20:30")                                                # 750 min: 27.7 px per half hour
    assert [v for _, v, _ in week_half(w)] == [False] * g.WEEK_HALF_LABELS
    assert week_half_lines_visible(w) == 12 + 1                                          # 08:30 .. 20:30
    assert lay.half_labels_shown(lay.week_scale(480, 1230)) is False


def test_week_a_24_hour_range_has_all_lines_and_hour_labels_but_no_half_hour_labels():
    w = week_with_range("00:00", "23:59")
    assert week_half_lines_visible(w) == g.WEEK_HALF_MARKS
    assert [v for _, v, _ in week_half(w)] == [False] * g.WEEK_HALF_LABELS
    assert all(w.getControl(g.W_HOUR_FIRST + i).visible for i in range(g.WEEK_HOUR_MARKS))


def test_week_labels_return_when_the_range_shrinks_again():
    view, w = week()
    view.rebuild(body(cache=cache_of(event("Long", "2026-11-24T06:00:00", "2026-11-24T22:00:00"))))
    assert not any(v for _, v, _ in week_half(w))
    view.rebuild(body(cache=cache_of(event("Short", "2026-11-24T09:00:00", "2026-11-24T10:00:00"))))   # 8 h minimum
    assert sum(1 for _, v, _ in week_half(w) if v) == 9                                    # 05:30 .. 13:30


def test_week_visible_half_hour_labels_never_crowd_the_hour_labels():
    for start, end in (("08:00", "16:00"), ("07:30", "18:00"), ("08:00", "20:00"), ("08:30", "20:30")):
        w = week_with_range(start, end)
        ys = sorted([w.getControl(g.W_HOUR_FIRST + i).position[1] for i in range(g.WEEK_HOUR_MARKS)
                     if w.getControl(g.W_HOUR_FIRST + i).visible]
                    + [y for _, v, y in week_half(w) if v])
        assert all(b - a >= g.HALF_LABEL_MIN_PX for a, b in zip(ys, ys[1:])), (start, end)


def test_the_time_format_change_relabels_the_half_hour_labels():
    view, w = day()
    view.rebuild(body(time_format="24h"))
    assert w.getControl(g.D_HALF_LBL_FIRST + 4).label == "13:30"
    view.rebuild(body(time_format="12h"))
    assert w.getControl(g.D_HALF_LBL_FIRST + 4).label == "1:30pm"
