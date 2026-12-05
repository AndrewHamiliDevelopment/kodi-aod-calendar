"""The Claude status strip: the plan (pure) and the controller that applies it to the window's controls (spec 16.9)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from resources.lib import bridge_model
from resources.lib.aod import status_strip
from resources.lib.aod.status_strip import StatusStrip, StripView, plan_strip
from resources.lib.claude_summary import COUNT_ORDER, Summary

NOW = datetime(2026, 12, 3, 12, 0, 30)


def counts(**by_state):
    return tuple(by_state.get(name, 0) for name in COUNT_ORDER)


def ok(agents=(), why=None, **by_state):
    return Summary("ok", counts(**by_state), tuple(agents), why)


def offline(reason, last_ok=None):
    return Summary("offline", why=reason, last_ok=last_ok)


def source(why="error", code=None):
    return Summary("source", why=why, code=code)


def lines(summary, now=NOW):
    view = plan_strip(summary, now)
    return view.main, view.detail


# --- hidden ----------------------------------------------------------------------------------------------------

def test_the_hidden_view_is_all_empty():
    assert StripView() == StripView(False, "", "", "", "")


@pytest.mark.parametrize("value", [None, "", "x", {}, 5, ("ok", counts())])
def test_no_summary_is_hidden(value):
    assert plan_strip(value, NOW) == StripView()


def test_an_unknown_status_is_hidden():
    assert plan_strip(Summary("weird"), NOW) == StripView()


# --- ok: wording of the counts ---------------------------------------------------------------------------------

@pytest.mark.parametrize("by_state, expected", [
    (dict(needs_you=1, working=2), "Claude: 1 needs you · 2 working"),      # the example of the design
    (dict(needs_you=1), "Claude: 1 needs you"),
    (dict(needs_you=2), "Claude: 2 needs you"),                                   # one wording for one and for many
    (dict(failed=1), "Claude: 1 failed"),
    (dict(working=3), "Claude: 3 working"),
    (dict(done=1), "Claude: 1 done"),
    (dict(idle=4), "Claude: 4 idle"),
    (dict(needs_you=1, failed=2, working=3), "Claude: 1 needs you · 2 failed"),  # the third no longer fits
    (dict(failed=1, working=2, done=3, idle=4), "Claude: 1 failed · 2 working"),
    (dict(done=1, idle=2), "Claude: 1 done · 2 idle"),
])
def test_ok_counts_are_most_urgent_first_and_zero_counts_are_left_out(by_state, expected):
    assert lines(ok(**by_state))[0] == expected


def test_the_order_is_needs_you_failed_working_done_idle_whatever_the_input_order():
    main = lines(ok(idle=1, done=1, working=1, failed=1, needs_you=1))[0]
    assert main.startswith("Claude: 1 needs you")
    # drop the head one by one: the next in urgency leads
    assert lines(ok(idle=1, done=1, working=1, failed=1))[0].startswith("Claude: 1 failed")
    assert lines(ok(idle=1, done=1, working=1))[0].startswith("Claude: 1 working")
    assert lines(ok(idle=1, done=1))[0].startswith("Claude: 1 done")


def test_no_agent_at_all_with_an_ok_source_is_idle():
    assert lines(ok()) == ("Claude: idle", "")


def test_stopped_agents_are_named_only_when_nothing_else_is_left():
    assert lines(ok(stopped=3))[0] == "Claude: 3 stopped"
    assert lines(ok(stopped=3, working=1))[0] == "Claude: 1 working"
    assert lines(ok(stopped=3, idle=1))[0] == "Claude: 1 idle"


def test_whole_segments_that_do_not_fit_are_dropped_least_urgent_first_never_cut_in_half():
    main = lines(ok(needs_you=9999, failed=9999, working=9999, done=9999, idle=9999))[0]
    assert len(main) <= status_strip.MAX_CHARS
    assert main == "Claude: 9999 needs you · 9999 failed" or main == "Claude: 9999 needs you"
    assert not main.endswith(" ") and "..." not in main


def test_the_most_urgent_segment_is_always_shown():
    assert lines(ok(needs_you=9999))[0] == "Claude: 9999 needs you"


def test_every_main_line_fits_the_budget():
    for by_state in (dict(needs_you=9999, failed=9999), dict(failed=9999, working=9999, done=9999),
                     dict(idle=9999, done=9999), dict(stopped=9999)):
        assert len(lines(ok(**by_state))[0]) <= status_strip.MAX_CHARS


# --- ok: colors --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("by_state, color", [
    (dict(needs_you=1, working=2), status_strip.AMBER),
    (dict(needs_you=1, failed=1), status_strip.AMBER),
    (dict(failed=1, working=1), status_strip.RED),
    (dict(working=1, idle=1), status_strip.WHITE),
    (dict(done=1), status_strip.QUIET),
    (dict(idle=2), status_strip.QUIET),
    (dict(), status_strip.QUIET),
    (dict(stopped=2), status_strip.QUIET),
])
def test_the_main_line_is_colored_by_urgency(by_state, color):
    assert plan_strip(ok(**by_state), NOW).color == color


def test_urgent_states_are_brighter_than_the_quiet_and_unknown_ones():
    def alpha(argb):
        return int(argb[:2], 16)
    assert alpha(status_strip.AMBER) == alpha(status_strip.RED) == alpha(status_strip.WHITE) == 0xFF
    assert alpha(status_strip.QUIET) < 0xFF and alpha(status_strip.DIM) < alpha(status_strip.QUIET)
    assert plan_strip(offline("unreachable"), NOW).color == status_strip.DIM
    assert plan_strip(source(), NOW).color == status_strip.DIM


def test_every_color_is_an_eight_digit_hex_argb():
    for name in ("AMBER", "RED", "WHITE", "QUIET", "DIM", "DETAIL_DIM"):
        value = getattr(status_strip, name)
        assert len(value) == 8 and int(value, 16) >= 0 and value == value.upper(), name


# --- ok: the second line names the agents that need you ---------------------------------------------------------

def test_the_agents_that_need_you_are_named_on_the_second_line_in_the_urgent_color():
    view = plan_strip(ok([("Home Server", "needs_you"), ("Docs", "working")], needs_you=1, working=1), NOW)
    assert view.detail == "Home Server" and view.detail_color == view.color == status_strip.AMBER


def test_several_names_are_joined_and_only_those_that_need_you_appear():
    agents = [("A", "needs_you"), ("B", "needs_you"), ("C", "failed"), ("D", "working")]
    assert lines(ok(agents, needs_you=2, failed=1, working=1))[1] == "A, B"


def test_names_that_do_not_fit_become_a_count():
    agents = [("Agent%02d" % i, "needs_you") for i in range(12)]
    detail = lines(ok(agents, needs_you=12))[1]
    assert detail == "Agent00, Agent01, Agent02 +9" and len(detail) <= status_strip.MAX_CHARS


def test_agents_counted_but_not_listed_are_added_to_the_plus_count():
    assert lines(ok([("A", "needs_you")], needs_you=3))[1] == "A +2"


def test_a_longest_alias_with_the_biggest_count_still_fits_the_budget():
    assert bridge_model.ALIAS_MAX + len(" +9999") <= status_strip.MAX_CHARS
    detail = lines(ok([("x" * bridge_model.ALIAS_MAX, "needs_you")], needs_you=9999))[1]
    assert detail == "x" * bridge_model.ALIAS_MAX + " +9998" and len(detail) <= status_strip.MAX_CHARS


def test_no_name_is_known_means_an_empty_second_line():
    view = plan_strip(ok(needs_you=2), NOW)
    assert view.detail == "" and view.detail_color == status_strip.DETAIL_DIM


def test_a_failed_agent_is_counted_but_not_named():
    assert lines(ok([("Docs", "failed")], failed=1)) == ("Claude: 1 failed", "")


def test_a_degraded_source_with_agents_is_a_hint_on_the_second_line():
    view = plan_strip(ok([("Agent", "working")], why="degraded", working=1), NOW)
    assert view.main == "Claude: 1 working" and view.detail == "bridge source degraded"
    assert view.detail_color == status_strip.DETAIL_DIM
    assert plan_strip(ok(why="degraded", working=1), NOW).color == status_strip.WHITE      # not an error: no color change


def test_names_win_over_the_degraded_hint():
    view = plan_strip(ok([("Docs", "needs_you")], why="degraded", needs_you=1), NOW)
    assert view.detail == "Docs"


# --- source: never idle -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("why, detail", [
    ("error", "bridge source error"), ("off", "bridge source is off"), ("degraded", "bridge source degraded"),
    ("unknown", "no data from the bridge")])
def test_a_source_without_data_is_unknown_never_idle_and_never_zero_counts(why, detail):
    view = plan_strip(source(why, code="command_timeout"), NOW)
    assert view.main == "Claude: status unknown" and view.detail == detail
    assert view.color == status_strip.DIM and view.visible
    text = (view.main + " " + view.detail).lower()
    assert "idle" not in text and "0 " not in text and "working" not in text


def test_an_unlisted_source_reason_still_says_unknown():
    assert plan_strip(Summary("source", why="whatever"), NOW).detail == "no data from the bridge"
    assert plan_strip(Summary("source"), NOW).main == "Claude: status unknown"


def test_the_bridge_failure_code_is_never_shown():
    view = plan_strip(source("error", code="command_timeout"), NOW)
    assert "command_timeout" not in view.main + view.detail and "timeout" not in view.main + view.detail


# --- offline ------------------------------------------------------------------------------------------------------

SETTINGS_REASONS = ("unauthorized", "forbidden", "misdirected_host", "unsupported_version", "invalid_config",
                    "redirect_refused", "tls_error")


@pytest.mark.parametrize("reason", SETTINGS_REASONS)
def test_a_settings_problem_says_check_bridge_settings(reason):
    assert lines(offline(reason)) == ("Claude: offline", "check bridge settings")


@pytest.mark.parametrize("reason, phrase", [
    ("unreachable", "unreachable"), ("timeout", "no answer"), ("server_error", "bridge error"),
    ("rate_limited", "rate limited"), ("bad_response", "unexpected answer"), ("too_large", "answer too large")])
def test_a_transient_failure_names_its_reason_briefly(reason, phrase):
    assert lines(offline(reason)) == ("Claude: offline", phrase)


def test_an_unknown_reason_gets_a_generic_phrase():
    assert lines(Summary("offline", why="made_up")) == ("Claude: offline", "no usable answer")


def test_every_failure_code_of_the_bridge_has_a_phrase_that_fits():
    for reason in bridge_model.REASONS:
        detail = plan_strip(offline(reason), NOW).detail
        assert detail and len(detail) <= status_strip.MAX_CHARS, reason
        if reason in bridge_model.CONFIG_REASONS:
            assert detail == "check bridge settings", reason


def test_the_settings_reasons_include_every_config_reason_and_the_certificate_error():
    assert set(bridge_model.CONFIG_REASONS) <= status_strip.SETTINGS_REASONS
    assert set(SETTINGS_REASONS) == status_strip.SETTINGS_REASONS


def test_the_last_good_answer_is_shown_when_there_is_room():
    assert lines(offline("unreachable", "2026-12-03T10:15"))[1] == "unreachable · last ok 10:15"
    assert lines(offline("timeout", "2026-12-03T09:05"))[1] == "no answer · last ok 09:05"


def test_an_older_answer_is_shown_as_days():
    assert lines(offline("unreachable", "2026-12-02T23:59"))[1] == "unreachable · last ok yesterday"
    assert lines(offline("unreachable", "2026-12-01T10:15"))[1] == "unreachable · last ok 2 days ago"
    assert lines(offline("timeout", "2026-11-03T10:15"))[1] == "no answer · last ok 30 days ago"


@pytest.mark.parametrize("stamp", [None, "", "garbage", "2026-12-03", "2026-12-03T25:00", "2026-12-03T12:01",
                                   "2026-12-04T10:00", "2026-01-01T10:00"])
def test_a_missing_future_or_ancient_time_is_left_out(stamp):
    assert lines(offline("unreachable", stamp))[1] == "unreachable"


def test_the_time_is_dropped_when_the_line_would_not_fit():
    detail = lines(offline("bad_response", "2026-12-03T10:15"))[1]
    assert len(detail) <= status_strip.MAX_CHARS
    assert lines(offline("unauthorized", "2026-12-03T10:15"))[1] == "check bridge settings"
    assert lines(offline("server_error", "2026-11-03T10:15"))[1] == "bridge error"        # "30 days ago" does not fit


def test_the_last_good_time_uses_the_given_now_not_the_wall_clock():
    assert lines(offline("timeout", "2026-12-03T10:15"), now=datetime(2026, 12, 4, 0, 5))[1] == \
        "no answer · last ok yesterday"


def test_offline_is_never_idle_or_counts():
    for reason in bridge_model.REASONS:
        text = " ".join(lines(offline(reason, "2026-12-03T10:15"))).lower()
        assert "idle" not in text and "working" not in text and "needs you" not in text, reason


# --- label safety ---------------------------------------------------------------------------------------------------

HOSTILE = ["[COLOR red]boo[/COLOR]", "$INFO[Window.Property(x)]", "a\nb\tc\x00d", "‮evil", "zero​width",
           "[B]" * 30, "$LOCALIZE[1]", "]]][[[", "  spaced   out  ", "\ud800lone", "\x1b[31mred"]


def _clean_of_markup(text):
    assert "[" not in text and "]" not in text
    assert all(ch.isprintable() for ch in text), repr(text)
    assert "  " not in text and text == text.strip()


@pytest.mark.parametrize("alias", HOSTILE)
def test_a_hostile_alias_cannot_put_markup_or_control_characters_into_a_label(alias):
    # even a summary that skipped the parser (a test double, a future writer) is cleaned again on the way to the label
    view = plan_strip(ok([(alias, "needs_you")], needs_you=1), NOW)
    for text in (view.main, view.detail):
        _clean_of_markup(text)


def test_the_brackets_of_an_alias_become_parentheses_like_the_music_band():
    assert lines(ok([("[B]x[/B]", "needs_you")], needs_you=1))[1] == "(B)x(/B)"


def test_an_alias_that_is_empty_after_cleaning_is_not_shown():
    assert lines(ok([("​​", "needs_you")], needs_you=1))[1] == ""


def test_an_oversize_alias_is_cut_to_the_contract_length():
    detail = lines(ok([("z" * 500, "needs_you")], needs_you=1))[1]
    assert detail == "z" * bridge_model.ALIAS_MAX


def test_no_line_of_any_state_exceeds_the_budget_or_holds_markup():
    summaries = [ok(needs_you=9999, failed=9999, working=9999, done=9999, idle=9999, stopped=9999),
                 ok([("w" * 24, "needs_you")] * 12, needs_you=9999, why="degraded"),
                 source("unknown"), offline("unreachable", "2026-12-03T10:15"), offline("made_up")]
    for summary in summaries:
        view = plan_strip(summary, NOW)
        for text in (view.main, view.detail):
            assert len(text) <= status_strip.MAX_CHARS
            _clean_of_markup(text)


def test_the_text_never_holds_a_url_a_token_or_a_host():
    for reason in bridge_model.REASONS:
        text = " ".join(lines(offline(reason, "2026-12-03T10:15"))).lower()
        for needle in ("http", "token", "://", "192.", "host", "allowedhosts", ":8787"):
            assert needle not in text, (reason, needle)


# --- size / geometry constants --------------------------------------------------------------------------------------

def test_the_text_budget_matches_the_width_and_the_longest_wording_the_design_names_fits():
    assert status_strip.MAX_CHARS == status_strip.WIDTH // status_strip.CHAR_PX
    assert len("Claude: 1 needs you · 2 working") <= status_strip.MAX_CHARS
    assert len("Claude: 12 needs you · 3 failed") <= status_strip.MAX_CHARS
    assert lines(ok(needs_you=1, working=12))[0] == "Claude: 1 needs you · 12 working"
    assert lines(ok(needs_you=12, failed=3))[0] == "Claude: 12 needs you · 3 failed"


def test_the_strip_sits_inside_the_safe_area_below_y_930_and_mirrors_the_band():
    from resources.lib.aod import music_band
    s = status_strip
    assert s.LEFT >= 96 and s.LEFT + s.WIDTH <= 1824
    assert s.MAIN_TOP >= 930 and s.DETAIL_TOP + s.LINE_HEIGHT <= 1026
    assert (s.MAIN_TOP, s.DETAIL_TOP, s.LINE_HEIGHT) == (music_band.TITLE_TOP, music_band.LINE_TOP, music_band.LINE_HEIGHT)
    assert s.LEFT >= music_band.TEXT_LEFT + music_band.TEXT_WIDTH + 100            # a wide gap to the band, never touching


def test_the_ids_do_not_collide_with_the_music_band_or_the_calendar():
    from resources.lib.aod import music_band
    ids = {status_strip.ID_GROUP, status_strip.ID_MAIN, status_strip.ID_DETAIL}
    assert len(ids) == 3
    assert not ids & {music_band.ID_GROUP, music_band.ID_COVER, music_band.ID_TITLE, music_band.ID_LINE}
    assert not ids & set(range(9000, 9400)) and not ids & set(range(9500, 12000))


# --- the controller ---------------------------------------------------------------------------------------------------

class FakeControl:
    def __init__(self):
        self.calls = []

    def setLabel(self, text, font=None, textColor=None, **kw):
        self.calls.append(("setLabel", text, textColor))


class FakeWindow:
    def __init__(self):
        self.controls = {status_strip.ID_MAIN: FakeControl(), status_strip.ID_DETAIL: FakeControl()}
        self.props = {}
        self.prop_calls = []

    def getControl(self, cid):
        return self.controls[cid]

    def setProperty(self, key, value):
        self.prop_calls.append((key, value))
        self.props[key] = value

    def label_calls(self):
        return [(cid, c) for cid, ctl in self.controls.items() for c in ctl.calls]


class Rig:
    def __init__(self, summary=None, now=NOW):
        self.window = FakeWindow()
        self.summary, self.reads, self.now = summary, 0, now
        self.strip = StatusStrip(self.window, self.read, lambda: self.now)

    def read(self):
        self.reads += 1
        if isinstance(self.summary, Exception):
            raise self.summary
        return self.summary

    def tick(self, ringing=False):
        self.strip.tick(ringing)


BUSY = ok([("Docs", "needs_you")], needs_you=1, working=2)


def test_a_fresh_strip_with_nothing_published_touches_nothing():
    rig = Rig(None)
    for _ in range(3):
        rig.tick()
    assert rig.window.prop_calls == [] and rig.window.label_calls() == [] and rig.reads == 3


def test_a_summary_is_drawn_into_both_labels_and_the_property_is_set():
    rig = Rig(BUSY)
    rig.tick()
    assert rig.window.props == {"claude_strip": "true"}
    assert rig.window.controls[status_strip.ID_MAIN].calls == [
        ("setLabel", "Claude: 1 needs you · 2 working", status_strip.AMBER)]
    assert rig.window.controls[status_strip.ID_DETAIL].calls == [("setLabel", "Docs", status_strip.AMBER)]


def test_the_labels_are_written_before_the_property_shows_the_group():
    order = []
    rig = Rig(BUSY)
    for cid, ctl in rig.window.controls.items():
        ctl.setLabel = lambda *a, _cid=cid, **k: order.append(("label", _cid))
    rig.window.setProperty = lambda k, v: order.append(("prop", v))
    rig.tick()
    assert order[-1] == ("prop", "true") and {o[0] for o in order[:-1]} == {"label"}


def test_an_unchanged_summary_makes_no_control_call_at_all():
    rig = Rig(BUSY)
    rig.tick()
    labels, props = len(rig.window.label_calls()), len(rig.window.prop_calls)
    for _ in range(10):
        rig.tick()
    assert len(rig.window.label_calls()) == labels and len(rig.window.prop_calls) == props
    assert rig.reads == 11                               # it is read on every tick, drawn only on change


def test_an_equal_but_new_summary_object_is_not_redrawn():
    rig = Rig(ok([("Docs", "needs_you")], needs_you=1))
    rig.tick()
    n = len(rig.window.label_calls())
    rig.summary = ok([("Docs", "needs_you")], needs_you=1)
    rig.tick()
    assert len(rig.window.label_calls()) == n


def test_a_change_of_text_redraws_only_the_label_that_changed():
    rig = Rig(ok([("Docs", "needs_you")], needs_you=1))
    rig.tick()
    rig.summary = ok([("Docs", "needs_you")], needs_you=1, working=1)
    rig.tick()
    assert [c[1] for c in rig.window.controls[status_strip.ID_MAIN].calls] == ["Claude: 1 needs you",
                                                                               "Claude: 1 needs you · 1 working"]
    assert len(rig.window.controls[status_strip.ID_DETAIL].calls) == 1


def test_a_change_of_color_alone_redraws_the_label():
    rig = Rig(ok(working=1))
    rig.tick()
    rig.summary = ok(working=1, why="degraded")             # same main line and color, new second line
    rig.tick()
    assert len(rig.window.controls[status_strip.ID_MAIN].calls) == 1
    assert len(rig.window.controls[status_strip.ID_DETAIL].calls) == 2
    rig.summary = ok(failed=1)
    rig.tick()
    assert rig.window.controls[status_strip.ID_MAIN].calls[-1] == ("setLabel", "Claude: 1 failed", status_strip.RED)


def test_the_property_going_away_hides_the_strip_and_drops_the_property_once():
    rig = Rig(BUSY)
    rig.tick()
    rig.summary = None
    rig.tick()
    rig.tick()
    assert rig.window.props["claude_strip"] == "" and rig.window.prop_calls == [("claude_strip", "true"),
                                                                              ("claude_strip", "")]


def test_returning_after_a_gap_draws_the_labels_again_only_if_the_text_differs():
    rig = Rig(BUSY)
    rig.tick()
    n = len(rig.window.label_calls())
    rig.summary = None
    rig.tick()
    rig.summary = BUSY
    rig.tick()
    assert len(rig.window.label_calls()) == n and rig.window.props["claude_strip"] == "true"
    rig.summary = None
    rig.tick()
    rig.summary = offline("unreachable")
    rig.tick()
    assert rig.window.controls[status_strip.ID_MAIN].calls[-1] == ("setLabel", "Claude: offline", status_strip.DIM)


def test_ringing_hides_the_strip_without_reading_and_it_comes_back():
    rig = Rig(BUSY)
    rig.tick()
    reads = rig.reads
    rig.tick(ringing=True)
    assert rig.window.props["claude_strip"] == "" and rig.reads == reads
    labels = len(rig.window.label_calls())
    rig.tick(ringing=False)
    assert rig.window.props["claude_strip"] == "true" and len(rig.window.label_calls()) == labels


def test_ringing_with_nothing_published_touches_nothing():
    rig = Rig(None)
    rig.tick(ringing=True)
    assert rig.window.prop_calls == []


def test_reset_draws_the_current_view_again_after_the_window_was_rebuilt():
    rig = Rig(BUSY)
    rig.tick()
    rig.window.props.clear()
    for ctl in rig.window.controls.values():
        ctl.calls.clear()
    rig.strip.reset()
    assert rig.window.props == {"claude_strip": "true"}
    assert rig.window.controls[status_strip.ID_MAIN].calls[0][1] == "Claude: 1 needs you · 2 working"
    assert rig.window.controls[status_strip.ID_DETAIL].calls[0][1] == "Docs"


def test_reset_of_a_hidden_strip_clears_the_property():
    rig = Rig(None)
    rig.tick()
    rig.strip.reset()
    assert rig.window.props == {"claude_strip": ""}


def test_a_failing_read_is_a_hidden_strip_not_an_exception():
    rig = Rig(RuntimeError("property read failed"))
    rig.tick()
    assert rig.window.prop_calls == []
    rig.summary = BUSY
    rig.tick()
    assert rig.window.props["claude_strip"] == "true"


def test_a_failing_control_is_logged_once_and_retried_on_the_next_tick(monkeypatch):
    errors = []
    monkeypatch.setattr(status_strip.log, "error", lambda *a: errors.append(a))
    rig = Rig(BUSY)
    good = rig.window.controls[status_strip.ID_MAIN]
    del rig.window.controls[status_strip.ID_MAIN]
    for _ in range(3):
        rig.tick()
    assert len(errors) == 1                                          # one line, not one per tick
    assert rig.window.controls[status_strip.ID_DETAIL].calls         # the other label was still drawn
    rig.window.controls[status_strip.ID_MAIN] = good
    rig.tick()
    assert good.calls and good.calls[0][1].startswith("Claude: 1 needs you")


def test_a_failing_property_write_is_retried(monkeypatch):
    monkeypatch.setattr(status_strip.log, "error", lambda *a: None)
    rig = Rig(BUSY)
    real = rig.window.setProperty
    rig.window.setProperty = lambda k, v: (_ for _ in ()).throw(RuntimeError("no property"))
    rig.tick()
    assert "claude_strip" not in rig.window.props
    rig.window.setProperty = real
    rig.tick()
    assert rig.window.props["claude_strip"] == "true"


def test_a_planner_failure_never_raises_out_of_the_tick(monkeypatch):
    monkeypatch.setattr(status_strip.log, "error", lambda *a: None)
    monkeypatch.setattr(status_strip, "plan_strip", lambda *a: (_ for _ in ()).throw(ValueError("boom")))
    Rig(BUSY).tick()


def test_the_offline_last_ok_follows_the_clock_of_the_tick():
    rig = Rig(offline("unreachable", "2026-12-03T10:15"))
    rig.tick()
    assert rig.window.controls[status_strip.ID_DETAIL].calls[-1][1] == "unreachable · last ok 10:15"
    rig.now = datetime(2026, 12, 4, 0, 1)
    rig.tick()
    assert rig.window.controls[status_strip.ID_DETAIL].calls[-1][1] == "unreachable · last ok yesterday"


# --- the module obeys the choke-point rules and holds no network or thread --------------------------------------------

def test_the_module_reads_the_property_only_through_the_injected_reader_and_starts_nothing():
    text = Path(status_strip.__file__).read_text(encoding="utf-8")
    for needle in ("import threading", "import socket", "urllib", "xbmc", "getProperty", "Thread(", "time.sleep"):
        assert needle not in text, needle
