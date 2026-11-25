"""tools/dev_server.py serves the calendar routes with a stub fetcher (no network) and the real poller."""
from __future__ import annotations

import argparse
import http.client
import json
import time
from datetime import date

import pytest

from resources.lib import calendar_cache, ical, ical_fetch
from tests.test_dev_server_music import load_tool


@pytest.fixture
def tool():
    return load_tool()


def args(**over):
    base = dict(seed=False, host="127.0.0.1", port=0, password="dev", calendar_fetch="stub")
    base.update(over)
    return argparse.Namespace(**base)


def test_the_stub_calendar_parses_into_events_around_today(tool):
    result = ical.parse_ics(tool.stub_calendar_text("https://work.example.com/private/TOKEN/basic.ics"), date.today())
    titles = {e["title"] for e in result.events}
    assert {"Lunch (work)", "Dentist (work)", "Holiday (work)", "Trip (work)", "Late call (work)"} <= titles
    assert any(e["all_day"] for e in result.events) and any(not e["all_day"] for e in result.events)
    assert "TOKEN" not in tool.stub_calendar_text("https://work.example.com/private/TOKEN/basic.ics")
    assert result.skipped == 0 and result.warnings == []


def test_the_stub_fetch_behaviours_follow_the_host_name(tool):
    assert tool.stub_fetch("https://good.example.com/a.ics").status == ical_fetch.OK
    assert tool.stub_fetch("https://good.example.com/a.ics", etag="stub-1").status == ical_fetch.NOT_MODIFIED
    assert tool.stub_fetch("https://fail.example.com/a.ics").error == "HTTP 500"
    assert tool.stub_fetch("https://notfound.example.com/a.ics").error == "HTTP 404"
    assert tool.stub_fetch("https://bad.example.com/a.ics").error == "not an iCalendar feed"
    assert tool.stub_fetch("https://slow.example.com/a.ics", should_abort=lambda: True).error == "aborted"


def test_build_wires_the_real_poller_into_the_routes(tool, tmp_path):
    server, _, _ = tool.build(args(), str(tmp_path))
    assert server.calendar_poller.status() == []
    server.calendar_poller.stop()


def test_the_dev_server_answers_the_calendar_routes_end_to_end(tool, tmp_path):
    server, _, _ = tool.build(args(), str(tmp_path))
    server.start()
    server.calendar_poller.start()

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        try:
            conn.request(method, path, body=None if body is None else json.dumps(body),
                         headers={"Authorization": "Bearer dev", "Content-Type": "application/json"})
            r = conn.getresponse()
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
        finally:
            conn.close()

    try:
        status, aod = call("GET", "/api/aod")
        aod["calendar"]["feeds"] = [{"name": "Work", "url": "https://work.example.com/a.ics", "poll_minutes": 15},
                                    {"name": "Broken", "url": "https://fail.example.com/a.ics"}]
        status, saved = call("PUT", "/api/aod", aod)
        assert status == 200
        work_id = saved["calendar"]["feeds"][0]["id"]
        end = time.time() + 5
        rows = []
        while time.time() < end:
            rows = call("GET", "/api/calendar/status")[1]["feeds"]
            if rows[0]["event_count"] and rows[1]["last_error"]:
                break
            time.sleep(0.05)
        assert rows[0]["event_count"] >= 5 and rows[0]["last_error"] is None and rows[0]["last_ok"]
        assert rows[1]["last_error"] == "HTTP 500" and rows[1]["event_count"] == 0
        assert call("POST", "/api/calendar/refresh")[0] == 202
        assert call("POST", "/api/calendar/feeds/%s/refresh" % work_id)[0] == 202
        assert call("POST", "/api/calendar/feeds/nope/refresh")[0] == 404
        end = time.time() + 5
        cache = None
        while time.time() < end:
            cache = calendar_cache.read_cache(calendar_cache.cache_path(str(tmp_path)))
            if cache and cache["events"] and len(cache["feeds"]) == 2:
                break
            time.sleep(0.05)
        assert cache and {f["name"] for f in cache["feeds"]} == {"Work", "Broken"}
        assert calendar_cache.events_for_day(cache, date.today())
    finally:
        server.calendar_poller.stop()
        server.stop()
