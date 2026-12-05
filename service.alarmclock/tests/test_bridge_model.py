"""bridge_model: failure codes and sentences, the snapshot parser (tolerant of unknown fields) and the text guard."""
from __future__ import annotations

import copy

import pytest

from resources.lib import bridge_model as bm

TOKEN = "TOK-s3cret-0123456789abcdef"


def doc(**over):
    base = {
        "v": 1, "generatedAt": "2026-12-02T10:15:04.512Z",
        "sources": {"cli": {"status": "ok", "lastOkAt": "2026-12-02T10:15:04.512Z", "code": None}},
        "counts": {"working": 1, "needs_you": 1, "idle": 1, "done": 0, "failed": 0, "stopped": 0, "total": 3},
        "agents": [
            {"id": "m7Vd3WqL9aKx4Hc2JrE0Ty", "alias": "Docs", "source": "cli", "kind": "interactive", "state": "idle",
             "reason": None, "since": "2026-12-02T09:40:02.000Z"},
            {"id": "k3J9xQ2mT7wR1vZb8LpN4A", "alias": "Home Server", "source": "cli", "kind": "interactive",
             "state": "needs_you", "reason": "permission", "since": "2026-12-02T10:11:40.000Z"},
            {"id": "Zp0uB5eYcD2hF8nS6tQ1Xg", "alias": "Agent", "source": "cli", "kind": "background", "state": "working",
             "reason": None, "since": "2026-12-02T10:02:11.250Z"},
        ],
        "aged": 0, "truncated": False,
    }
    base.update(over)
    return base


# --- the codes ------------------------------------------------------------------------------------------------

def test_the_reason_codes_are_the_documented_stable_set():
    assert set(bm.REASONS) == {
        "unauthorized", "forbidden", "misdirected_host", "rate_limited", "server_error", "unreachable", "timeout",
        "bad_response", "too_large", "unsupported_version", "redirect_refused", "aborted", "invalid_config", "tls_error"}
    assert len(set(bm.REASONS)) == len(bm.REASONS)


def test_config_reasons_are_the_ones_the_user_has_to_fix_and_auth_reasons_are_a_subset():
    assert set(bm.CONFIG_REASONS) == {"unauthorized", "forbidden", "misdirected_host", "unsupported_version",
                                      "redirect_refused", "invalid_config"}
    assert set(bm.AUTH_REASONS) == {"unauthorized", "forbidden"} <= set(bm.CONFIG_REASONS)
    assert set(bm.CONFIG_REASONS) <= set(bm.REASONS)


@pytest.mark.parametrize("reason", bm.REASONS)
def test_every_reason_has_a_fixed_sentence(reason):
    text = bm.explain(reason, "http://192.168.1.20:8787")
    assert isinstance(text, str) and len(text) > 10 and text != bm.explain("no_such_reason")


def test_a_421_sentence_names_the_host_and_port_that_was_sent():
    text = bm.explain("misdirected_host", "http://192.168.1.20:8787")
    assert "allowedHosts" in text and "192.168.1.20:8787" in text and "http://" not in text
    assert "agents.lan" in bm.explain("misdirected_host", "https://agents.lan")
    assert "written in the URL" in bm.explain("misdirected_host")           # no URL known


def test_explain_never_contains_user_info_or_a_path_even_for_an_odd_url():
    text = bm.explain("misdirected_host", "http://user:hunter2@h.lan:1/secret/path?token=abc")
    assert "hunter2" not in text and "secret" not in text and "token=abc" not in text and "h.lan:1" in text


def test_explain_of_nothing_is_nothing_and_an_unknown_code_gets_a_generic_sentence():
    assert bm.explain(None) is None
    assert bm.explain("whatever") == "The check failed."


# --- clean_text -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Home Server", "Home Server"),
    ("  a   b \t c\n", "a b c"),
    ("a\x00b\x1bc\x7fd", "a b c d"),
    ("line\r\nbreak", "line break"),
    ("[COLOR red]x[/COLOR]", "(COLOR red)x(/COLOR)"),
    ("$INFO[System.Time]", "$INFO(System.Time)"),
    ("zero​width", "zero width"),
    ("rtl‮flip", "rtl flip"),
    ("lone\ud800surrogate", "lone surrogate"),
    ("café テ", "café テ"),
    ("", ""),
])
def test_clean_text_keeps_printable_text_and_neutralises_the_rest(raw, expected):
    assert bm.clean_text(raw, 40) == expected


@pytest.mark.parametrize("value", [None, 5, 1.5, True, [], {}, b"bytes"])
def test_clean_text_of_a_non_string_is_empty(value):
    assert bm.clean_text(value, 10) == ""


def test_clean_text_cuts_to_the_limit_and_never_leaves_a_trailing_space():
    assert bm.clean_text("a" * 100, 24) == "a" * 24
    assert bm.clean_text("abc defgh", 4) == "abc"                           # "abc " is trimmed
    assert bm.clean_text("x" * 100000, 24) == "x" * 24                      # an absurd input is bounded work


def test_clean_text_output_is_always_printable_and_has_no_brackets():
    nasty = "".join(chr(c) for c in list(range(0, 300)) + [0xD800, 0xDFFF, 0x2028, 0x202E, 0xFEFF, 0x10FFFF])
    out = bm.clean_text(nasty, 200)
    assert out.isprintable() and "[" not in out and "]" not in out and len(out) <= 200


# --- parse_snapshot ---------------------------------------------------------------------------------------------

def test_a_healthy_document_is_parsed_into_counts_agents_and_the_source():
    snap = bm.parse_snapshot(doc())
    assert snap.counts == {"working": 1, "needs_you": 1, "idle": 1, "done": 0, "failed": 0, "stopped": 0}
    assert snap.total == 3 and snap.source == "ok" and snap.source_code is None
    assert snap.generated_at == "2026-12-02T10:15:04.512Z"
    assert snap.agents == [("Home Server", "needs_you"), ("Agent", "working"), ("Docs", "idle")]


def test_agents_are_ordered_by_state_priority_whatever_order_the_bridge_used():
    rows = [{"alias": a, "state": s} for a, s in [("i", "idle"), ("s", "stopped"), ("w1", "working"), ("d", "done"),
                                                  ("f", "failed"), ("n1", "needs_you"), ("w2", "working"), ("n2", "needs_you")]]
    agents = bm.parse_snapshot(doc(agents=rows)).agents
    assert [a for a, _ in agents] == ["n1", "n2", "f", "w1", "w2", "d", "i", "s"]      # stable inside a state


def test_unknown_fields_states_and_rows_are_ignored():
    d = doc(future_field={"x": [1, 2]}, agents=[
        {"alias": "A", "state": "needs_you", "new_key": 1}, {"alias": "B", "state": "teleporting"}, "text", 5, None,
        {"alias": "C"}, {"state": ["idle"]}, {"alias": "D", "state": "working"}])
    d["sources"]["cli"]["new"] = 1
    d["sources"]["cloud"] = {"status": "error"}
    d["counts"]["new_state"] = 7
    snap = bm.parse_snapshot(d)
    assert snap.agents == [("A", "needs_you"), ("D", "working")] and snap.source == "ok"
    assert snap.counts == {"working": 1, "needs_you": 1, "idle": 1, "done": 0, "failed": 0, "stopped": 0}


def test_a_missing_or_blank_alias_becomes_agent():
    snap = bm.parse_snapshot(doc(agents=[{"state": "idle"}, {"alias": "  \x00 ", "state": "idle"}, {"alias": 7, "state": "idle"}]))
    assert [a for a, _ in snap.agents] == ["Agent", "Agent", "Agent"]


def test_aliases_are_cut_to_24_characters_and_neutralised():
    snap = bm.parse_snapshot(doc(agents=[{"alias": "[B]" + "x" * 50, "state": "idle"}]))
    assert snap.agents == [("(B)" + "x" * 21, "idle")] and len(snap.agents[0][0]) == bm.ALIAS_MAX == 24


@pytest.mark.parametrize("status", ["ok", "degraded", "off", "error"])
def test_the_four_source_statuses_pass_through(status):
    d = doc()
    d["sources"]["cli"] = {"status": status, "lastOkAt": None, "code": "command_timeout" if status == "error" else None}
    snap = bm.parse_snapshot(d)
    assert snap.source == status and snap.source_code == ("command_timeout" if status == "error" else None)


@pytest.mark.parametrize("cli", [{"status": "melting"}, {"status": None}, {"status": 5}, {}, "ok", None, [], {"status": ["ok"]}])
def test_an_unrecognised_source_is_unknown_not_ok(cli):
    d = doc()
    d["sources"]["cli"] = cli
    assert bm.parse_snapshot(d).source == "unknown"


def test_a_source_map_without_cli_is_unknown():
    assert bm.parse_snapshot(doc(sources={})).source == "unknown"
    assert bm.parse_snapshot(doc(sources={"other": {"status": "ok"}})).source == "unknown"


def test_the_source_code_is_cleaned_and_capped():
    d = doc()
    d["sources"]["cli"] = {"status": "error", "code": "[evil]\n" + "c" * 100}
    code = bm.parse_snapshot(d).source_code
    assert code == "(evil) " + "c" * 25 and len(code) == bm.CODE_MAX == 32


def test_counts_are_clamped_and_must_be_non_negative_integers():
    d = doc()
    d["counts"]["working"] = 10 ** 12
    assert bm.parse_snapshot(d).counts["working"] == bm.MAX_COUNT == 9999
    for bad in (-1, 1.5, "1", None, True, [1], {"a": 1}):
        broken = doc()
        broken["counts"]["idle"] = bad
        with pytest.raises(bm.ShapeError):
            bm.parse_snapshot(broken)


def test_a_count_key_that_is_missing_is_not_read_as_zero():
    for key in bm.COUNT_KEYS:
        d = doc()
        del d["counts"][key]
        with pytest.raises(bm.ShapeError):
            bm.parse_snapshot(d)


@pytest.mark.parametrize("data", [
    None, [], "x", 5, True, {}, {"v": 1}, {"v": 1, "sources": {}, "counts": {}},
    {"v": "1", "sources": {}, "counts": {}, "agents": []}, {"v": 1.0, "sources": {}, "counts": {}, "agents": []},
    {"v": True, "sources": {}, "counts": {}, "agents": []}, {"v": 0, "sources": {}, "counts": {}, "agents": []},
    {"v": -1, "sources": {}, "counts": {}, "agents": []}, {"sources": {}, "counts": {}, "agents": []},
])
def test_documents_that_are_not_a_v1_status_are_a_shape_error(data):
    with pytest.raises(bm.ShapeError):
        bm.parse_snapshot(data)


@pytest.mark.parametrize("key,bad", [("sources", []), ("sources", "x"), ("sources", None), ("counts", []), ("counts", None),
                                     ("agents", {}), ("agents", None), ("agents", "x")])
def test_a_wrongly_typed_top_level_key_is_a_shape_error(key, bad):
    with pytest.raises(bm.ShapeError):
        bm.parse_snapshot(doc(**{key: bad}))


@pytest.mark.parametrize("version", [2, 3, 99])
def test_a_newer_major_version_is_its_own_error_and_a_kind_of_shape_error(version):
    with pytest.raises(bm.VersionError):
        bm.parse_snapshot(doc(v=version))
    assert issubclass(bm.VersionError, bm.ShapeError)


def test_the_version_is_checked_before_the_rest_so_a_v2_document_of_any_shape_is_unsupported_not_bad():
    with pytest.raises(bm.VersionError):
        bm.parse_snapshot({"v": 2})


def test_only_the_first_rows_are_looked_at_and_only_a_few_are_kept():
    rows = [{"alias": "a%d" % i, "state": "idle"} for i in range(bm.MAX_ROWS + 50)]
    snap = bm.parse_snapshot(doc(agents=rows))
    assert len(snap.agents) == bm.KEEP_AGENTS and snap.agents[0] == ("a0", "idle")


def test_an_empty_agents_array_is_a_valid_document():
    snap = bm.parse_snapshot(doc(agents=[], counts={k: 0 for k in bm.COUNT_KEYS}))
    assert snap.agents == [] and snap.total == 0 and snap.source == "ok"


@pytest.mark.parametrize("stamp,kept", [
    ("2026-12-02T10:15:04.512Z", True), ("2026-12-02T10:15:04Z", True), ("", False), (None, False), (5, False),
    ("yesterday", False), ("2026-12-02T10:15:04.512Z; evil", False), ("2026-12-02T10:15:04.512Z\r\nX: y", False),
    ("x" * 41, False), ("2026-12-02", False), ("2026/12/02T10:15:04Z", False),
])
def test_the_generation_stamp_is_kept_only_when_it_looks_like_one(stamp, kept):
    expected = stamp if kept else None
    assert bm.clean_stamp(stamp) == expected
    assert bm.parse_snapshot(doc(generatedAt=stamp)).generated_at == expected


def test_parsing_does_not_change_the_input_and_the_snapshot_holds_no_reference_to_it():
    d = doc()
    before = copy.deepcopy(d)
    snap = bm.parse_snapshot(d)
    assert d == before
    d["counts"]["working"] = 99
    d["agents"].clear()
    assert snap.counts["working"] == 1 and len(snap.agents) == 3


def test_a_snapshot_repr_shows_neither_aliases_nor_codes():
    d = doc()
    d["sources"]["cli"] = {"status": "error", "code": "command_not_found"}
    text = repr(bm.parse_snapshot(d))
    assert "Home Server" not in text and "command_not_found" not in text and "total=3" in text


def test_host_port_is_only_the_host_and_port():
    assert bm.host_port("http://192.168.1.20:8787") == "192.168.1.20:8787"
    assert bm.host_port("https://agents.lan") == "agents.lan"
    assert bm.host_port("http://[::1]:8787") == "[::1]:8787"
    assert bm.host_port("http://u:p@h.lan:1/x?y") == "h.lan:1" and bm.host_port(None) == ""
