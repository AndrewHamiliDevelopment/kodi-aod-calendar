"""The month and day view drivers against fake controls: what each control is told, for a given cache and time."""
from __future__ import annotations

import pytest

from resources.lib import log
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_grid as grid
from resources.lib.aod import formats
from resources.lib.aod.calendar_geometry import Rect
from resources.lib.aod.calendar_views import Body, DayView, MonthView, Surface, Textures
from tests.calendar_fakes import FakeWindow, all_day_event, cache_of, day_pill, event, month_pill
from tests.helpers import T, make_alarm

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
    assert (w.getControl(2).position, w.getControl(2).size) == ((300 + g.PAD_X, 400), [200 - 2 * g.PAD_X, 26])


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
    assert w.getControl(g.D_PILL_LBL_FIRST).position == (g.PILLS_LEFT + g.PAD_X, g.TL_TOP + 116)
    assert w.getControl(g.D_PILL_LBL_FIRST).size == [g.PILLS_WIDTH - 2 * g.PAD_X, 88]
    assert day_pill(w, 1)[3] is False


def test_day_a_short_event_gets_the_minimum_height():
    view, w = day()
    view.rebuild(body(cache=cache_of(event("Quick", "2026-11-26T11:00:00", "2026-11-26T11:05:00"))))
    assert day_pill(w, 0)[4][3] == g.MIN_PILL_MINUTES - 2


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
