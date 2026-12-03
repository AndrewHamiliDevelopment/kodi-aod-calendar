"""tools/dev_server.py serves the Claude status routes with a stub poller (no network): the real routes and rules, a fake bridge
whose behaviour is picked by the host name of the address, the token `wrong-token` or the environment variable."""
from __future__ import annotations

import argparse
import http.client
import json
from datetime import datetime

import pytest

from resources.lib import bridge_model
from resources.lib.config import ConfigStore
from tests.test_dev_server_music import load_tool

TOKEN = "tok-SECRET-0123456789"
URL = "http://192.168.1.20:8787"


@pytest.fixture
def tool():
    return load_tool()


def args(**over):
    base = dict(seed=False, host="127.0.0.1", port=0, password="dev", calendar_fetch="stub")
    base.update(over)
    return argparse.Namespace(**base)


def make_store(tmp_path, **section):
    store = ConfigStore(str(tmp_path / "config.json"))
    store.load()
    store.update(lambda cfg: cfg["claude_bridge"].update(section))
    return store


# ---------------------------------------------------------------- scenarios

def test_the_scenario_comes_from_the_host_name_the_magic_token_or_the_environment(tool):
    assert tool.claude_scenario("http://192.168.1.20:8787", TOKEN) == "ok"
    assert tool.claude_scenario("http://bridge.local:8787", TOKEN) == "ok"
    assert tool.claude_scenario("http://unauthorized.bridge.local", TOKEN) == "unauthorized"
    assert tool.claude_scenario("https://TLS.example.com", TOKEN) == "tls"
    assert tool.claude_scenario("http://sourceerror.local", TOKEN) == "sourceerror"
    assert tool.claude_scenario("http://closed.local", TOKEN) == "closed"
    assert tool.claude_scenario(URL, tool.CLAUDE_WRONG_TOKEN) == "unauthorized"
    assert tool.claude_scenario("http://timeout.local", TOKEN, forced="idle") == "idle"          # the environment wins
    assert tool.claude_scenario(URL, TOKEN, forced="nonsense") == "ok"
    assert tool.claude_scenario("", "") == "ok"


def test_every_scenario_answers_with_the_shape_of_the_contract(tool):
    for scenario in tool.CLAUDE_SCENARIOS:
        answer = tool.claude_answer(scenario, 1000.0)
        assert set(answer) == {"ok", "reason", "http_status", "source", "source_code", "counts"}, scenario
        if answer["ok"]:
            assert answer["reason"] is None and answer["source"] in ("ok", "degraded", "off", "error"), scenario
            assert set(answer["counts"]) == set(bridge_model.COUNT_KEYS), scenario
        else:
            assert answer["reason"] in bridge_model.REASONS and answer["counts"] is None, scenario


def test_the_failures_cover_the_codes_a_person_can_fix(tool):
    reasons = {tool.claude_answer(name, 0.0)["reason"] for name in tool.CLAUDE_FAILURES}
    assert {"unauthorized", "forbidden", "misdirected_host", "unreachable", "timeout", "tls_error", "redirect_refused",
            "bad_response", "too_large", "server_error", "rate_limited", "unsupported_version"} <= reasons


def test_a_bridge_whose_source_is_down_answers_ok_with_nothing_to_show(tool):
    for scenario, source in (("sourceerror", "error"), ("sourceoff", "off")):
        answer = tool.claude_answer(scenario, 0.0)
        assert answer["ok"] is True and answer["source"] == source and sum(answer["counts"].values()) == 0
    assert tool.claude_answer("sourceerror", 0.0)["source_code"] == "command_timeout"
    assert tool.claude_answer("degraded", 0.0)["source"] == "degraded"
    assert sum(tool.claude_answer("empty", 0.0)["counts"].values()) == 0
    assert tool.claude_answer("idle", 0.0)["counts"]["idle"] == 3
    assert tool.claude_answer("ok", 0.0)["counts"]["needs_you"] == 1


def test_the_working_count_moves_so_a_refresh_changes_the_page(tool):
    seen = {tool.claude_counts("ok", 15.0 * step)["working"] for step in range(6)}
    assert seen == {2, 3, 4}


# ---------------------------------------------------------------- the fake poller

def test_the_status_follows_the_settings_off_needs_setup_waiting_active(tool, tmp_path):
    now = [1501.0]
    store = make_store(tmp_path)
    poller = tool.FakeClaudePoller(store, clock=lambda: now[0])
    off = poller.status()
    assert off["polling"] == "off" and off["result"] is None and off["counts"] is None and off["shows"] is None
    assert set(off) == {"polling", "display_open", "fetching", "result", "reason", "message", "http_status", "last_ok",
                        "last_attempt", "stale", "source", "source_code", "counts", "shows"}
    store.update(lambda cfg: cfg["claude_bridge"].update(enabled=True))
    setup = poller.status()
    assert setup["polling"] == "needs_setup" and setup["reason"] == "invalid_config" and setup["result"] is None
    assert setup["message"] == bridge_model.explain("invalid_config")
    store.update(lambda cfg: cfg["claude_bridge"].update(url="http://closed.local:8787", token=TOKEN))
    waiting = poller.status()
    assert waiting["polling"] == "waiting" and waiting["display_open"] is False and waiting["result"] == "ok"   # one probe
    store.update(lambda cfg: cfg["claude_bridge"].update(url=URL))
    poller.config_changed()
    active = poller.status()
    assert active["polling"] == "active" and active["display_open"] is True and active["shows"] == "ok"
    assert active["counts"]["working"] == 3 and active["source"] == "ok" and active["http_status"] == 200
    assert active["last_ok"] == active["last_attempt"] == datetime.fromtimestamp(1501.0).replace(microsecond=0).isoformat()
    assert active["stale"] is False and active["message"] is None


def test_it_asks_again_every_poll_seconds_and_not_before(tool, tmp_path):
    now = [1501.0]
    poller = tool.FakeClaudePoller(make_store(tmp_path, enabled=True, url=URL, token=TOKEN, poll_seconds=5), clock=lambda: now[0])
    first = poller.status()
    now[0] += 4
    assert poller.status()["last_attempt"] == first["last_attempt"]
    now[0] += 1
    assert poller.status()["last_attempt"] != first["last_attempt"]


def test_a_transient_failure_keeps_the_old_counts_for_a_while_and_then_goes_offline(tool, tmp_path):
    now = [1501.0]
    store = make_store(tmp_path, enabled=True, url=URL, token=TOKEN, poll_seconds=5, stale_after_seconds=30)
    poller = tool.FakeClaudePoller(store, clock=lambda: now[0])
    assert poller.status()["shows"] == "ok"
    store.update(lambda cfg: cfg["claude_bridge"].update(url="http://timeout.local:8787"))
    poller.config_changed()
    now[0] += 6
    soon = poller.status()
    assert soon["result"] == "error" and soon["reason"] == "timeout" and soon["shows"] == "ok" and soon["stale"] is False
    assert soon["message"] == bridge_model.explain("timeout") and soon["counts"] is not None
    now[0] += 30
    late = poller.status()
    assert late["stale"] is True and late["shows"] == "offline" and late["last_ok"] is not None


def test_a_settings_problem_is_offline_at_once_and_the_421_names_the_host_and_port(tool, tmp_path):
    now = [1501.0]
    store = make_store(tmp_path, enabled=True, url=URL, token=TOKEN)
    poller = tool.FakeClaudePoller(store, clock=lambda: now[0])
    poller.status()
    store.update(lambda cfg: cfg["claude_bridge"].update(url="http://misdirected.local:8787"))
    poller.config_changed()
    bad = poller.status()
    assert bad["reason"] == "misdirected_host" and bad["shows"] == "offline" and bad["http_status"] == 421
    assert "misdirected.local:8787" in bad["message"]


def test_a_bridge_with_no_usable_source_shows_unknown_never_idle(tool, tmp_path):
    poller = tool.FakeClaudePoller(make_store(tmp_path, enabled=True, url="http://sourceerror.local", token=TOKEN), clock=lambda: 1501.0)
    status = poller.status()
    assert status["result"] == "source" and status["shows"] == "source"
    assert status["source"] == "error" and status["source_code"] == "command_timeout"


def test_a_disabled_bridge_forgets_the_old_answer(tool, tmp_path):
    store = make_store(tmp_path, enabled=True, url=URL, token=TOKEN)
    poller = tool.FakeClaudePoller(store, clock=lambda: 1501.0)
    assert poller.status()["last_ok"] is not None
    store.update(lambda cfg: cfg["claude_bridge"].update(enabled=False))
    assert poller.status()["last_ok"] is None


def test_the_test_answer_has_the_shape_of_the_contract_and_never_the_token(tool, tmp_path):
    poller = tool.FakeClaudePoller(make_store(tmp_path), clock=lambda: 1501.0)
    good = poller.test(URL, TOKEN)
    assert good == {"ok": True, "reason": None, "message": None, "http_status": 200, "source": "ok", "source_code": None,
                    "counts": tool.claude_counts("ok", 1501.0), "elapsed_ms": 38}
    bad = poller.test("http://tls.local:8787", TOKEN)
    assert bad["ok"] is False and bad["reason"] == "tls_error" and bad["message"] == bridge_model.explain("tls_error")
    assert bad["source"] is None and bad["counts"] is None
    assert TOKEN not in json.dumps([good, bad, poller.status()])


def test_a_slow_bridge_takes_2_5_seconds(tool, tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr(tool.time, "sleep", lambda seconds: slept.append(seconds))
    poller = tool.FakeClaudePoller(make_store(tmp_path), clock=lambda: 1501.0)
    assert poller.test("http://slow.local:8787", TOKEN)["ok"] is True
    assert slept == [2.5]


def test_an_unknown_environment_scenario_is_ignored(tool, tmp_path):
    poller = tool.FakeClaudePoller(make_store(tmp_path), clock=lambda: 1501.0, forced="nonsense")
    assert poller.test(URL, TOKEN)["ok"] is True


# ---------------------------------------------------------------- through the real routes

def serve(tool, tmp_path):
    server, _, _ = tool.build(args(), str(tmp_path))
    server.start()

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=8)
        try:
            conn.request(method, path, body=None if body is None else json.dumps(body),
                         headers={"Authorization": "Bearer dev", "Content-Type": "application/json"})
            r = conn.getresponse()
            raw = r.read().decode("utf-8")
            return r.status, {k.lower(): v for k, v in r.getheaders()}, json.loads(raw), raw
        finally:
            conn.close()

    return server, call


def test_the_dev_server_answers_the_claude_routes_end_to_end(tool, tmp_path):
    server, call = serve(tool, tmp_path)
    try:
        status, _, body, _ = call("GET", "/api/claude-bridge")
        assert status == 200
        assert body["enabled"] is False and body["url"] == "" and body["has_token"] is False
        assert body["status"]["polling"] == "off"
        raws = []
        status, _, body, raw = call("PUT", "/api/claude-bridge", {"enabled": True, "url": URL, "token": TOKEN})
        raws.append(raw)
        assert status == 200 and body["has_token"] is True and "token" not in body
        assert body["status"]["polling"] == "active" and body["status"]["result"] == "ok" and body["status"]["shows"] == "ok"
        assert body["status"]["counts"]["needs_you"] == 1
        status, _, body, raw = call("GET", "/api/claude-bridge")
        raws.append(raw)
        assert status == 200 and body["status"]["last_ok"] is not None
        # a change of address needs the token again (the real rule), then a failing bridge shows its fixed sentence
        status, _, body, raw = call("PUT", "/api/claude-bridge", {"url": "http://unauthorized.local:8787"})
        raws.append(raw)
        assert status == 422 and "send the token again" in body["error"]["message"]
        status, _, body, raw = call("PUT", "/api/claude-bridge", {"url": "http://unauthorized.local:8787", "token": TOKEN})
        raws.append(raw)
        assert status == 200 and body["status"]["result"] == "error" and body["status"]["reason"] == "unauthorized"
        assert body["status"]["message"] == bridge_model.explain("unauthorized")
        status, _, body, raw = call("PUT", "/api/claude-bridge", {"enabled": False, "clear_token": True})
        raws.append(raw)
        assert status == 200 and body["has_token"] is False and body["enabled"] is False and body["status"]["polling"] == "off"
        status, _, body, raw = call("PUT", "/api/claude-bridge", {"enabled": True})
        assert status == 422 and body["error"]["message"] == "enabled: set the url and the token first"
        assert all(TOKEN not in raw for raw in raws)
    finally:
        server.stop()


def test_the_check_route_through_the_dev_server(tool, tmp_path):
    server, call = serve(tool, tmp_path)
    try:
        status, _, body, _ = call("POST", "/api/claude-bridge/test", {})
        assert status == 200 and body["ok"] is False and body["reason"] == "invalid_config" and body["http_status"] is None
        status, _, body, _ = call("POST", "/api/claude-bridge/test", {"url": URL, "token": TOKEN})
        assert status == 200 and body["ok"] is True and body["source"] == "ok" and body["counts"]["working"] >= 2
        # the real 2 s gap between checks: a second one at once is refused with a Retry-After
        status, headers, body, _ = call("POST", "/api/claude-bridge/test", {"url": URL, "token": TOKEN})
        assert status == 429 and body["error"]["code"] == "rate_limited" and int(headers["retry-after"]) >= 1
    finally:
        server.stop()


def test_a_421_check_names_the_host_and_port_that_were_sent(tool, tmp_path):
    server, call = serve(tool, tmp_path)
    try:
        status, _, body, raw = call("POST", "/api/claude-bridge/test", {"url": "http://misdirected.local:9000", "token": TOKEN})
        assert status == 200 and body["ok"] is False and body["reason"] == "misdirected_host" and body["http_status"] == 421
        assert "misdirected.local:9000" in body["message"] and TOKEN not in raw
    finally:
        server.stop()


def test_a_new_address_check_needs_the_token_in_the_body(tool, tmp_path):
    server, call = serve(tool, tmp_path)
    try:
        assert call("PUT", "/api/claude-bridge", {"enabled": True, "url": URL, "token": TOKEN})[0] == 200
        status, _, body, _ = call("POST", "/api/claude-bridge/test", {"url": "http://192.168.1.21:8787"})
        assert status == 422 and "send the token too" in body["error"]["message"]
    finally:
        server.stop()


def test_the_environment_variable_picks_the_scenario_for_the_whole_run(tool, tmp_path, monkeypatch):
    monkeypatch.setenv(tool.CLAUDE_ENV, "TLS")
    server, call = serve(tool, tmp_path)
    try:
        status, _, body, _ = call("POST", "/api/claude-bridge/test", {"url": URL, "token": TOKEN})
        assert status == 200 and body["reason"] == "tls_error"
        status, _, body, _ = call("PUT", "/api/claude-bridge", {"enabled": True, "url": URL, "token": TOKEN})
        assert status == 200 and body["status"]["reason"] == "tls_error" and body["status"]["shows"] == "offline"
    finally:
        server.stop()
