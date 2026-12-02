"""claude_summary: what is published to the TV (shape, size cap, change detection) and the strict reader."""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from resources.lib import bridge_model as bm
from resources.lib import claude_summary as cs

COUNT_ORDER = ("needs_you", "failed", "working", "done", "idle", "stopped")


def snapshot(source="ok", counts=None, agents=None, code=None):
    body = {"working": 2, "needs_you": 1, "idle": 3, "done": 0, "failed": 0, "stopped": 0}
    body.update(counts or {})
    body["total"] = sum(body.values())
    rows = agents if agents is not None else [
        {"alias": "Home Server", "state": "needs_you"}, {"alias": "Docs", "state": "working"},
        {"alias": "Agent", "state": "working"}, {"alias": "Notes", "state": "idle"}]
    return bm.parse_snapshot({"v": 1, "generatedAt": "2026-12-02T10:15:04.512Z",
                              "sources": {"cli": {"status": source, "lastOkAt": None, "code": code}},
                              "counts": body, "agents": rows, "aged": 0, "truncated": False})


# --- building a summary -----------------------------------------------------------------------------------------

def test_the_count_order_is_the_documented_one():
    assert cs.COUNT_ORDER == COUNT_ORDER and cs.MAX_BYTES == 512 and cs.VERSION == 1


def test_a_healthy_snapshot_becomes_an_ok_summary_with_counts_in_the_documented_order():
    summary = cs.for_snapshot(snapshot())
    assert summary.status == "ok" and summary.why is None and summary.code is None and summary.last_ok is None
    assert summary.counts == (1, 0, 2, 0, 3, 0)
    assert summary.agents == (("Home Server", "needs_you"), ("Docs", "working"), ("Agent", "working"), ("Notes", "idle"))
    assert summary.total == 6 and summary.unnamed == 2
    assert [summary.count(state) for state in COUNT_ORDER] == [1, 0, 2, 0, 3, 0] and summary.count("nonsense") == 0


def test_a_healthy_bridge_with_nothing_running_is_an_ok_summary_of_zeros():
    summary = cs.for_snapshot(snapshot(counts={"working": 0, "needs_you": 0, "idle": 0}, agents=[]))
    assert summary == cs.Summary("ok") and summary.total == 0


def test_a_degraded_source_with_agents_is_ok_with_a_hint():
    summary = cs.for_snapshot(snapshot(source="degraded", code="unrecognised_values"))
    assert summary.status == "ok" and summary.why == "degraded" and summary.code is None and summary.total == 6


def test_a_degraded_source_with_nobody_counted_is_not_idle_but_unknown():
    summary = cs.for_snapshot(snapshot(source="degraded", counts={"working": 0, "needs_you": 0, "idle": 0}, agents=[]))
    assert (summary.status, summary.why, summary.counts, summary.agents) == ("source", "degraded", cs.ZEROS, ())


@pytest.mark.parametrize("source", ["error", "off"])
def test_a_source_without_data_shows_no_agents_even_if_the_bridge_listed_some(source):
    summary = cs.for_snapshot(snapshot(source=source, code="command_timeout" if source == "error" else None))
    assert summary.status == "source" and summary.why == source and summary.counts == cs.ZEROS and summary.agents == ()
    assert summary.code == ("command_timeout" if source == "error" else None)


def test_an_unrecognised_source_status_is_unknown_and_never_idle():
    summary = cs.for_snapshot(snapshot(source="melting"))
    assert (summary.status, summary.why, summary.agents) == ("source", "unknown", ())


def test_the_source_code_is_cleaned_and_dropped_when_empty():
    assert cs.for_snapshot(snapshot(source="error", code="[x]\ncode")).code == "(x) code"
    assert cs.for_snapshot(snapshot(source="error", code="  ")).code is None
    assert cs.for_snapshot(snapshot(source="error", code=None)).code is None


def test_an_offline_summary_keeps_a_known_reason_and_a_valid_stamp_only():
    summary = cs.offline("unreachable", "2026-12-02T10:15")
    assert (summary.status, summary.why, summary.last_ok, summary.counts, summary.agents) == (
        "offline", "unreachable", "2026-12-02T10:15", cs.ZEROS, ())
    assert cs.offline("made_up").why == "bad_response"
    assert cs.offline("timeout", "yesterday").last_ok is None and cs.offline("timeout", 5).last_ok is None
    assert cs.offline("timeout").last_ok is None


@pytest.mark.parametrize("reason", bm.REASONS)
def test_every_failure_code_can_be_published_and_read_back(reason):
    summary = cs.offline(reason, "2026-12-02T10:15")
    assert cs.parse(cs.to_json(summary)) == summary


def test_minute_stamp_is_a_naive_minute_resolution_local_time():
    assert cs.minute_stamp(datetime(2026, 12, 2, 10, 15, 59, 999)) == "2026-12-02T10:15"


def test_equal_inputs_give_equal_summaries_so_change_only_publishing_works():
    assert cs.for_snapshot(snapshot()) == cs.for_snapshot(snapshot())
    assert cs.for_snapshot(snapshot()) != cs.for_snapshot(snapshot(counts={"working": 3}))
    assert cs.for_snapshot(snapshot()) != cs.for_snapshot(snapshot(agents=[{"alias": "Other", "state": "idle"}]))


# --- the JSON ------------------------------------------------------------------------------------------------------

def test_the_json_is_compact_with_a_fixed_key_order_and_no_empty_fields():
    assert cs.to_json(cs.for_snapshot(snapshot())) == (
        '{"v":1,"s":"ok","c":[1,0,2,0,3,0],"a":[["Home Server","needs_you"],["Docs","working"],["Agent","working"],'
        '["Notes","idle"]]}')
    assert cs.to_json(cs.offline("unauthorized")) == '{"v":1,"s":"offline","c":[0,0,0,0,0,0],"a":[],"why":"unauthorized"}'
    assert cs.to_json(cs.offline("timeout", "2026-12-02T10:15")) == (
        '{"v":1,"s":"offline","c":[0,0,0,0,0,0],"a":[],"why":"timeout","t":"2026-12-02T10:15"}')
    assert cs.to_json(cs.for_snapshot(snapshot(source="error", code="command_timeout"))) == (
        '{"v":1,"s":"source","c":[0,0,0,0,0,0],"a":[],"why":"error","code":"command_timeout"}')
    assert cs.to_json(cs.for_snapshot(snapshot(source="degraded"))).endswith('"why":"degraded"}')


def test_a_stamp_is_published_only_with_offline():
    summary = cs.Summary("ok", cs.ZEROS, (), None, None, "2026-12-02T10:15")
    assert '"t"' not in cs.to_json(summary)


def test_the_json_never_exceeds_512_bytes_whatever_the_aliases_are():
    for alias in ("x" * 24, "中" * 24, "\U0001f600" * 24, '"\\' * 12, "é" * 24):
        rows = [{"alias": alias, "state": "idle"}] * 30
        summary = cs.for_snapshot(snapshot(agents=rows))
        text = cs.to_json(summary)
        assert len(text.encode("utf-8")) <= cs.MAX_BYTES, alias
        back = cs.parse(text)
        assert back is not None and back.agents == summary.agents[:len(back.agents)] and back.counts == summary.counts


def test_agents_are_cut_from_the_end_until_it_fits_and_the_urgent_ones_stay():
    rows = [{"alias": "中" * 24, "state": "needs_you"}] + [{"alias": "テ" * 24, "state": "idle"}] * 20
    summary = cs.for_snapshot(snapshot(agents=rows))
    back = cs.parse(cs.to_json(summary))
    assert 1 <= len(back.agents) < len(summary.agents) <= cs.KEEP_AGENTS
    assert back.agents[0][1] == "needs_you" and back.unnamed == back.total - len(back.agents)


def test_a_summary_that_fits_is_published_whole():
    summary = cs.for_snapshot(snapshot())
    assert cs.parse(cs.to_json(summary)) == summary


def test_at_most_keep_agents_rows_are_ever_published():
    rows = [{"alias": "a%d" % i, "state": "idle"} for i in range(40)]
    assert len(cs.parse(cs.to_json(cs.for_snapshot(snapshot(agents=rows)))).agents) == cs.KEEP_AGENTS


def test_the_json_carries_nothing_but_counts_cleaned_aliases_and_codes():
    text = cs.to_json(cs.for_snapshot(snapshot(agents=[{"alias": "Docs", "state": "idle", "id": "SECRET-ID", "cwd": "/home/x",
                                                         "reason": "SECRET-REASON", "since": "SECRET-SINCE"}])))
    assert "SECRET" not in text and "/home" not in text and "id" not in json.loads(text)


# --- the strict reader -----------------------------------------------------------------------------------------------

GOOD = {"v": 1, "s": "ok", "c": [1, 0, 2, 0, 3, 0], "a": [["Docs", "working"]]}


def raw(**over):
    data = dict(GOOD)
    data.update(over)
    return json.dumps({k: v for k, v in data.items() if v is not ...})


def test_a_written_summary_is_read_back_exactly():
    assert cs.parse(raw()) == cs.Summary("ok", (1, 0, 2, 0, 3, 0), (("Docs", "working"),))
    assert cs.parse(raw(why="degraded")).why == "degraded"


@pytest.mark.parametrize("value", [None, "", 5, 1.5, [], {}, b"{}", True, object()])
def test_a_property_that_is_not_text_is_nothing(value):
    assert cs.parse(value) is None


@pytest.mark.parametrize("text", ["not json", "{", "[]", "null", "5", '"s"', "{}", '{"v":1}', "NaN", "\x00", "[" * 5000])
def test_text_that_is_not_a_summary_object_is_nothing(text):
    assert cs.parse(text) is None


def test_an_oversize_property_is_ignored_unparsed():
    padded = raw(a=[["Docs", "working"]]) + " " * 600
    assert len(padded) > cs.MAX_BYTES and cs.parse(padded) is None
    multibyte = '{"v":1,"s":"ok","c":[0,0,0,0,0,0],"a":[["' + "中" * 24 + '","idle"]] }' + " " * 420
    assert len(multibyte) < cs.MAX_BYTES < len(multibyte.encode("utf-8")) and cs.parse(multibyte) is None


@pytest.mark.parametrize("over", [
    {"v": 2}, {"v": 0}, {"v": "1"}, {"v": 1.0}, {"v": True}, {"v": None},
    {"s": "fine"}, {"s": None}, {"s": ["ok"]},
    {"c": [1, 0, 2, 0, 3]}, {"c": [1, 0, 2, 0, 3, 0, 0]}, {"c": "x"}, {"c": None}, {"c": [1, 0, 2, 0, 3, -1]},
    {"c": [1, 0, 2, 0, 3, 10000]}, {"c": [1, 0, 2, 0, 3, 1.5]}, {"c": [1, 0, 2, 0, 3, True]}, {"c": [1, 0, 2, 0, 3, "0"]},
    {"a": {}}, {"a": "x"}, {"a": None}, {"a": [["Docs"]]}, {"a": [["Docs", "working", "x"]]}, {"a": ["Docs"]},
    {"a": [["Docs", "teleporting"]]}, {"a": [[5, "idle"]]}, {"a": [["Docs", 5]]}, {"a": [["", "idle"]]},
    {"a": [["x" * 25, "idle"]]}, {"a": [["[B]x", "idle"]]}, {"a": [["a\nb", "idle"]]}, {"a": [["a  b", "idle"]]},
    {"a": [[" a", "idle"]]}, {"a": [["a​b", "idle"]]}, {"a": [["Docs", "idle"]] * 13},
    {"why": 5}, {"why": "Degraded"}, {"why": "bad why"}, {"why": "x" * 40}, {"why": "unreachable"},
    {"code": "x"}, {"t": "2026-12-02T10:15"}, {"extra": 1},
])
def test_a_summary_that_is_not_exactly_what_to_json_writes_is_nothing(over):
    assert cs.parse(raw(**over)) is None


@pytest.mark.parametrize("missing", ["v", "s", "c", "a"])
def test_each_required_key_is_required(missing):
    assert cs.parse(raw(**{missing: ...})) is None


def test_only_ok_carries_counts_and_agents():
    assert cs.parse(raw(s="source", why="error")) is None                                     # counts and agents set
    assert cs.parse(raw(s="source", why="error", c=[0] * 6, a=[])) is not None
    assert cs.parse(raw(s="offline", why="timeout", a=[["Docs", "idle"]], c=[0] * 6)) is None
    assert cs.parse(raw(s="offline", why="timeout", c=[0, 0, 1, 0, 0, 0], a=[])) is None


def test_why_must_fit_the_status():
    empty = {"c": [0] * 6, "a": []}
    assert cs.parse(raw(s="offline", **empty)) is None                                        # a reason is required
    assert cs.parse(raw(s="offline", why="degraded", **empty)) is None                        # not a failure code
    assert cs.parse(raw(s="offline", why="made_up", **empty)) is None
    assert cs.parse(raw(s="source", **empty)) is None
    assert cs.parse(raw(s="source", why="timeout", **empty)) is None                          # not a source status
    assert cs.parse(raw(s="source", why="unknown", **empty)).why == "unknown"
    assert cs.parse(raw(why="error")) is None                                                 # ok allows only "degraded"


def test_code_is_for_a_source_problem_only_and_must_be_clean():
    empty = {"c": [0] * 6, "a": [], "s": "source", "why": "error"}
    assert cs.parse(raw(code="command_timeout", **empty)).code == "command_timeout"
    for bad in ("", None, 5, "x" * 33, "[b]", "a\nb"):
        assert cs.parse(raw(code=bad, **empty)) is None, bad
    assert cs.parse(raw(code="command_timeout")) is None                                      # on an ok summary
    assert cs.parse(raw(s="offline", why="timeout", code="x", c=[0] * 6, a=[])) is None


@pytest.mark.parametrize("stamp,good", [
    ("2026-12-02T10:15", True), ("2026-02-30T10:15", False), ("2026-12-02T24:00", False), ("2026-12-02T10:15:00", False),
    ("2026-12-02 10:15", False), ("2026-12-02T10:15Z", False), ("", False), (None, False), (5, False),
])
def test_the_stamp_must_be_a_real_naive_minute_and_only_with_offline(stamp, good):
    parsed = cs.parse(raw(s="offline", why="timeout", c=[0] * 6, a=[], t=stamp))
    assert (parsed is not None) is good
    if good:
        assert parsed.last_ok == stamp


def test_unicode_aliases_survive_the_round_trip():
    summary = cs.Summary("ok", (0, 0, 1, 0, 0, 0), (("ホーム 中文", "working"), ("café", "idle")))
    assert cs.parse(cs.to_json(summary)) == summary


def test_parse_never_raises_on_hostile_input():
    for text in ["\ud800", '{"v":1,"s":"ok","c":[0,0,0,0,0,0],"a":[["\\ud800","idle"]]}', "9" * 400, '{"v":' + "9" * 300 + "}",
                 '{"v":1,"s":"ok","c":[' + "9" * 400 + ',0,0,0,0,0],"a":[]}']:
        assert cs.parse(text) is None
