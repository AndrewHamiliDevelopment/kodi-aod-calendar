"""The calendar routes (status, refresh) and the feeds inside PUT /api/aod, over a real ApiServer."""
from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timedelta

import pytest

from resources.lib import calendar_cache
from resources.lib.ical_fetch import OK, FetchResult
from resources.lib.ical_poller import CalendarPoller
from tests.test_api import Rig, aod_cfg

SECRET = "TOKEN-b00c0ffee"
URL = "https://cal.example.com/private/%s/basic.ics" % SECRET
ICS = ("BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:1\nSUMMARY:Standup\nDTSTART:20261126T100000Z\n"
       "DTEND:20261126T101500Z\nEND:VEVENT\nEND:VCALENDAR\n")


class FakeCalendar:
    def __init__(self):
        self.refreshed = []
        self.changed = 0
        self.fail = False

    def status(self):
        return [{"id": "x", "name": "X", "color": "#4FC3F7", "enabled": True, "poll_minutes": 30, "last_ok": None,
                 "last_error": None, "event_count": 0, "next_poll": None, "fetching": False}]

    def refresh(self, feed_id=None):
        self.refreshed.append(feed_id)
        return ["x"] if feed_id else ["x", "y"]

    def config_changed(self):
        self.changed += 1
        if self.fail:
            raise RuntimeError("poller broke")


def feed(**over):
    base = {"name": "Work", "url": URL}
    base.update(over)
    return base


def aod_with_feeds(*feeds, **calendar):
    cfg = aod_cfg()
    cfg["calendar"] = dict(cfg["calendar"], feeds=list(feeds), **calendar)
    return cfg


@pytest.fixture
def cal():
    return FakeCalendar()


@pytest.fixture
def rig(tmp_path, cal):
    before = set(threading.enumerate())
    r = Rig(tmp_path, calendar=cal)
    yield r
    r.server.stop()
    deadline = time.time() + 3
    while time.time() < deadline and [t for t in threading.enumerate() if t not in before and t.is_alive()]:
        time.sleep(0.02)


def saved_feeds(rig):
    return rig.store.get()["aod"]["calendar"]["feeds"]


# --- feeds through PUT /api/aod -----------------------------------------------------------------------------

def test_put_aod_saves_feeds_assigns_ids_colors_and_normalises_the_url(rig):
    r = rig.put("/api/aod", aod_with_feeds(feed(url="webcal://cal.example.com/a.ics"), feed(name="Home")))
    assert r.status == 200
    feeds = r.json()["calendar"]["feeds"]
    assert [f["url"] for f in feeds] == ["https://cal.example.com/a.ics", URL]
    assert feeds[0]["id"] and feeds[1]["id"] and feeds[0]["id"] != feeds[1]["id"]
    assert feeds[0]["color"] != feeds[1]["color"] and all(f["enabled"] and f["poll_minutes"] == 30 for f in feeds)
    assert saved_feeds(rig) == feeds
    assert rig.get("/api/aod").json()["calendar"]["feeds"] == feeds
    assert rig.get("/api/state").json()["config"]["aod"]["calendar"]["feeds"] == feeds
    assert r.json()["calendar"]["view"] == "day"


def test_put_aod_keeps_the_ids_the_client_sends(rig):
    first = rig.put("/api/aod", aod_with_feeds(feed())).json()["calendar"]["feeds"][0]
    again = rig.put("/api/aod", aod_with_feeds(dict(first, name="Renamed"))).json()["calendar"]["feeds"]
    assert again[0]["id"] == first["id"] and again[0]["name"] == "Renamed"


@pytest.mark.parametrize("over,path", [
    ({"poll_minutes": 14}, "aod.calendar.feeds[1].poll_minutes"),
    ({"poll_minutes": 1441}, "aod.calendar.feeds[1].poll_minutes"),
    ({"poll_minutes": "30"}, "aod.calendar.feeds[1].poll_minutes"),
    ({"color": "#FFB000"}, "aod.calendar.feeds[1].color"),
    ({"color": "red"}, "aod.calendar.feeds[1].color"),
    ({"url": "ftp://cal.example.com/%s.ics" % SECRET}, "aod.calendar.feeds[1].url"),
    ({"url": ""}, "aod.calendar.feeds[1].url"),
    ({"name": ""}, "aod.calendar.feeds[1].name"),
    ({"name": "x" * 61}, "aod.calendar.feeds[1].name"),
    ({"enabled": "yes"}, "aod.calendar.feeds[1].enabled"),
    ({"id": "a/b"}, "aod.calendar.feeds[1].id"),
])
def test_invalid_feeds_are_422_with_the_field_path_and_nothing_is_saved(rig, cal, over, path):
    before = rig.store.get()
    r = rig.put("/api/aod", aod_with_feeds(feed(), feed(**dict(over, name=over.get("name", "Second")))))
    assert r.status == 422 and r.code() == "invalid" and r.message().startswith(path + ":")
    assert SECRET not in r.text and len(r.message()) <= 200
    assert rig.store.get() == before
    assert cal.changed == 0                                                    # the poller is only told about a saved config


def test_the_minimum_poll_interval_is_15_minutes_and_enforced_on_the_server(rig):
    assert rig.put("/api/aod", aod_with_feeds(feed(poll_minutes=15))).status == 200
    r = rig.put("/api/aod", aod_with_feeds(feed(poll_minutes=14)))
    assert r.status == 422 and "between 15 and 1440" in r.message()
    assert saved_feeds(rig)[0]["poll_minutes"] == 15


def test_at_most_eight_feeds(rig):
    assert rig.put("/api/aod", aod_with_feeds(*[feed(name="F%d" % i) for i in range(8)])).status == 200
    r = rig.put("/api/aod", aod_with_feeds(*[feed(name="F%d" % i) for i in range(9)]))
    assert r.status == 422 and r.message().startswith("aod.calendar.feeds:") and len(saved_feeds(rig)) == 8


def test_a_view_is_day_week_or_month(rig):
    for view in ("day", "week", "month"):
        assert rig.put("/api/aod", aod_with_feeds(view=view)).json()["calendar"]["view"] == view


def test_an_unknown_view_is_422(rig):
    r = rig.put("/api/aod", aod_with_feeds(view="year"))
    assert r.status == 422 and r.message().startswith("aod.calendar.view:")


def test_a_put_without_view_or_feeds_keeps_the_stored_ones(rig):
    rig.put("/api/aod", aod_with_feeds(feed(), view="month"))
    stored = saved_feeds(rig)
    old_style = aod_cfg()                                                      # what an editor without the feeds sends
    del old_style["calendar"]["feeds"], old_style["calendar"]["view"]
    old_style["calendar"]["first_day"] = "sun"
    r = rig.put("/api/aod", old_style)
    assert r.status == 200 and r.json()["calendar"]["feeds"] == stored
    assert r.json()["calendar"]["view"] == "month" and r.json()["calendar"]["first_day"] == "sun"
    no_calendar = aod_cfg()
    del no_calendar["calendar"]
    assert rig.put("/api/aod", no_calendar).json()["calendar"]["feeds"] == stored
    assert rig.put("/api/aod", aod_with_feeds()).json()["calendar"]["feeds"] == []        # an explicit empty list clears


def test_put_aod_tells_the_poller_and_a_failing_poller_does_not_fail_the_save(rig, cal):
    assert rig.put("/api/aod", aod_with_feeds(feed())).status == 200 and cal.changed == 1
    cal.fail = True
    assert rig.put("/api/aod", aod_with_feeds(feed(), feed(name="Two"))).status == 200 and cal.changed == 2
    assert len(saved_feeds(rig)) == 2


def test_the_preview_sent_to_the_tv_carries_no_feed_url(rig):
    r = rig.post("/api/aod/preview", {"aod": aod_with_feeds(feed(), view="month")})
    assert r.status == 200
    shown = rig.aod.previews[0]["calendar"]
    assert shown["view"] == "month" and len(shown["feeds"]) == 1 and "url" not in shown["feeds"][0]
    assert SECRET not in str(rig.aod.previews)
    assert saved_feeds(rig) == []                                              # a preview never saves


# --- GET /api/calendar/status ---------------------------------------------------------------------------------------

def test_status_returns_the_feed_list(rig, cal):
    r = rig.get("/api/calendar/status")
    assert r.status == 200 and r.json() == {"feeds": cal.status()}


def test_routes_need_the_password(rig):
    for method, path in (("GET", "/api/calendar/status"), ("POST", "/api/calendar/refresh"),
                         ("POST", "/api/calendar/feeds/abc/refresh")):
        assert rig.request(method, path, auth=False).status == 401


def test_routes_answer_503_without_a_poller(tmp_path):
    rig = Rig(tmp_path)
    try:
        assert rig.get("/api/calendar/status").status == 503
        assert rig.post("/api/calendar/refresh").status == 503
        assert rig.post("/api/calendar/feeds/abc/refresh").code() == "unavailable"
        assert rig.put("/api/aod", aod_with_feeds(feed())).status == 200       # saving feeds does not need the poller
    finally:
        rig.server.stop()


# --- refresh ----------------------------------------------------------------------------------------------------------

def test_refresh_all_answers_202_and_asks_the_poller(rig, cal):
    r = rig.post("/api/calendar/refresh")
    assert r.status == 202 and r.json() == {"ok": True, "queued": 2} and cal.refreshed == [None]


def test_refresh_one_feed(rig, cal):
    feed_id = rig.put("/api/aod", aod_with_feeds(feed())).json()["calendar"]["feeds"][0]["id"]
    r = rig.post("/api/calendar/feeds/%s/refresh" % feed_id)
    assert r.status == 202 and r.json() == {"ok": True, "queued": 1} and cal.refreshed == [feed_id]


def test_refresh_of_an_unknown_feed_is_404_and_does_not_reach_the_poller(rig, cal):
    rig.put("/api/aod", aod_with_feeds(feed()))
    r = rig.post("/api/calendar/feeds/nope/refresh")
    assert r.status == 404 and r.code() == "not_found" and "nope" not in r.text
    assert cal.refreshed == []


@pytest.mark.parametrize("bad", ["..", "%2e%2e", "a%2Fb", "%00"])
def test_odd_ids_never_reach_the_handler(rig, cal, bad):
    assert rig.post("/api/calendar/feeds/%s/refresh" % bad).status in (404, 400)
    assert cal.refreshed == []


def test_refresh_of_a_disabled_feed_is_409(rig, cal):
    feed_id = rig.put("/api/aod", aod_with_feeds(feed(enabled=False))).json()["calendar"]["feeds"][0]["id"]
    r = rig.post("/api/calendar/feeds/%s/refresh" % feed_id)
    assert r.status == 409 and r.code() == "feed_disabled" and cal.refreshed == []


# --- end to end with the real poller -------------------------------------------------------------------------------------

class EndToEnd:
    def __init__(self, tmp_path):
        self.t = 1000.0
        self.fetches = []

        def fetch(url, etag=None, last_modified=None, should_abort=None):
            self.fetches.append(url)
            return FetchResult(OK, ICS)

        self.rig = None
        self.cache_path = str(tmp_path / calendar_cache.CACHE_FILE)
        self.poller = CalendarPoller(lambda: self.rig.store.get()["aod"]["calendar"]["feeds"], self.cache_path,
                                     fetch=fetch, mono=lambda: self.t, wall=lambda: datetime(2026, 11, 26, 9, 0) + timedelta(seconds=self.t - 1000),
                                     spawn=lambda job: job())
        self.rig = Rig(tmp_path, calendar=self.poller)


def test_feeds_edited_over_the_api_reach_the_cache_and_the_status(tmp_path):
    e2e = EndToEnd(tmp_path)
    try:
        r = e2e.rig.put("/api/aod", aod_with_feeds(feed(name="Work", poll_minutes=15), feed(name="Off", enabled=False)))
        feed_id = r.json()["calendar"]["feeds"][0]["id"]
        e2e.poller.step()
        status = e2e.rig.get("/api/calendar/status").json()["feeds"]
        assert [(f["name"], f["enabled"], f["event_count"]) for f in status] == [("Work", True, 1), ("Off", False, 0)]
        assert status[0]["last_ok"] == "2026-11-26T09:00:00" and status[0]["last_error"] is None
        assert status[0]["next_poll"] == "2026-11-26T09:15:00" and status[1]["next_poll"] is None
        assert SECRET not in e2e.rig.get("/api/calendar/status").text
        cache = calendar_cache.read_cache(e2e.cache_path)
        assert [f["id"] for f in cache["feeds"]] == [feed_id] and cache["events"][0]["title"] == "Standup"
        e2e.t += 20
        assert e2e.rig.post("/api/calendar/feeds/%s/refresh" % feed_id).status == 202
        e2e.poller.step()
        assert len(e2e.fetches) == 2
        e2e.rig.put("/api/aod", aod_with_feeds())                              # the feed is removed
        e2e.poller.step()
        assert calendar_cache.read_cache(e2e.cache_path)["events"] == []
        assert e2e.rig.post("/api/calendar/feeds/%s/refresh" % feed_id).status == 404
    finally:
        e2e.rig.server.stop()
