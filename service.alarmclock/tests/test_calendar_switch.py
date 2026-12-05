"""Switching the TV calendar view with the remote (1.2.3): the pure cycle (`next_view`), the window-local override
(`ViewOverride`: never saved, dropped when the saved view changes or a preview is up) and CalendarMode.switch (one rebuild,
the header, the timed hint). How the window routes the keys is tested in test_aod_window."""
from __future__ import annotations

import pytest

from resources.lib import ipc, log
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import formats, modes_calendar
from resources.lib.aod.modes_calendar import (ACTION_MOVE_LEFT, ACTION_MOVE_RIGHT, LEFT, RIGHT, CalendarMode,
                                              ViewOverride, direction_for_action, next_view)
from tests.calendar_fakes import FakeWindow
from tests.helpers import T

NOW = T(2026, 11, 14, 18, 30, 5)                                       # a Saturday: the week of Mon 9 .. Sun 15 November


class Clock:
    """The injected monotonic clock of the hint."""

    def __init__(self, start=100.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def cfg(**over):
    out = {"first_day": "mon", "week_numbers": False, "mark_alarm_days": True, "time_format": "24h",
           "show_seconds": True, "view": "day", "feeds": []}
    out.update(over)
    return out


def make(view="day", override=None, clock=None, window=None, **over):
    window = window or FakeWindow()
    clock = clock or Clock()
    config = cfg(view=view, **over)
    mode = CalendarMode(window, config, alarms=[], names=formats.ENGLISH, addon_dir="/addon", override=override,
                        clock=clock)
    mode.apply(config, [])
    mode.clock = clock
    mode.config = config
    return mode, window


def count_rebuilds(mode):
    """The names of the views whose body was rebuilt, in order (the real rebuild still runs)."""
    calls = []
    for name, view in mode._views.items():
        def counting(body, real=view.rebuild, name=name):
            calls.append(name)
            return real(body)

        view.rebuild = counting
    return calls


def shown(window):
    return window.props["calendar_view"]


def hint(window):
    return window.props.get(modes_calendar.HINT_PROPERTY)


# --- the pure cycle ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("current,expect", [("day", "week"), ("week", "month"), ("month", "day")])
def test_right_goes_day_week_month_day(current, expect):
    assert next_view(current, RIGHT) == expect


@pytest.mark.parametrize("current,expect", [("day", "month"), ("month", "week"), ("week", "day")])
def test_left_goes_the_other_way(current, expect):
    assert next_view(current, LEFT) == expect


def test_three_steps_either_way_come_back_to_the_start():
    for start in modes_calendar.VIEWS:
        right = left = start
        for _ in range(3):
            right, left = next_view(right, RIGHT), next_view(left, LEFT)
        assert right == left == start


@pytest.mark.parametrize("current", ["", "Week", None, 3, ["week"], "year"])
def test_an_unknown_current_view_counts_as_the_default_day(current):
    assert next_view(current, RIGHT) == "week" and next_view(current, LEFT) == "month"


@pytest.mark.parametrize("direction", [0, 2, -2, None, "1", True, 1.5])
def test_any_other_direction_changes_nothing(direction):
    assert next_view("week", direction) == "week"
    assert next_view("nonsense", direction) == "day"


def test_the_cycle_holds_every_view_once_and_each_has_a_title():
    assert sorted(modes_calendar.VIEW_CYCLE) == sorted(modes_calendar.VIEWS)
    assert modes_calendar.VIEW_TITLES == {"day": "Day", "week": "Week", "month": "Month"}
    assert (LEFT, RIGHT) == (-1, 1)


def test_kodi_action_ids_map_to_directions():
    assert (ACTION_MOVE_LEFT, ACTION_MOVE_RIGHT) == (1, 2)
    assert direction_for_action(2) == RIGHT and direction_for_action(1) == LEFT


@pytest.mark.parametrize("action_id", [0, 3, 4, 7, 10, 13, 92, -1, None, "2", 2.0, True, False, [2]])
def test_every_other_action_is_not_a_direction(action_id):
    assert direction_for_action(action_id) is None


# --- ViewOverride -----------------------------------------------------------------------------------------------------

def test_without_an_override_the_saved_view_is_shown():
    override = ViewOverride()
    assert not override.active
    assert [override.resolve(v) for v in modes_calendar.VIEWS] == list(modes_calendar.VIEWS)


def test_cycle_sets_an_override_that_resolve_returns_while_the_saved_view_is_unchanged():
    override = ViewOverride()
    assert override.cycle("day", RIGHT) == "week" and override.active
    assert override.resolve("day") == "week"
    assert override.cycle("day", RIGHT) == "month" and override.resolve("day") == "month"


def test_cycling_back_to_the_saved_view_ends_the_override():
    override = ViewOverride()
    override.cycle("day", RIGHT)
    assert override.cycle("day", LEFT) == "day" and not override.active


def test_a_changed_saved_view_drops_the_override_and_the_new_saved_view_wins():
    override = ViewOverride()
    override.cycle("day", RIGHT)                               # showing week, made against a saved "day"
    assert override.resolve("month") == "month" and not override.active
    assert override.resolve("day") == "day"                    # and it does not come back when the saved view returns


def test_a_saved_view_that_changes_to_the_shown_override_is_just_that_view():
    override = ViewOverride()
    override.cycle("day", RIGHT)
    assert override.resolve("week") == "week" and not override.active


def test_a_preview_drops_the_override():
    override = ViewOverride()
    override.cycle("day", RIGHT)
    assert override.resolve("day", previewing=True) == "day" and not override.active
    assert override.resolve("day") == "day"


# --- CalendarMode.switch ----------------------------------------------------------------------------------------------

def test_right_and_left_move_the_view_and_publish_it_to_the_skin():
    mode, w = make("day")
    assert mode.switch(RIGHT, NOW) == "week" and shown(w) == "week"
    assert mode.switch(RIGHT, NOW) == "month" and shown(w) == "month"
    assert mode.switch(RIGHT, NOW) == "day" and shown(w) == "day"
    assert mode.switch(LEFT, NOW) == "month" and shown(w) == "month"
    assert mode.switch(LEFT, NOW) == "week" and shown(w) == "week"


def test_a_bad_direction_is_ignored():
    mode, w = make("day")
    for bad in (0, 2, None, True):
        assert mode.switch(bad, NOW) is None
    assert shown(w) == "day" and hint(w) == ""


def test_a_switch_is_never_written_to_the_config():
    mode, w = make("day")
    saved = dict(mode.config)
    mode.switch(RIGHT, NOW)
    assert mode.config == saved and mode.config["view"] == "day"
    assert modes_calendar.view_name(mode._cfg) == "day"             # the mode's copy of the config is still the saved one


def test_a_switch_draws_the_header_of_the_new_view_at_once():
    mode, w = make("day")
    mode.tick(NOW)
    assert w.getControl(g.W_DATE).label is None
    mode.switch(RIGHT, NOW)                                        # the week view has its own date label
    assert w.getControl(g.W_DATE).label == "9 – 15 November"
    assert w.getControl(g.W_TIME).label == "18:30:05"
    mode.switch(RIGHT, NOW)
    assert w.getControl(g.M_TITLE).label == "November 2026" and w.getControl(g.M_TIME).label == "18:30:05"


def test_a_switch_also_sets_the_updated_label_of_the_new_view():
    window = FakeWindow()
    config = cfg()
    mode = CalendarMode(window, config, alarms=[], names=formats.ENGLISH, addon_dir="/addon", clock=Clock(),
                        read_polled=lambda: ipc.CalendarPolled(T(2026, 11, 14, 9, 29), 0))
    mode.apply(config, [])
    mode.tick(NOW)
    mode.switch(RIGHT, NOW)
    assert window.getControl(g.W_STAMP).label == "Updated 09:29"


def test_exactly_one_rebuild_per_switch_and_none_on_the_ticks_after_it():
    mode, w = make("day")
    rebuilds = count_rebuilds(mode)
    mode.tick(NOW)
    assert rebuilds == ["day"]
    mode.switch(RIGHT, NOW)
    assert rebuilds == ["day", "week"]
    for second in (6, 7, 8, 9):                                    # the tick thread goes on: same minute, same body
        mode.tick(T(2026, 11, 14, 18, 30, second))
    assert rebuilds == ["day", "week"]
    mode.switch(RIGHT, NOW)
    mode.switch(LEFT, NOW)
    assert rebuilds == ["day", "week", "month", "week"]
    mode.tick(T(2026, 11, 14, 18, 30, 10))
    assert len(rebuilds) == 4


def test_switching_before_the_first_tick_still_rebuilds_once():
    mode, w = make("day")
    rebuilds = count_rebuilds(mode)
    mode.switch(LEFT, NOW)
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    assert rebuilds == ["month"]


def test_the_view_name_is_part_of_the_body_key_so_a_switch_alone_would_rebuild():
    mode, w = make("day")
    day_key = mode._body_key(NOW)
    mode._show("week")
    assert mode._body_key(NOW) != day_key and mode._body_key(NOW)[0] == "week"


# --- the hint ---------------------------------------------------------------------------------------------------------

def test_the_hint_shows_the_name_of_the_new_view_then_hides_after_two_seconds():
    clock = Clock(100.0)
    mode, w = make("day", clock=clock)
    assert hint(w) == ""                                           # nothing before a switch
    mode.switch(RIGHT, NOW)
    assert hint(w) == "Week"
    clock.advance(1.5)
    mode.tick(NOW)
    assert hint(w) == "Week"
    clock.advance(0.5)                                             # 2.0 s after the switch
    mode.tick(NOW)
    assert hint(w) == ""


@pytest.mark.parametrize("direction,view,title", [(RIGHT, "day", "Week"), (LEFT, "day", "Month"), (RIGHT, "week", "Month"),
                                                  (RIGHT, "month", "Day"), (LEFT, "week", "Day")])
def test_the_hint_names_the_view_that_is_now_shown(direction, view, title):
    mode, w = make(view)
    mode.switch(direction, NOW)
    assert hint(w) == title


def test_another_switch_while_the_hint_is_up_shows_the_new_name_and_restarts_the_two_seconds():
    clock = Clock(100.0)
    mode, w = make("day", clock=clock)
    mode.switch(RIGHT, NOW)
    clock.advance(1.5)
    mode.switch(RIGHT, NOW)
    assert hint(w) == "Month"
    clock.advance(1.5)                                             # 3.0 s after the first press, 1.5 s after the second
    mode.tick(NOW)
    assert hint(w) == "Month"
    clock.advance(0.5)
    mode.tick(NOW)
    assert hint(w) == ""


def test_the_hint_is_hidden_once_and_not_rewritten_on_every_tick():
    clock = Clock()
    mode, w = make("day", clock=clock)
    mode.switch(RIGHT, NOW)
    clock.advance(5)
    for second in range(6, 12):
        mode.tick(T(2026, 11, 14, 18, 30, second))
    writes = []
    window_set = w.setProperty
    w.setProperty = lambda key, value: (writes.append((key, value)), window_set(key, value))
    mode.tick(T(2026, 11, 14, 18, 30, 12))
    assert writes == []


def test_a_new_mode_clears_a_hint_left_behind_by_an_old_one():
    w = FakeWindow()
    w.props[modes_calendar.HINT_PROPERTY] = "Week"
    make(window=w)
    assert hint(w) == ""


def test_a_failing_property_never_stops_a_switch_and_a_failed_hide_is_retried(monkeypatch):
    monkeypatch.setattr(log, "error", lambda *a: None)

    class Flaky(FakeWindow):
        failing = False

        def setProperty(self, key, value):
            if self.failing and key == modes_calendar.HINT_PROPERTY:
                raise RuntimeError("no window")
            super().setProperty(key, value)

    clock = Clock()
    w = Flaky()
    mode, _ = make("day", clock=clock, window=w)
    mode.switch(RIGHT, NOW)
    assert hint(w) == "Week"
    w.failing = True
    clock.advance(3)
    mode.tick(NOW)                                                 # the hide fails: nothing raises, the hint is still up
    assert hint(w) == "Week"
    w.failing = False
    mode.tick(NOW)                                                 # and the next tick hides it
    assert hint(w) == ""
    w.failing = True
    assert mode.switch(RIGHT, NOW) == "month" and shown(w) == "month"       # a failing hint never blocks the switch


# --- the override against config changes -----------------------------------------------------------------------------------

def test_other_config_changes_keep_the_override():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)
    mode.apply(cfg(view="day", show_seconds=False, time_format="12h", first_day="sun", week_numbers=True,
                   feeds=[{"id": "f1", "name": "Home", "color": "#4FC3F7", "enabled": True}]), [])
    assert shown(w) == "week"


def test_a_config_change_that_repeats_the_saved_view_keeps_the_override():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)
    mode.apply(cfg(view="day"), [])                                # the web UI saved again, same view
    assert shown(w) == "week"


def test_a_changed_saved_view_drops_the_override_and_the_config_wins():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)                                        # week, against a saved "day"
    mode.apply(cfg(view="month"), [])                              # hot reload: the web UI saved "month"
    assert shown(w) == "month"
    mode.switch(RIGHT, NOW)                                        # the remote carries on from the config's view
    assert shown(w) == "day"


def test_a_changed_saved_view_wins_even_when_it_equals_the_shown_override():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)
    mode.apply(cfg(view="week"), [])
    assert shown(w) == "week"
    mode.apply(cfg(view="day"), [])                                # and the old override does not come back
    assert shown(w) == "day"


def test_an_apply_rebuilds_the_body_once_for_the_view_it_shows():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)
    rebuilds = count_rebuilds(mode)
    mode.apply(cfg(view="day", show_seconds=False), [])
    mode.tick(NOW)
    mode.tick(T(2026, 11, 14, 18, 30, 6))
    assert rebuilds == ["week"]


def test_the_override_is_the_windows_so_a_new_calendar_mode_with_it_keeps_the_view():
    override = ViewOverride()
    first, _ = make("day", override=override)
    first.switch(RIGHT, NOW)
    second, w2 = make("day", override=override)                    # the mode was dropped and built again (mode changed)
    assert shown(w2) == "week"
    third, w3 = make("day", override=ViewOverride())               # a new window: the saved view
    assert shown(w3) == "day"


# --- the web preview ------------------------------------------------------------------------------------------------------

def test_while_a_preview_is_up_the_remote_does_nothing_and_the_previewed_view_shows():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)                                        # week
    mode.clock.advance(3)
    mode.tick(NOW)                                                 # the hint of that switch is gone
    mode.apply(cfg(view="day"), [], previewing=True)               # the web UI previews its own (unchanged) view
    assert shown(w) == "day"                                       # the override is dropped: the TV shows the preview
    rebuilds = count_rebuilds(mode)
    assert mode.switch(RIGHT, NOW) is None
    mode.tick(NOW)
    assert shown(w) == "day" and hint(w) == "" and rebuilds == ["day"]


def test_when_the_preview_ends_the_saved_view_shows_and_the_remote_works_again():
    mode, w = make("day")
    mode.switch(RIGHT, NOW)
    mode.apply(cfg(view="month"), [], previewing=True)
    assert shown(w) == "month"
    mode.apply(cfg(view="day"), [], previewing=False)              # the preview lapsed: reload to the saved config
    assert shown(w) == "day"
    assert mode.switch(RIGHT, NOW) == "week" and shown(w) == "week"
