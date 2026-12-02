"""The Claude bridge routes (GET/PUT /api/claude-bridge, POST /api/claude-bridge/test) over a real ApiServer.

The token is write-only: it must be in no answer, no error message and no log line, and no other route may touch the section.
"""
from __future__ import annotations

import json
import threading
import time

import pytest
import xbmc

from resources.lib import bridge_model
from tests.test_api import Rig, aod_cfg

TOKEN = "TOK-s3cret-0123456789abcdef"
URL = "http://192.168.1.20:8787"
SAVED = {"enabled": True, "url": URL, "token": TOKEN, "poll_seconds": 5, "stale_after_seconds": 30}
STATUS = {"polling": "waiting", "display_open": False, "fetching": False, "result": None, "reason": None, "message": None,
          "http_status": None, "last_ok": None, "last_attempt": None, "stale": False, "source": None, "source_code": None,
          "counts": None, "shows": None}
GOOD = {"ok": True, "reason": None, "message": None, "http_status": 200, "source": "ok", "source_code": None,
        "counts": {"working": 2, "needs_you": 1, "idle": 0, "done": 0, "failed": 0, "stopped": 0}, "elapsed_ms": 12}


class FakeClaude:
    def __init__(self):
        self.changed = 0
        self.tests = []
        self.fail_change = False
        self.fail_status = False
        self.fail_test = False
        self.result = dict(GOOD)
        self.entered = threading.Event()
        self.gate = None                                  # an Event the test waits on, to hold a check open

    def status(self):
        if self.fail_status:
            raise RuntimeError("status broke " + TOKEN)
        return dict(STATUS)

    def test(self, url, token):
        self.tests.append((url, token))
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(5)
        if self.fail_test:
            raise RuntimeError("test broke")
        return dict(self.result)

    def config_changed(self):
        self.changed += 1
        if self.fail_change:
            raise RuntimeError("poller broke")


@pytest.fixture
def claude():
    return FakeClaude()


@pytest.fixture
def rig(tmp_path, claude):
    before = set(threading.enumerate())
    r = Rig(tmp_path, claude=claude)
    yield r
    r.server.stop()
    deadline = time.time() + 3
    while time.time() < deadline and [t for t in threading.enumerate() if t not in before and t.is_alive()]:
        time.sleep(0.02)


@pytest.fixture
def lines(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append(msg))
    return seen


def saved(rig):
    return rig.store.get()["claude_bridge"]


def configure(rig, **over):
    body = dict(SAVED, **over)
    r = rig.put("/api/claude-bridge", body)
    assert r.status == 200, r.text
    return r


# --- GET ------------------------------------------------------------------------------------------------------

def test_the_default_settings_and_the_status_of_the_poller(rig):
    r = rig.get("/api/claude-bridge")
    assert r.status == 200
    assert r.json() == {"enabled": False, "url": "", "has_token": False, "poll_seconds": 5, "stale_after_seconds": 30,
                        "status": STATUS}


def test_without_a_poller_the_settings_are_still_readable_and_the_status_is_null(tmp_path):
    r = Rig(tmp_path, claude=None)
    try:
        body = r.get("/api/claude-bridge").json()
        assert body["status"] is None and body["enabled"] is False
        assert r.put("/api/claude-bridge", {"poll_seconds": 7, "stale_after_seconds": 40}).status == 200
        assert r.get("/api/claude-bridge").json()["poll_seconds"] == 7
    finally:
        r.server.stop()


def test_a_poller_whose_status_raises_does_not_take_the_settings_down(rig, claude, lines):
    claude.fail_status = True
    r = rig.get("/api/claude-bridge")
    assert r.status == 200 and r.json()["status"] is None
    assert TOKEN not in r.text and not any(TOKEN in line for line in lines)


def test_a_saved_token_is_reported_only_as_has_token(rig):
    configure(rig)
    body = rig.get("/api/claude-bridge").json()
    assert body["has_token"] is True and "token" not in body and TOKEN not in json.dumps(body)
    assert body["url"] == URL and body["enabled"] is True


# --- PUT: saving ---------------------------------------------------------------------------------------------------

def test_a_full_put_saves_every_field_and_tells_the_poller(rig, claude):
    r = rig.put("/api/claude-bridge", dict(SAVED, poll_seconds=3, stale_after_seconds=20))
    assert r.status == 200
    assert r.json() == {"enabled": True, "url": URL, "has_token": True, "poll_seconds": 3, "stale_after_seconds": 20,
                        "status": STATUS}
    assert saved(rig) == dict(SAVED, poll_seconds=3, stale_after_seconds=20)
    assert claude.changed == 1


def test_the_token_is_in_no_answer(rig):
    r = configure(rig)
    assert TOKEN not in r.text
    for path in ("/api/claude-bridge", "/api/state", "/api/aod", "/api/alarms", "/api/playback", "/api/music"):
        assert TOKEN not in rig.get(path).text, path


def test_put_is_a_merge_only_the_fields_sent_change(rig):
    configure(rig)
    r = rig.put("/api/claude-bridge", {"poll_seconds": 10, "stale_after_seconds": 60})
    assert r.status == 200
    assert saved(rig) == dict(SAVED, poll_seconds=10, stale_after_seconds=60)


def test_omitting_the_token_keeps_the_saved_one(rig):
    configure(rig)
    assert rig.put("/api/claude-bridge", {"enabled": False}).status == 200
    assert saved(rig)["token"] == TOKEN and saved(rig)["enabled"] is False
    assert rig.put("/api/claude-bridge", {"enabled": True}).status == 200 and saved(rig)["token"] == TOKEN


def test_a_new_token_replaces_the_saved_one_and_is_trimmed(rig):
    configure(rig)
    assert rig.put("/api/claude-bridge", {"token": "  another-token-value  "}).status == 200
    assert saved(rig)["token"] == "another-token-value"


def test_clear_token_removes_it_and_has_token_goes_false(rig):
    configure(rig, enabled=False)
    r = rig.put("/api/claude-bridge", {"clear_token": True})
    assert r.status == 200 and r.json()["has_token"] is False and saved(rig)["token"] == ""


def test_clearing_the_token_of_an_enabled_bridge_needs_it_switched_off_in_the_same_request(rig):
    configure(rig)
    r = rig.put("/api/claude-bridge", {"clear_token": True})
    assert r.status == 422 and r.message().startswith("enabled:") and saved(rig)["token"] == TOKEN
    assert rig.put("/api/claude-bridge", {"clear_token": True, "enabled": False}).status == 200
    assert saved(rig)["token"] == "" and saved(rig)["enabled"] is False


def test_clear_token_cannot_be_combined_with_a_token(rig):
    configure(rig, enabled=False)
    r = rig.put("/api/claude-bridge", {"clear_token": True, "token": "another-token-value"})
    assert r.status == 422 and r.message().startswith("token:") and saved(rig)["token"] == TOKEN


@pytest.mark.parametrize("value", [False, 0, 1, "true", None, "yes"])
def test_clear_token_must_be_true_or_false(rig, value):
    configure(rig, enabled=False)
    r = rig.put("/api/claude-bridge", {"clear_token": value})
    if value is False:
        assert r.status == 200 and saved(rig)["token"] == TOKEN
    else:
        assert r.status == 422 and r.message().startswith("clear_token:") and saved(rig)["token"] == TOKEN


@pytest.mark.parametrize("token", ["", "   ", None, 5, True, ["x"], {"a": 1}])
def test_a_token_that_is_empty_or_not_a_string_is_refused_not_read_as_no_change(rig, token):
    configure(rig)
    r = rig.put("/api/claude-bridge", {"token": token})
    assert r.status == 422 and r.message().startswith("token:") and saved(rig)["token"] == TOKEN


@pytest.mark.parametrize("token", ["has space", "tab\there", "café", "x" * 513, "line\nbreak"])
def test_an_invalid_token_is_422_and_the_message_does_not_echo_it(rig, token, lines):
    r = rig.put("/api/claude-bridge", {"token": token, "enabled": False})
    assert r.status == 422 and r.code() == "invalid" and r.message().startswith("claude_bridge.token:")
    assert token not in r.text and len(r.message()) <= 200 and not any(token in line for line in lines)
    assert saved(rig)["token"] == ""


@pytest.mark.parametrize("url", ["ftp://host", "host:8787", "http://u:p@host", "http://host/v1/status", "http://host?x=1",
                                 "http://host#f", "http://", "http://host:0", "http://host:70000", "http://h..x", "x" * 300, 5,
                                 None, ["http://h"]])
def test_an_invalid_url_is_422_with_the_field_path(rig, url):
    r = rig.put("/api/claude-bridge", {"url": url})
    assert r.status == 422 and r.code() == "invalid" and r.message().startswith("claude_bridge.url:")
    assert saved(rig)["url"] == ""


def test_the_url_is_stored_in_its_normal_form(rig):
    assert rig.put("/api/claude-bridge", {"url": "  HTTP://Agents.LAN:8787/  "}).json()["url"] == "http://agents.lan:8787"
    assert rig.put("/api/claude-bridge", {"url": "http://[::1]:8787"}).json()["url"] == "http://[::1]:8787"


@pytest.mark.parametrize("over,path", [
    ({"poll_seconds": 1}, "claude_bridge.poll_seconds"), ({"poll_seconds": 61, "stale_after_seconds": 300}, "claude_bridge.poll_seconds"),
    ({"poll_seconds": "5"}, "claude_bridge.poll_seconds"), ({"poll_seconds": 5.5}, "claude_bridge.poll_seconds"),
    ({"poll_seconds": True}, "claude_bridge.poll_seconds"),
    ({"stale_after_seconds": 9}, "claude_bridge.stale_after_seconds"), ({"stale_after_seconds": 301}, "claude_bridge.stale_after_seconds"),
    ({"poll_seconds": 20, "stale_after_seconds": 30}, "claude_bridge.stale_after_seconds"),
    ({"enabled": "yes"}, "claude_bridge.enabled"), ({"enabled": 1}, "claude_bridge.enabled"),
])
def test_out_of_range_or_mistyped_numbers_and_flags_are_422_naming_the_field(rig, over, path):
    r = rig.put("/api/claude-bridge", over)
    assert r.status == 422 and r.message().startswith(path + ":")
    assert saved(rig) == {"enabled": False, "url": "", "token": "", "poll_seconds": 5, "stale_after_seconds": 30}


def test_the_stale_window_must_be_at_least_twice_the_poll_interval(rig):
    assert rig.put("/api/claude-bridge", {"poll_seconds": 15, "stale_after_seconds": 30}).status == 200
    assert rig.put("/api/claude-bridge", {"poll_seconds": 16}).status == 422
    assert rig.put("/api/claude-bridge", {"poll_seconds": 2, "stale_after_seconds": 10}).status == 200


@pytest.mark.parametrize("body", [{"has_token": True}, {"status": {}}, {"extra": 1}, {"Token": "x"}, {"ENABLED": True}])
def test_an_unknown_field_is_422(rig, body):
    r = rig.put("/api/claude-bridge", body)
    assert r.status == 422 and "unknown field" in r.message()


@pytest.mark.parametrize("raw", [b"[]", b"5", b'"x"', b"null"])
def test_a_body_that_is_not_an_object_is_400(rig, raw):
    assert rig.put("/api/claude-bridge", None, raw=raw).status == 400


def test_a_put_needs_a_json_content_type(rig):
    r = rig.request("PUT", "/api/claude-bridge", raw=b'{"poll_seconds": 5}', headers={"Content-Type": "text/plain"})
    assert r.status == 415


def test_a_refused_put_saves_nothing_and_does_not_wake_the_poller(rig, claude):
    configure(rig)
    changed, before = claude.changed, rig.store.get()
    assert rig.put("/api/claude-bridge", {"poll_seconds": 1}).status == 422
    assert rig.store.get() == before and claude.changed == changed


def test_a_poller_that_raises_when_told_does_not_fail_the_save(rig, claude):
    claude.fail_change = True
    r = rig.put("/api/claude-bridge", SAVED)
    assert r.status == 200 and saved(rig)["token"] == TOKEN and claude.changed == 1


def test_a_put_that_changes_nothing_is_fine_and_idempotent(rig):
    configure(rig)
    before = rig.store.get()
    assert rig.put("/api/claude-bridge", {}).status == 200
    assert rig.store.get() == before


# --- PUT: enabling and the saved token never going to a new address -------------------------------------------------

def test_enabling_needs_a_url_and_a_token(rig):
    for body in ({"enabled": True}, {"enabled": True, "url": URL}, {"enabled": True, "token": TOKEN}):
        r = rig.put("/api/claude-bridge", body)
        assert r.status == 422 and r.message().startswith("enabled:"), body
    assert saved(rig)["enabled"] is False and saved(rig)["url"] == "" and saved(rig)["token"] == ""
    assert rig.put("/api/claude-bridge", {"enabled": True, "url": URL, "token": TOKEN}).status == 200


def test_the_url_and_token_can_be_saved_while_the_bridge_is_off(rig):
    r = rig.put("/api/claude-bridge", {"url": URL, "token": TOKEN})
    assert r.status == 200 and r.json()["enabled"] is False and r.json()["has_token"] is True


def test_clearing_the_url_of_an_enabled_bridge_is_refused_unless_it_is_switched_off(rig):
    configure(rig)
    assert rig.put("/api/claude-bridge", {"url": ""}).status == 422
    assert rig.put("/api/claude-bridge", {"url": "", "enabled": False}).status == 200 and saved(rig)["url"] == ""


def test_changing_the_url_needs_the_token_sent_again(rig, claude):
    configure(rig)
    changed = claude.changed
    r = rig.put("/api/claude-bridge", {"url": "http://192.168.1.99:8787"})
    assert r.status == 422 and r.message().startswith("token:") and TOKEN not in r.text
    assert saved(rig)["url"] == URL and claude.changed == changed
    ok = rig.put("/api/claude-bridge", {"url": "http://192.168.1.99:8787", "token": TOKEN})
    assert ok.status == 200 and saved(rig)["url"] == "http://192.168.1.99:8787"


def test_the_same_address_written_differently_is_not_a_change(rig):
    configure(rig)
    assert rig.put("/api/claude-bridge", {"url": "HTTP://192.168.1.20:8787/"}).status == 200
    assert saved(rig)["url"] == URL and saved(rig)["token"] == TOKEN


def test_changing_the_url_is_fine_when_there_is_no_saved_token_to_leak(rig):
    assert rig.put("/api/claude-bridge", {"url": URL}).status == 200
    assert rig.put("/api/claude-bridge", {"url": "http://192.168.1.99:8787"}).status == 200


def test_changing_the_url_while_clearing_the_token_is_fine(rig):
    configure(rig, enabled=False)
    assert rig.put("/api/claude-bridge", {"url": "http://192.168.1.99:8787", "clear_token": True}).status == 200
    assert saved(rig)["token"] == ""


# --- the section is touched by nothing else ----------------------------------------------------------------------------

def test_put_aod_never_touches_the_section_even_when_the_body_carries_one(rig):
    configure(rig)
    before = saved(rig)
    assert rig.put("/api/aod", aod_cfg()).status == 200
    assert saved(rig) == before
    sneaky = dict(aod_cfg(), claude_bridge={"enabled": False, "url": "http://evil.example:1", "token": "stolen"})
    rig.put("/api/aod", sneaky)                                    # saved or refused, either way the section is untouched
    assert saved(rig) == before


def test_the_other_writers_leave_the_section_alone(rig):
    configure(rig)
    before = saved(rig)
    assert rig.post("/api/alarms", {"time": "06:30", "days": [1]}).status == 201
    assert rig.put("/api/playback", rig.store.get()["playback"]).status == 200
    assert rig.put("/api/music", {"aod_during_music": True, "music_show_now_playing": True,
                                  "music_show_cover_art": False}).status == 200
    assert rig.put("/api/aod", aod_cfg("calendar")).status == 200
    assert rig.request("DELETE", "/api/alarms/a1").status == 204
    assert saved(rig) == before


def test_a_claude_save_leaves_every_other_section_alone(rig):
    before = rig.store.get()
    configure(rig)
    after = rig.store.get()
    after.pop("claude_bridge"), before.pop("claude_bridge")
    assert after == before


def test_state_has_the_section_without_the_token(rig):
    configure(rig)
    section = rig.get("/api/state").json()["config"]["claude_bridge"]
    assert section == {"enabled": True, "url": URL, "poll_seconds": 5, "stale_after_seconds": 30}


def test_the_preview_sent_to_the_tv_carries_nothing_of_the_section(rig):
    configure(rig)
    assert rig.post("/api/aod/preview", {"aod": aod_cfg()}).status == 200
    assert rig.aod.previews and TOKEN not in json.dumps(rig.aod.previews) and "192.168.1.20" not in json.dumps(rig.aod.previews)


def test_no_log_line_holds_the_token(rig, claude, lines):
    configure(rig)
    claude.fail_change = True
    rig.put("/api/claude-bridge", {"poll_seconds": 6})
    rig.put("/api/claude-bridge", {"token": "bad token"})
    rig.post("/api/claude-bridge/test", {})
    claude.fail_test = True
    rig.clock.now += 10
    rig.post("/api/claude-bridge/test", {})
    assert lines and not any(TOKEN in line for line in lines)


# --- POST /api/claude-bridge/test ---------------------------------------------------------------------------------------

def test_without_a_poller_the_test_route_is_503(tmp_path):
    r = Rig(tmp_path, claude=None)
    try:
        resp = r.post("/api/claude-bridge/test", {})
        assert resp.status == 503 and resp.code() == "unavailable"
    finally:
        r.server.stop()


def test_a_test_uses_the_saved_url_and_token_and_returns_the_result(rig, claude):
    configure(rig)
    r = rig.post("/api/claude-bridge/test", {})
    assert r.status == 200 and r.json() == GOOD and claude.tests == [(URL, TOKEN)]
    assert TOKEN not in r.text


def test_a_test_needs_no_body_at_all(rig, claude):
    configure(rig)
    r = rig.request("POST", "/api/claude-bridge/test")
    assert r.status == 200 and claude.tests == [(URL, TOKEN)]


def test_a_failed_check_is_still_a_200_with_the_reason(rig, claude):
    configure(rig)
    claude.result = {"ok": False, "reason": "misdirected_host", "message": bridge_model.explain("misdirected_host", URL),
                     "http_status": 421, "source": None, "source_code": None, "counts": None, "elapsed_ms": 4}
    r = rig.post("/api/claude-bridge/test", {})
    assert r.status == 200 and r.json()["ok"] is False and r.json()["reason"] == "misdirected_host"
    assert "allowedHosts" in r.json()["message"]


def test_a_test_with_a_given_url_and_token_checks_unsaved_values(rig, claude):
    configure(rig)
    r = rig.post("/api/claude-bridge/test", {"url": "HTTP://192.168.1.30:8787/", "token": " another-token-value "})
    assert r.status == 200 and claude.tests == [("http://192.168.1.30:8787", "another-token-value")]
    assert saved(rig) == SAVED                                      # nothing was saved


def test_a_test_with_only_a_token_uses_the_saved_url(rig, claude):
    configure(rig)
    assert rig.post("/api/claude-bridge/test", {"token": "another-token-value"}).status == 200
    assert claude.tests == [(URL, "another-token-value")]


def test_a_test_with_only_the_same_url_uses_the_saved_token(rig, claude):
    configure(rig)
    assert rig.post("/api/claude-bridge/test", {"url": "http://192.168.1.20:8787/"}).status == 200
    assert claude.tests == [(URL, TOKEN)]


def test_the_saved_token_is_never_sent_to_another_address(rig, claude):
    configure(rig)
    r = rig.post("/api/claude-bridge/test", {"url": "http://192.168.1.30:8787"})
    assert r.status == 422 and r.message().startswith("token:") and TOKEN not in r.text and claude.tests == []


def test_a_test_with_nothing_to_ask_says_so_without_asking(rig, claude):
    r = rig.post("/api/claude-bridge/test", {})
    assert r.status == 200 and claude.tests == []
    assert (r.json()["ok"], r.json()["reason"], r.json()["message"]) == (False, "invalid_config", bridge_model.explain("invalid_config"))
    only_url = rig.post("/api/claude-bridge/test", {"url": URL})
    assert only_url.json()["reason"] == "invalid_config" and claude.tests == []


@pytest.mark.parametrize("body,path", [({"url": "ftp://x"}, "url:"), ({"url": 5}, "url:"), ({"token": "has space"}, "token:"),
                                       ({"token": 5}, "token:"), ({"url": URL, "token": "x" * 513}, "token:")])
def test_a_test_with_an_invalid_value_is_422_and_asks_nothing(rig, claude, body, path):
    r = rig.post("/api/claude-bridge/test", body)
    assert r.status == 422 and r.message().startswith(path) and claude.tests == []
    assert "has space" not in r.text and "x" * 513 not in r.text


def test_a_test_with_an_unknown_field_is_422(rig, claude):
    configure(rig)
    r = rig.post("/api/claude-bridge/test", {"url": URL, "enabled": True})
    assert r.status == 422 and "unknown field" in r.message() and claude.tests == []


def test_a_test_body_that_is_not_json_is_refused(rig, claude):
    configure(rig)
    assert rig.request("POST", "/api/claude-bridge/test", raw=b"x", headers={"Content-Type": "text/plain"}).status == 415
    assert rig.request("POST", "/api/claude-bridge/test", raw=b"[]").status == 400
    assert claude.tests == []


def test_two_checks_within_two_seconds_get_a_429_with_retry_after(rig, claude):
    configure(rig)
    assert rig.post("/api/claude-bridge/test", {}).status == 200
    rig.clock.now += 1.5
    r = rig.post("/api/claude-bridge/test", {})
    assert r.status == 429 and r.code() == "rate_limited" and r.headers["Retry-After"] == "1" and len(claude.tests) == 1
    rig.clock.now += 0.5
    assert rig.post("/api/claude-bridge/test", {}).status == 200 and len(claude.tests) == 2


def test_the_gap_counts_from_the_end_of_the_previous_check(rig, claude):
    configure(rig)
    assert rig.post("/api/claude-bridge/test", {}).status == 200
    assert rig.post("/api/claude-bridge/test", {}).status == 429
    assert rig.post("/api/claude-bridge/test", {}).status == 429 and len(claude.tests) == 1


def test_a_check_that_raises_is_a_generic_500_without_the_token_and_still_uses_up_the_gap(rig, claude, lines):
    configure(rig)
    claude.fail_test = True
    r = rig.post("/api/claude-bridge/test", {})
    assert r.status == 500 and TOKEN not in r.text and not any(TOKEN in line for line in lines)
    assert rig.post("/api/claude-bridge/test", {}).status == 429


def test_a_refused_request_does_not_use_up_the_gap(rig, claude):
    configure(rig)
    assert rig.post("/api/claude-bridge/test", {"url": "ftp://x"}).status == 422
    assert rig.post("/api/claude-bridge/test", {"url": "http://192.168.1.30:8787"}).status == 422
    assert rig.post("/api/claude-bridge/test", {}).status == 200


def test_only_one_check_runs_at_a_time(rig, claude):
    configure(rig)
    claude.gate = threading.Event()
    first = {}

    def run():
        first["r"] = rig.post("/api/claude-bridge/test", {})

    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert claude.entered.wait(3)
        second = rig.post("/api/claude-bridge/test", {})
        assert second.status == 409 and second.code() == "busy"
    finally:
        claude.gate.set()
        worker.join(5)
    assert first["r"].status == 200 and len(claude.tests) == 1


def test_a_test_does_not_change_the_saved_settings_or_wake_the_poller(rig, claude):
    configure(rig)
    changed, before = claude.changed, rig.store.get()
    rig.post("/api/claude-bridge/test", {})
    assert rig.store.get() == before and claude.changed == changed
