"""CalendarMode (the Kodi class of the calendar views) against fake controls: header, view choice, when the body is
redrawn, the event cache, the color key and the never-raise failure handling. The layout decisions are tested in
test_calendar_layout, test_calendar_grid and test_calendar_views."""
from __future__ import annotations

import os

import pytest

from resources.lib import calendar_cache, ipc, log
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import formats, modes_calendar
from resources.lib.aod.modes_calendar import CalendarMode, pill_texture_path, view_name, white_texture_path
from tests.calendar_fakes import FakeWindow, all_day_event, cache_of, day_pill, event, month_pill, week_pill
from tests.helpers import T, make_alarm

NOW = T(2026, 11, 14, 18, 30, 5)                                       # a Saturday


def cal_cfg(**over):
    cfg = {"first_day": "mon", "week_numbers": False, "mark_alarm_days": True, "time_format": "24h",
           "show_seconds": True, "view": "day", "feeds": []}
    cfg.update(over)
    return cfg


def monday_alarm(**over):
    return make_alarm(days=[1], time="06:30", **over)


class FakeReader:
    """What CacheReader looks like to the mode: poll() says whether the file was replaced, .cache is the data."""

    def __init__(self, cache=None, polls=None):
        self.cache = cache if cache is not None else cache_of()
        self.polls = list(polls) if polls is not None else [True]
        self.calls = 0

    def poll(self):
        self.calls += 1
        return self.polls.pop(0) if self.polls else False


def make(cfg=None, alarms=None, window=None, snooze=None, reader=None):
    window = window or FakeWindow()
    cfg = cfg or cal_cfg()
    alarms = [monday_alarm()] if alarms is None else alarms
    holder = {"snooze": snooze}
    mode = CalendarMode(window, cfg, alarms=alarms, names=formats.ENGLISH, addon_dir="/addon",
                        read_snooze=lambda: holder["snooze"], reader=reader)
    mode.apply(cfg, alarms)
    mode.holder = holder
    return mode, window


def labels_of(window):
    return [c.label for c in window.controls.values() if c.label]


# --- small pure parts ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cfg,expect", [({"view": "month"}, "month"), ({"view": "day"}, "day"), ({}, "day"),
                                        ({"view": "week"}, "week"), ({"view": "Week"}, "day"), ({"view": ["week"]}, "day"),
                                        ({"view": None}, "day"), ({"view": "MONTH"}, "day"), ({"view": 3}, "day"),
                                        (None, "day"), ("month", "day")])
def test_view_name_defaults_to_day(cfg, expect):
    assert view_name(cfg) == expect


def test_texture_paths():
    assert pill_texture_path("/a").endswith(os.path.join("resources", "skins", "Default", "media", "pill.png"))
    assert white_texture_path("/a").endswith(os.path.join("resources", "media", "white.png"))
    assert pill_texture_path("/a").startswith("/a")


def test_group_id_constant():
    assert modes_calendar.ID_GROUP == g.ID_GROUP == 9200


# --- apply -----------------------------------------------------------------------------------------------------------

def test_apply_publishes_the_view_for_the_skin():
    mode, w = make()
    assert w.props["calendar_view"] == "day"
    mode.apply(cal_cfg(view="month"), [])
    assert w.props["calendar_view"] == "month"
    mode.apply(cal_cfg(view="garbage"), [])
    assert w.props["calendar_view"] == "day"


def test_apply_prepares_only_the_active_view():
    mode, w = make(cal_cfg(view="day"))
    assert w.getControl(g.D_NOW).image.endswith("white.png")
    assert g.M_BOX_FIRST not in w.controls and g.M_TODAY not in w.controls
    mode2, w2 = make(cal_cfg(view="month"))
    assert w2.getControl(g.M_TODAY).image.endswith(os.path.join("media", "pill.png"))
    assert g.D_NOW not in w2.controls


def test_apply_without_names_uses_kodi_names(monkeypatch):
    class Stub:
        def weekday_short(self, i):
            return "w%d" % i

        def month_long(self, i):
            return "m%d" % i

    monkeypatch.setattr(formats, "KodiNames", Stub)
    w = FakeWindow()
    mode = CalendarMode(w, cal_cfg(view="month"), alarms=[], addon_dir="/a")
    mode.apply(cal_cfg(view="month"), [])
    assert w.getControl(g.M_WEEKDAY_FIRST).label == "w0"


@pytest.mark.parametrize("first,expect", [("sun", ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]),
                                          ("sat", ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"])])
def test_month_headers_follow_first_day(first, expect):
    mode, w = make(cal_cfg(view="month", first_day=first))
    assert [w.getControl(g.M_WEEKDAY_FIRST + i).label for i in range(7)] == expect


def test_each_weekday_header_has_its_own_failure_key(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))

    class Names:
        def weekday_short(self, i):
            if i == 0:
                raise RuntimeError("no name")
            return "d%d" % i

    w = FakeWindow()
    cfg = cal_cfg(view="month")
    mode = CalendarMode(w, cfg, alarms=[], names=Names(), addon_dir="/a")
    mode.apply(cfg, [])
    mode.apply(cfg, [])
    assert len(errors) == 1                                             # column 1's success does not reset column 0


# --- the header: clock, date, next alarm ------------------------------------------------------------------------------

DAY_HEADER = (g.D_TIME, g.D_DATE, g.D_NEXT)
MONTH_HEADER = (g.M_TIME, g.M_DATE, g.M_NEXT)


def test_the_clock_shows_seconds_by_default():
    mode, w = make()
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "18:30:05"


def test_the_clock_without_seconds():
    mode, w = make(cal_cfg(show_seconds=False))
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "18:30"


def test_a_missing_show_seconds_counts_as_true():
    cfg = cal_cfg()
    del cfg["show_seconds"]
    mode, w = make(cfg)
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "18:30:05"


def test_the_12_hour_clock_keeps_am_pm_after_the_digits():
    mode, w = make(cal_cfg(time_format="12h"))
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "6:30:05 PM"
    mode.tick(T(2026, 11, 14, 0, 5, 9))
    assert w.getControl(g.D_TIME).label == "12:05:09 AM"
    mode2, w2 = make(cal_cfg(time_format="12h", show_seconds=False))
    mode2.tick(NOW)
    assert w2.getControl(g.D_TIME).label == "6:30 PM"


def test_the_seconds_tick_every_second_in_all_three_views():
    for view, ids in (("day", DAY_HEADER), ("month", MONTH_HEADER), ("week", (g.W_TIME, g.W_DATE, g.W_NEXT))):
        mode, w = make(cal_cfg(view=view))
        mode.tick(T(2026, 11, 14, 18, 30, 5))
        mode.tick(T(2026, 11, 14, 18, 30, 6))
        assert w.getControl(ids[0]).label == "18:30:06"


@pytest.mark.parametrize("view,ids", [("day", DAY_HEADER), ("month", MONTH_HEADER)])
def test_each_view_has_its_own_header_controls(view, ids):
    mode, w = make(cal_cfg(view=view))
    mode.tick(NOW)
    time_id, date_id, next_id = ids
    assert w.getControl(date_id).label == "Saturday, 14 November"
    assert w.getControl(next_id).label == "Alarm Mon 06:30"
    other = MONTH_HEADER if view == "day" else DAY_HEADER
    assert not any(c in w.controls and w.controls[c].calls for c in other)


def test_next_alarm_line_is_empty_without_alarms():
    mode, w = make(alarms=[])
    mode.tick(NOW)
    assert w.getControl(g.D_NEXT).label == ""


def test_next_alarm_line_while_snoozed():
    mode, w = make(snooze=T(2026, 11, 14, 18, 39))
    mode.tick(NOW)
    assert w.getControl(g.D_NEXT).label == "Snoozed until 18:39"
    mode.holder["snooze"] = None
    mode.tick(NOW)
    assert w.getControl(g.D_NEXT).label == "Alarm Mon 06:30"


def test_without_a_snooze_reader_there_is_no_snooze():
    w = FakeWindow()
    mode = CalendarMode(w, cal_cfg(), alarms=[monday_alarm()], names=formats.ENGLISH, addon_dir="/a")
    mode.apply(cal_cfg(), [monday_alarm()])
    mode.tick(NOW)
    assert w.getControl(g.D_NEXT).label == "Alarm Mon 06:30"


def test_a_failing_snooze_reader_falls_back_to_the_next_alarm(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    w = FakeWindow()

    def boom():
        raise RuntimeError("no window")

    mode = CalendarMode(w, cal_cfg(), alarms=[monday_alarm()], names=formats.ENGLISH, addon_dir="/a", read_snooze=boom)
    mode.apply(cal_cfg(), [monday_alarm()])
    mode.tick(NOW)
    assert w.getControl(g.D_NEXT).label == "Alarm Mon 06:30"


def test_a_bad_time_format_does_not_raise_and_the_body_uses_24_hours(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    mode, w = make(cal_cfg(time_format="bogus"))
    mode.tick(NOW)
    assert w.getControl(g.D_DATE).label == "Saturday, 14 November"
    assert w.getControl(g.D_HOUR_FIRST).label.endswith(":00") and len(w.getControl(g.D_HOUR_FIRST).label) == 5


# --- when the body is redrawn ---------------------------------------------------------------------------------------------

def body_calls(w, view="day"):
    ids = (range(g.D_LINE_FIRST, g.D_LINE_FIRST + g.HOUR_LABELS) if view == "day"
           else range(g.M_NUM_FIRST, g.M_NUM_FIRST + g.CELLS))
    return w.total_calls(ids)


def test_the_day_body_is_built_on_the_first_tick_and_then_only_when_the_minute_changes():
    mode, w = make()
    mode.tick(T(2026, 11, 14, 18, 30, 5))
    built = body_calls(w)
    assert built > 0
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    mode.tick(T(2026, 11, 14, 18, 30, 59))
    assert body_calls(w) == built
    mode.tick(T(2026, 11, 14, 18, 31, 0))
    assert body_calls(w) > built


def test_the_month_body_is_built_once_per_day():
    mode, w = make(cal_cfg(view="month"))
    mode.tick(NOW)
    built = body_calls(w, "month")
    assert built > 0
    mode.tick(T(2026, 11, 14, 23, 59, 59))
    assert body_calls(w, "month") == built
    mode.tick(T(2026, 11, 15, 0, 0, 0))
    assert body_calls(w, "month") > built


def test_month_first_tick_draws_the_grid_and_today():
    mode, w = make(cal_cfg(view="month"))
    mode.tick(NOW)
    assert w.getControl(g.M_TITLE).label == "November 2026"
    assert w.getControl(g.M_NUM_FIRST + 19).label == "14"
    box = modes_calendar.today_position(19)
    assert w.getControl(g.M_TODAY).position == box and w.getControl(g.M_TODAY).visible is True


def test_month_rolls_over_at_the_end_of_the_month():
    mode, w = make(cal_cfg(view="month"))
    mode.tick(T(2026, 11, 30, 23, 59, 59))
    mode.tick(T(2026, 12, 1, 0, 0, 0))
    assert w.getControl(g.M_TITLE).label == "December 2026"
    assert w.getControl(g.M_NUM_FIRST + 1).label == "1"                  # Dec 1 2026 is a Tuesday


def test_the_day_view_rolls_to_the_next_date_at_midnight():
    cache = cache_of(all_day_event("Today", "2026-11-14"), all_day_event("Tomorrow", "2026-11-15"))
    mode, w = make(reader=FakeReader(cache))
    mode.tick(T(2026, 11, 14, 23, 59, 59))
    assert w.getControl(g.D_DATE).label == "Saturday, 14 November"
    assert w.getControl(g.D_ALLDAY_LBL_FIRST).label == "Today"
    mode.tick(T(2026, 11, 15, 0, 0, 0))
    assert w.getControl(g.D_DATE).label == "Sunday, 15 November"
    assert w.getControl(g.D_ALLDAY_LBL_FIRST).label == "Tomorrow"


def test_applying_a_config_forces_a_rebuild():
    mode, w = make()
    mode.tick(NOW)
    before = body_calls(w)
    mode.apply(cal_cfg(), [monday_alarm()])
    mode.tick(NOW)
    assert body_calls(w) > before


def test_changing_the_time_format_redraws_the_hour_labels():
    mode, w = make()
    mode.tick(NOW)                                                       # window 17:30 .. 05:30
    assert w.getControl(g.D_HOUR_FIRST).label == "18:00"
    mode.apply(cal_cfg(time_format="12h"), [])
    mode.tick(NOW)
    assert w.getControl(g.D_HOUR_FIRST).label == "6pm"


def test_the_month_alarm_markers_follow_the_alarms_even_when_edited_in_place():
    alarms = [monday_alarm()]
    mode, w = make(cal_cfg(view="month"), alarms=alarms)
    mode.tick(NOW)
    shown = lambda: {i - 5 for i in range(g.CELLS) if w.getControl(g.M_MARK_FIRST + i).visible}  # noqa: E731
    assert shown() == {2, 9, 16, 23, 30}
    alarms[0]["days"] = [2]                                              # the same list object, edited
    mode.tick(NOW)
    assert shown() == {3, 10, 17, 24}


def test_switching_the_view_through_apply_redraws_the_other_view():
    cache = cache_of(event("Standup", "2026-11-14T19:00:00", "2026-11-14T19:30:00"))
    mode, w = make(reader=FakeReader(cache, polls=[True]))
    mode.tick(NOW)
    assert day_pill(w, 0)[0] == "19:00 Standup"
    mode.apply(cal_cfg(view="month"), [])
    mode.tick(NOW)
    assert w.props["calendar_view"] == "month"
    assert month_pill(w, 19, 0)[0] == "19:00 Standup"


# --- the event cache ---------------------------------------------------------------------------------------------------------

def test_the_first_tick_polls_the_reader_and_draws_what_it_holds():
    reader = FakeReader(cache_of(event("Standup", "2026-11-14T19:00:00", "2026-11-14T19:30:00")))
    mode, w = make(reader=reader)
    mode.tick(NOW)
    assert reader.calls == 1 and day_pill(w, 0)[0] == "19:00 Standup"


def test_the_reader_is_polled_every_tick_but_the_body_only_redrawn_when_it_says_so():
    reader = FakeReader(cache_of(event("A", "2026-11-14T19:00:00", "2026-11-14T19:30:00")), polls=[True, False, False])
    mode, w = make(reader=reader)
    mode.tick(T(2026, 11, 14, 18, 30, 5))
    built = body_calls(w)
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    mode.tick(T(2026, 11, 14, 18, 30, 7))
    assert reader.calls == 3 and body_calls(w) == built


def test_a_replaced_cache_file_redraws_within_the_same_minute():
    reader = FakeReader(cache_of(event("Old", "2026-11-14T19:00:00", "2026-11-14T19:30:00")), polls=[True, False, True])
    mode, w = make(reader=reader)
    mode.tick(T(2026, 11, 14, 18, 30, 5))
    assert day_pill(w, 0)[0] == "19:00 Old"
    reader.cache = cache_of(event("New", "2026-11-14T19:00:00", "2026-11-14T19:30:00"))
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    assert day_pill(w, 0)[0] == "19:00 Old"                              # nothing replaced yet: nothing redrawn
    mode.tick(T(2026, 11, 14, 18, 30, 7))
    assert day_pill(w, 0)[0] == "19:00 New"


def test_with_the_real_reader_a_new_cache_file_shows_up(tmp_path):
    path = calendar_cache.cache_path(str(tmp_path))
    feeds = [{"id": "f1", "name": "Work", "color": "#4FC3F7", "last_ok": None, "last_error": None}]

    def write(title):
        doc = calendar_cache.build_cache(feeds, {"f1": [{"title": title, "start": "2026-11-14T19:00:00",
                                                         "end": "2026-11-14T19:30:00", "all_day": False}]},
                                         "2026-11-14T18:00:00")
        calendar_cache.write_cache(path, doc)

    write("First")
    mode, w = make(reader=calendar_cache.CacheReader(path))
    mode.tick(T(2026, 11, 14, 18, 30, 5))
    assert day_pill(w, 0)[:2] == ("19:00 First", "FF4FC3F7")
    write("Second event")
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    assert day_pill(w, 0)[0] == "19:00 Second event"
    os.remove(path)                                                      # no file: an empty calendar
    mode.tick(T(2026, 11, 14, 18, 30, 7))
    assert day_pill(w, 0)[3] is False


def test_a_reader_that_raises_does_not_stop_the_header(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))

    class Boom:
        cache = cache_of()

        def poll(self):
            raise RuntimeError("stat failed")

    mode, w = make(reader=Boom())
    mode.tick(NOW)
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "18:30:05" and len(errors) == 1


def test_no_reader_is_an_empty_calendar_that_still_renders():
    mode, w = make(reader=None)
    mode.tick(NOW)
    assert w.getControl(g.D_HOUR_FIRST).visible is True
    assert not any(day_pill(w, i)[3] for i in range(g.DAY_POOL))


def test_an_empty_cache_renders_cleanly_in_both_views(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    for view in ("day", "month"):
        mode, w = make(cal_cfg(view=view), reader=FakeReader(cache_of()))
        mode.tick(NOW)
        mode.tick(T(2026, 11, 14, 18, 31, 0))
    assert not errors


# --- the color key ---------------------------------------------------------------------------------------------------------------

FEEDS = [{"id": "a", "name": "Work", "color": "#4FC3F7", "enabled": True, "url": "https://example.com/secret-token.ics"},
         {"id": "b", "name": "Family", "color": "#1565C0", "enabled": True, "url": "https://example.org/other-secret.ics"}]


def test_the_key_appears_with_two_enabled_calendars_in_the_day_view():
    mode, w = make(cal_cfg(feeds=FEEDS))
    mode.tick(NOW)
    assert w.pill(g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST)[:4] == ("Work", "FF4FC3F7", "FF000000", True)
    assert w.pill(g.D_KEY_IMG_FIRST + 1, g.D_KEY_LBL_FIRST + 1)[:4] == ("Family", "FF1565C0", "FFFFFFFF", True)


def test_the_key_appears_in_the_month_view_too():
    mode, w = make(cal_cfg(view="month", feeds=FEEDS))
    mode.tick(NOW)
    assert w.pill(g.M_KEY_IMG_FIRST, g.M_KEY_LBL_FIRST)[0] == "Work"


def test_no_key_for_a_single_enabled_calendar():
    one = [FEEDS[0], dict(FEEDS[1], enabled=False)]
    mode, w = make(cal_cfg(feeds=one))
    mode.tick(NOW)
    assert not any(w.getControl(g.D_KEY_IMG_FIRST + i).visible for i in range(g.KEY_MAX))


def test_no_key_without_feeds():
    mode, w = make()
    mode.tick(NOW)
    assert not any(w.getControl(g.D_KEY_IMG_FIRST + i).visible for i in range(g.KEY_MAX))


def test_the_key_follows_a_new_config():
    mode, w = make(cal_cfg(feeds=[]))
    mode.tick(NOW)
    mode.apply(cal_cfg(feeds=FEEDS), [])
    mode.tick(NOW)
    assert w.getControl(g.D_KEY_LBL_FIRST).label == "Work"


def test_a_feed_url_never_reaches_any_control():
    cache = cache_of(event("Standup", "2026-11-14T19:00:00", "2026-11-14T19:30:00"))
    for view in ("day", "month"):
        mode, w = make(cal_cfg(view=view, feeds=FEEDS), reader=FakeReader(cache))
        mode.tick(NOW)
        everything = repr([c.calls for c in w.controls.values()]) + repr(w.props)
        assert "secret" not in everything and "example.com" not in everything and "https://" not in everything


# --- failure handling ------------------------------------------------------------------------------------------------------------

def test_one_failing_control_does_not_stop_the_others(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    w = FakeWindow({g.M_NUM_FIRST + 10: ("setLabel",), g.M_TIME: ("setLabel",), g.M_TODAY: ("setPosition",)})
    mode, _ = make(cal_cfg(view="month"), window=w)
    mode.tick(NOW)
    assert errors
    assert w.getControl(g.M_NUM_FIRST + 11).label == "6"                 # the next cell was drawn
    assert w.getControl(g.M_TITLE).label == "November 2026"
    assert w.getControl(g.M_DATE).label and w.getControl(g.M_NEXT).label
    assert w.getControl(g.M_TODAY).visible is True                       # later steps for the same control ran
    assert any(w.getControl(g.M_MARK_FIRST + i).visible for i in range(g.CELLS))


def test_repeated_failures_of_one_control_log_once_until_it_recovers(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    w = FakeWindow({g.D_TIME: ("setLabel",)})
    mode, _ = make(window=w)
    for second in range(5):
        mode.tick(T(2026, 11, 14, 18, 30, second))
    assert len(errors) == 1 and any("Traceback" in str(part) for part in errors[0])
    w.getControl(g.D_TIME).fail.clear()                                  # recovers ...
    mode.tick(T(2026, 11, 14, 18, 30, 10))
    w.getControl(g.D_TIME).fail.add("setLabel")                          # ... and fails again
    mode.tick(T(2026, 11, 14, 18, 30, 11))
    assert len(errors) == 2


def test_a_failed_body_rebuild_is_retried_on_the_next_tick(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    w = FakeWindow({g.D_HOUR_FIRST + 3: ("setLabel",)})
    mode, _ = make(window=w)
    mode.tick(NOW)
    assert w.getControl(g.D_HOUR_FIRST + 3).label is None
    w.getControl(g.D_HOUR_FIRST + 3).fail.clear()
    mode.tick(NOW)                                                       # same minute, but the last build failed
    assert w.getControl(g.D_HOUR_FIRST + 3).label == "21:00"
    built = body_calls(w)
    mode.tick(NOW)
    assert body_calls(w) == built                                        # and once it worked it is not redrawn


def test_a_failing_body_key_does_not_skip_the_header_and_logs_once(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    mode, w = make()

    def boom(now):
        raise RuntimeError("key broke")

    mode._body_key = boom
    mode.tick(NOW)
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "18:30:05"
    assert len(errors) == 1


def test_a_failing_view_is_logged_once_and_the_tick_goes_on(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    mode, w = make()

    def boom(body):
        raise RuntimeError("view broke")

    mode._view.rebuild = boom
    mode.tick(NOW)
    mode.tick(NOW)
    assert w.getControl(g.D_TIME).label == "18:30:05" and len(errors) == 1


def test_a_broken_event_does_not_break_the_calendar(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    cache = cache_of(None, {"title": 5}, {"start": "x"}, event("Fine", "2026-11-14T19:00:00", "2026-11-14T19:30:00"))
    mode, w = make(reader=FakeReader(cache))
    mode.tick(NOW)
    assert day_pill(w, 0)[0] == "19:00 Fine"


# --- the week view and the dim level ---------------------------------------------------------------------------------------

WEEK_HEADER = (g.W_TIME, g.W_DATE, g.W_NEXT)                           # NOW is Saturday 14 November: the week of Mon 9 .. Sun 15


def test_the_views_are_day_month_and_week():
    assert modes_calendar.VIEWS == ("day", "month", "week") and modes_calendar.DEFAULT_VIEW == "day"


def test_apply_publishes_the_week_view_and_switches_between_all_three():
    mode, w = make(cal_cfg(view="week"))
    assert w.props["calendar_view"] == "week"
    for view in ("month", "day", "week", "garbage", "week"):
        mode.apply(cal_cfg(view=view), [])
        assert w.props["calendar_view"] == (view if view in modes_calendar.VIEWS else "day")


def test_apply_prepares_only_the_week_view_when_it_is_active():
    mode, w = make(cal_cfg(view="week"))
    assert w.getControl(g.W_NOW).image.endswith("white.png")
    assert w.getControl(g.W_TODAY).image.endswith(os.path.join("media", "pill.png"))
    assert g.D_NOW not in w.controls and g.M_TODAY not in w.controls


def test_the_week_header_shows_the_clock_the_date_range_and_the_next_alarm():
    mode, w = make(cal_cfg(view="week"))
    mode.tick(NOW)
    assert w.getControl(g.W_TIME).label == "18:30:05"
    assert w.getControl(g.W_DATE).label == "9 – 15 November"
    assert w.getControl(g.W_NEXT).label == "Alarm Mon 06:30"
    assert not any(c in w.controls and w.controls[c].calls for c in DAY_HEADER + MONTH_HEADER)


def test_the_week_header_clock_respects_seconds_and_12_hour_format():
    mode, w = make(cal_cfg(view="week", show_seconds=False, time_format="12h"))
    mode.tick(NOW)
    assert w.getControl(g.W_TIME).label == "6:30 PM"
    mode2, w2 = make(cal_cfg(view="week"))
    mode2.tick(T(2026, 11, 14, 18, 30, 5))
    mode2.tick(T(2026, 11, 14, 18, 30, 6))
    assert w2.getControl(g.W_TIME).label == "18:30:06"


def test_the_week_header_adds_the_iso_week_number_only_for_monday_first():
    mode, w = make(cal_cfg(view="week", week_numbers=True))
    mode.tick(NOW)
    assert w.getControl(g.W_DATE).label == "9 – 15 November  ·  Week 46"
    mode, w = make(cal_cfg(view="week", week_numbers=True, first_day="sun"))
    mode.tick(NOW)
    assert w.getControl(g.W_DATE).label == "8 – 14 November"                              # Sun 8 .. Sat 14, no number


def test_the_week_header_across_two_months_uses_the_short_names():
    mode, w = make(cal_cfg(view="week"))
    mode.tick(T(2026, 11, 30, 9, 0, 0))
    assert w.getControl(g.W_DATE).label == "30 Nov – 6 Dec"


def week_body_calls(w):
    return w.total_calls(range(g.W_LINE_FIRST, g.W_LINE_FIRST + g.WEEK_HOUR_MARKS))


def test_the_week_body_is_built_on_the_first_tick_and_then_only_when_the_minute_changes():
    mode, w = make(cal_cfg(view="week"))
    mode.tick(T(2026, 11, 14, 18, 30, 5))
    built = week_body_calls(w)
    assert built > 0
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    mode.tick(T(2026, 11, 14, 18, 30, 59))
    assert week_body_calls(w) == built
    mode.tick(T(2026, 11, 14, 18, 31, 0))
    assert week_body_calls(w) > built


def test_the_week_rolls_to_the_next_week_at_the_end_of_the_week():
    mode, w = make(cal_cfg(view="week"))
    mode.tick(T(2026, 11, 15, 23, 59, 59))
    assert w.getControl(g.W_HEAD_FIRST).label == "Mon 9" and w.getControl(g.W_DATE).label == "9 – 15 November"
    mode.tick(T(2026, 11, 16, 0, 0, 0))
    assert w.getControl(g.W_HEAD_FIRST).label == "Mon 16" and w.getControl(g.W_DATE).label == "16 – 22 November"


def test_applying_a_config_redraws_the_week_and_a_first_day_change_moves_the_week():
    mode, w = make(cal_cfg(view="week"))
    mode.tick(NOW)
    assert w.getControl(g.W_HEAD_FIRST).label == "Mon 9"
    mode.apply(cal_cfg(view="week", first_day="sat"), [monday_alarm()])
    mode.tick(NOW)
    assert w.getControl(g.W_HEAD_FIRST).label == "Sat 14"                                # Sat 14 .. Fri 20


def test_the_week_redraws_when_the_cache_changes():
    first = cache_of(event("Standup", "2026-11-12T10:00:00", "2026-11-12T11:00:00"))
    reader = FakeReader(first, polls=[True, False, True])
    mode, w = make(cal_cfg(view="week"), reader=reader)
    mode.tick(NOW)
    assert week_pill(w, 3, 0)[0] == "10:00 Standup"
    reader.cache = cache_of()
    mode.tick(NOW)                                                                    # nothing changed: no redraw
    assert week_pill(w, 3, 0)[3] is True
    mode.tick(NOW)                                                                    # the file was replaced
    assert week_pill(w, 3, 0)[3] is False


def test_the_week_shows_the_color_key_with_two_enabled_calendars():
    mode, w = make(cal_cfg(view="week", feeds=FEEDS))
    mode.tick(NOW)
    assert w.pill(g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST)[:4] == ("Work", "FF4FC3F7", "FF000000", True)
    assert w.pill(g.W_KEY_IMG_FIRST + 1, g.W_KEY_LBL_FIRST + 1)[:4] == ("Family", "FF1565C0", "FFFFFFFF", True)


def test_a_bad_first_day_does_not_raise_in_the_week_view(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    mode, w = make(cal_cfg(view="week", first_day="tue"))
    mode.tick(NOW)                                                                    # logged, the body is retried next tick
    mode.tick(NOW)


def test_the_week_view_survives_a_window_whose_controls_all_fail(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)

    class Broken(FakeWindow):
        def getControl(self, cid):
            raise RuntimeError("no such control")

    mode = CalendarMode(Broken(), cal_cfg(view="week"), alarms=[], names=formats.ENGLISH, addon_dir="/a")
    mode.apply(cal_cfg(view="week"), [])
    mode.tick(NOW)


# --- dim level ----------------------------------------------------------------------------------------------------------------

def test_dim_from_prefers_the_explicit_level_then_the_merged_config_then_the_default():
    assert modes_calendar.dim_from({}, 0.3) == 0.3
    assert modes_calendar.dim_from({"dim_level": 0.7}) == 0.7
    assert modes_calendar.dim_from({"dim_level": 0.7}, 0.2) == 0.2
    assert modes_calendar.dim_from({}) == 0.6                                           # config.DEFAULT_CONFIG dim_level
    assert modes_calendar.dim_from(None) == 0.6
    assert modes_calendar.dim_from({}, "dark") == 0.6 and modes_calendar.dim_from({"dim_level": None}, None) == 0.6
    assert modes_calendar.dim_from({}, 5) == 1.0 and modes_calendar.dim_from({}, -1) == 0.0
    assert modes_calendar.dim_from({}, True) == 0.6


def pink_day():
    return cache_of(event("Pink", "2026-11-14T19:00:00", "2026-11-14T20:00:00", "#F06292"))


def test_pill_text_follows_the_dim_level_given_to_the_constructor_and_to_apply():
    w = FakeWindow()
    cfg = cal_cfg()
    mode = CalendarMode(w, cfg, alarms=[], names=formats.ENGLISH, addon_dir="/a", reader=FakeReader(pink_day()),
                        dim_level=0.0)
    mode.apply(cfg, [])
    mode.tick(NOW)
    assert day_pill(w, 0)[1:3] == ("FFF06292", "FF000000")                                # no dim: black on pink
    mode.apply(cfg, [], dim_level=0.6)                                                  # the window passes common.dim_level
    mode.tick(NOW)
    assert day_pill(w, 0)[1:3] == ("FFF06292", "FFFFFFFF")                              # dimmed: white reads better


def test_pill_text_uses_the_dim_level_merged_into_the_calendar_config():
    w = FakeWindow()
    cfg = cal_cfg(dim_level=0.6)
    mode = CalendarMode(w, cfg, alarms=[], names=formats.ENGLISH, addon_dir="/a", reader=FakeReader(pink_day()))
    mode.apply(cfg, [])
    mode.tick(NOW)
    assert day_pill(w, 0)[2] == "FFFFFFFF"


def test_without_a_dim_level_the_config_default_is_assumed():
    mode, w = make(reader=FakeReader(pink_day()))                                       # what an unchanged window.py does
    mode.tick(NOW)
    assert day_pill(w, 0)[2] == "FFFFFFFF"                                              # 0.6, the default dim


def test_the_dim_level_reaches_every_view():
    for view, pill in (("day", lambda w: day_pill(w, 0)), ("month", lambda w: month_pill(w, 19, 0)),
                       ("week", lambda w: week_pill(w, 5, 0))):
        w = FakeWindow()
        cfg = cal_cfg(view=view)
        mode = CalendarMode(w, cfg, alarms=[], names=formats.ENGLISH, addon_dir="/a", reader=FakeReader(pink_day()))
        mode.apply(cfg, [], dim_level=0.6)
        mode.tick(NOW)
        assert pill(w)[2] == "FFFFFFFF", view
        mode.apply(cfg, [], dim_level=0.0)
        mode.tick(NOW)
        assert pill(w)[2] == "FF000000", view


# --- the "Updated" stamp on the key row (1.2.2) ----------------------------------------------------------------------------

STAMP_IDS = {"day": g.D_STAMP, "month": g.M_STAMP, "week": g.W_STAMP}
RED = "[COLOR FFFF4D4D]"
STAMP_NOW = T(2026, 11, 26, 10, 5, 33)                                 # a Thursday


def polled(last_ok, failing=0):
    return ipc.CalendarPolled(last_ok, failing)


def stamp_mode(view="day", live=None, cache=None, time_format="24h", live_reader=True):
    """A calendar mode whose `read_polled` answers `mode.holder["polled"]` (or is not given at all)."""
    w = FakeWindow()
    cfg = cal_cfg(view=view, time_format=time_format)
    holder = {"polled": live}
    mode = CalendarMode(w, cfg, alarms=[], names=formats.ENGLISH, addon_dir="/a",
                        reader=FakeReader(cache) if cache is not None else None,
                        read_polled=(lambda: holder["polled"]) if live_reader else None)
    mode.apply(cfg, [])
    mode.holder = holder
    return mode, w


def stamp_of(w, view="day"):
    return w.getControl(STAMP_IDS[view]).label


@pytest.mark.parametrize("view", ["day", "month", "week"])
def test_each_view_shows_the_live_stamp_in_its_own_label(view):
    mode, w = stamp_mode(view, live=polled(T(2026, 11, 26, 9, 29, 58)))
    mode.tick(STAMP_NOW)
    assert stamp_of(w, view) == "Updated 09:29"
    others = [cid for name, cid in STAMP_IDS.items() if name != view]
    assert not any(c in w.controls and w.controls[c].calls for c in others)


def test_there_is_no_label_text_before_the_first_poll():
    mode, w = stamp_mode(live=polled(None, 0))
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == ""
    mode2, w2 = stamp_mode(live=None, live_reader=False)                       # no property reader and no cache
    mode2.tick(STAMP_NOW)
    assert stamp_of(w2) == ""


def test_failing_calendars_without_any_success_still_hide_the_label():
    mode, w = stamp_mode(live=polled(None, 2))
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == ""


def test_the_stamp_follows_the_calendars_12_hour_setting():
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 29)), time_format="12h")
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 9:29 AM"


def test_an_unknown_time_format_falls_back_to_24_hours():
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 21, 5)), time_format="military")
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 21:05"


def test_a_poll_from_another_day_names_the_weekday_and_the_label_flips_at_midnight():
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 23, 50)))
    mode.tick(T(2026, 11, 26, 23, 59, 59))
    assert stamp_of(w) == "Updated 23:50"
    mode.tick(T(2026, 11, 27, 0, 0, 0))
    assert stamp_of(w) == "Updated Thu 23:50"


def test_failing_calendars_are_appended_in_red():
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 29), 1))
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 09:29" + RED + " · 1 calendar not updating[/COLOR]"
    mode.holder["polled"] = polled(T(2026, 11, 26, 9, 29), 3)
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 09:29" + RED + " · 3 calendars not updating[/COLOR]"
    mode.holder["polled"] = polled(T(2026, 11, 26, 9, 29), 0)
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 09:29"                                       # recovered: no warning, no leftover markup


def test_the_cache_file_is_the_fallback_until_the_service_has_published():
    feeds = [{"id": "a", "last_ok": "2026-11-26T08:15:00", "last_error": None},
             {"id": "b", "last_ok": "2026-11-26T09:40:00", "last_error": "HTTP 503"}]
    cache = cache_of(feeds=feeds)
    mode, w = stamp_mode(live=None, cache=cache)
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 09:40" + RED + " · 1 calendar not updating[/COLOR]"
    mode2, w2 = stamp_mode(cache=cache, live_reader=False)                      # a window without the property reader
    mode2.tick(STAMP_NOW)
    assert stamp_of(w2) == stamp_of(w)


def test_the_live_summary_wins_over_the_cache_and_an_empty_one_hides_the_label():
    cache = cache_of(feeds=[{"id": "a", "last_ok": "2026-11-26T08:15:00", "last_error": None}])
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 55)), cache=cache)
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 09:55"
    mode.holder["polled"] = polled(None, 0)                                     # every feed disabled: the service says so
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == ""


def test_a_property_reader_that_raises_falls_back_to_the_cache_and_is_logged_once(monkeypatch):
    errors = []
    monkeypatch.setattr(log, "error", lambda *a: errors.append(a))
    cache = cache_of(feeds=[{"id": "a", "last_ok": "2026-11-26T08:15:00", "last_error": None}])
    w = FakeWindow()
    cfg = cal_cfg()

    def broken():
        raise RuntimeError("no window")

    mode = CalendarMode(w, cfg, alarms=[], names=formats.ENGLISH, addon_dir="/a", reader=FakeReader(cache),
                        read_polled=broken)
    mode.apply(cfg, [])
    mode.tick(STAMP_NOW)
    mode.tick(T(2026, 11, 26, 10, 5, 34))
    assert stamp_of(w) == "Updated 08:15" and len(errors) == 1


def test_the_label_is_set_only_when_its_text_changes():
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 29)))
    for second in range(5):
        mode.tick(T(2026, 11, 26, 10, 5, second))
    assert w.getControl(g.D_STAMP).named("setLabel") == [("Updated 09:29",)]
    mode.holder["polled"] = polled(T(2026, 11, 26, 9, 59))
    mode.tick(T(2026, 11, 26, 10, 5, 6))
    mode.tick(T(2026, 11, 26, 10, 5, 7))
    assert w.getControl(g.D_STAMP).named("setLabel") == [("Updated 09:29",), ("Updated 09:59",)]


def test_a_poll_never_rebuilds_the_grid():
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 29)))
    mode.tick(STAMP_NOW)
    built, generation = body_calls(w), mode._generation
    mode.holder["polled"] = polled(T(2026, 11, 26, 10, 0), 2)
    mode.tick(T(2026, 11, 26, 10, 5, 34))                                       # same minute: only the stamp changes
    assert stamp_of(w).startswith("Updated 10:00") and body_calls(w) == built and mode._generation == generation
    key_before = mode._body_key(STAMP_NOW)
    mode.holder["polled"] = polled(T(2026, 11, 26, 10, 1), 0)
    assert mode._body_key(STAMP_NOW) == key_before                              # the stamp is not part of the body key


def test_switching_the_view_sets_the_label_of_the_new_view():
    mode, w = stamp_mode("day", live=polled(T(2026, 11, 26, 9, 29)))
    mode.tick(STAMP_NOW)
    mode.apply(cal_cfg(view="week"), [])
    mode.tick(STAMP_NOW)
    assert stamp_of(w, "week") == "Updated 09:29"
    mode.apply(cal_cfg(view="day"), [])                                         # back: the day label is set again
    mode.tick(STAMP_NOW)
    assert w.getControl(g.D_STAMP).named("setLabel")[-1] == ("Updated 09:29",)


def test_a_label_that_failed_is_set_again_on_the_next_tick(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 29)))
    w.getControl(g.D_STAMP).fail.add("setLabel")
    mode.tick(STAMP_NOW)
    assert stamp_of(w) is None
    w.getControl(g.D_STAMP).fail.clear()
    mode.tick(STAMP_NOW)
    assert stamp_of(w) == "Updated 09:29"


def test_the_rest_of_the_header_is_unaffected_by_a_failing_stamp(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)
    mode, w = stamp_mode(live=polled(T(2026, 11, 26, 9, 29)))
    w.getControl(g.D_STAMP).fail.add("setLabel")
    mode.tick(STAMP_NOW)
    assert w.getControl(g.D_TIME).label == "10:05:33"


def test_a_feed_url_never_reaches_the_stamp():
    cache = cache_of(feeds=[{"id": "a", "last_ok": "2026-11-26T08:15:00", "last_error": "<url>"}])
    mode, w = stamp_mode(cache=cache, live=None)
    mode.tick(STAMP_NOW)
    assert "http" not in stamp_of(w) and "<url>" not in stamp_of(w)
