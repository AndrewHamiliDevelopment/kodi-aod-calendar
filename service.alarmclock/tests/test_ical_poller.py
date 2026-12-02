"""The calendar poller: per-feed schedule, backoff, reconciliation with the config, the cache file, logging and shutdown.

Everything but the thread tests runs on an injected clock with an injected fetch function and inline "workers".
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import xbmc

from resources.lib import calendar_cache, ical, ical_fetch, ical_poller
from resources.lib.ical_fetch import FetchResult
from resources.lib.ical_poller import BACKOFF_BASE, MIN_REFRESH_GAP, TOUCH_SECONDS, CalendarPoller, backoff_delay

SECRET = "TOKEN-7f3a9c1e"
REAL_WRITE = calendar_cache.write_cache
WALL0 = datetime(2026, 11, 26, 9, 0, 0)
PLUS8 = timezone(timedelta(hours=8))


def ics(*events, extra=""):
    body = "".join("BEGIN:VEVENT\nUID:%s\nSUMMARY:%s\nDTSTART:%s\nDTEND:%s\n%sEND:VEVENT\n" % (t, t, s, e, extra)
                   for t, s, e in events)
    return "BEGIN:VCALENDAR\nVERSION:2.0\n" + body + "END:VCALENDAR\n"


ONE = ics(("Standup", "20261126T100000Z", "20261126T101500Z"))
TWO = ics(("Standup", "20261126T100000Z", "20261126T101500Z"), ("Lunch", "20261126T120000Z", "20261126T130000Z"))


class Clock:
    def __init__(self):
        self.t = 5000.0

    def mono(self):
        return self.t

    def wall(self):
        return WALL0 + timedelta(seconds=self.t - 5000.0)

    def advance(self, seconds):
        self.t += seconds


class FakeFetch:
    """Answers per URL from a queue of results; the last one repeats. A result can be a callable."""

    def __init__(self):
        self.script = {}
        self.calls = []
        self.fail_with = {}

    def set(self, url, *results):
        self.script[url] = list(results)

    def __call__(self, url, etag=None, last_modified=None, should_abort=None):
        self.calls.append({"url": url, "etag": etag, "last_modified": last_modified})
        if url in self.fail_with:
            raise self.fail_with[url]
        queue = self.script.get(url, [FetchResult.failed("HTTP 404")])
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        return item() if callable(item) else item

    def urls(self):
        return [c["url"] for c in self.calls]

    def clear(self):
        self.calls.clear()


def ok(text=ONE, etag=None, modified=None):
    return FetchResult(ical_fetch.OK, text, etag=etag, last_modified=modified)


def err(message="HTTP 500"):
    return FetchResult.failed(message)


def not_modified():
    return FetchResult(ical_fetch.NOT_MODIFIED)


def feed(fid="a", url=None, poll=30, enabled=True, name=None, color="#4FC3F7"):
    return {"id": fid, "name": name or "Feed " + fid, "url": url or "https://cal.example.com/%s.ics" % fid,
            "color": color, "enabled": enabled, "poll_minutes": poll}


class Rig:
    def __init__(self, tmp_path, feeds=None, tz=timezone.utc):
        self.clock = Clock()
        self.fetch = FakeFetch()
        self.feeds = [] if feeds is None else feeds
        self.path = str(tmp_path / calendar_cache.CACHE_FILE)
        self.pending = []
        self.published = []                 # what the publish callback was given, in order: (last_ok, failing)
        self.poller = CalendarPoller(lambda: copy.deepcopy(self.feeds), self.path, fetch=self.fetch,
                                     mono=self.clock.mono, wall=self.clock.wall, local_tz=tz, spawn=lambda job: job(),
                                     publish=lambda last_ok, failing: self.published.append((last_ok, failing)))
        for f in self.feeds:
            self.fetch.set(f["url"], ok())

    def step(self, advance=0.0):
        self.clock.advance(advance)
        return self.poller.step()

    def change(self, mutate):
        mutate(self.feeds)
        self.poller.config_changed()

    def status(self, fid=None):
        rows = self.poller.status()
        return rows if fid is None else next(r for r in rows if r["id"] == fid)

    def cache(self):
        return calendar_cache.read_cache(self.path)

    def seconds_to_next(self, fid):
        row = self.status(fid)
        assert row["next_poll"] is not None
        return (datetime.fromisoformat(row["next_poll"]) - self.clock.wall()).total_seconds()


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path, [feed("a"), feed("b", poll=60)])


@pytest.fixture
def logs(monkeypatch):
    lines = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: lines.append(msg))
    return lines


# --- backoff arithmetic -----------------------------------------------------------------------------------

def test_backoff_delay_doubles_from_60_seconds_and_is_capped_at_the_interval():
    interval = 15 * 60.0
    assert [backoff_delay(n, interval) for n in range(0, 8)] == [900, 60, 120, 240, 480, 900, 900, 900]
    assert backoff_delay(1, 30.0) == 30.0                                   # never later than the poll interval
    assert backoff_delay(10 ** 6, 3600.0) == 3600.0                        # no overflow for a huge count
    assert BACKOFF_BASE == 60.0


# --- the first pass and per-feed due times -----------------------------------------------------------------

def test_every_enabled_feed_is_fetched_at_once_and_disabled_ones_are_not(tmp_path):
    rig = Rig(tmp_path, [feed("a"), feed("b", enabled=False), feed("c")])
    rig.step()
    assert sorted(rig.fetch.urls()) == ["https://cal.example.com/a.ics", "https://cal.example.com/c.ics"]
    rows = {r["id"]: r for r in rig.status()}
    assert rows["a"]["event_count"] == 1 and rows["a"]["last_ok"] == "2026-11-26T09:00:00" and rows["a"]["last_error"] is None
    assert rows["b"]["enabled"] is False and rows["b"]["next_poll"] is None and rows["b"]["event_count"] == 0
    assert rows["b"]["last_ok"] is None and rows["b"]["fetching"] is False


def test_each_feed_polls_on_its_own_interval(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15), feed("b", poll=60), feed("c", poll=1440)])
    rig.step()
    rig.fetch.clear()
    for minute in range(1, 61):
        rig.step(60)
        due = [u[-5] for u in rig.fetch.urls()]
        rig.fetch.clear()
        if minute in (15, 30, 45):
            assert due == ["a"], minute
        elif minute == 60:
            assert sorted(due) == ["a", "b"]
        else:
            assert due == [], minute


def test_next_poll_is_the_last_fetch_plus_the_interval(rig):
    rig.step()
    assert rig.status("a")["next_poll"] == "2026-11-26T09:30:00" and rig.status("b")["next_poll"] == "2026-11-26T10:00:00"
    rig.step(30 * 60)
    assert rig.status("a")["next_poll"] == "2026-11-26T10:00:00"


def test_step_returns_the_time_to_the_next_due_feed(rig):
    assert rig.step() == 30 * 60                                            # a: 30 min, b: 60 min
    assert rig.step(600) == 20 * 60


def test_step_with_nothing_to_do_sleeps_the_maximum(tmp_path):
    assert Rig(tmp_path, []).step() == ical_poller.MAX_WAIT


def test_a_failing_feed_only_delays_itself(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15), feed("b", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], err("timed out"))
    rig.step()
    assert rig.status("a")["last_error"] == "timed out" and rig.status("b")["last_error"] is None
    assert rig.status("b")["event_count"] == 1 and rig.status("a")["event_count"] == 0
    assert rig.status("b")["next_poll"] == "2026-11-26T09:15:00"
    assert rig.status("a")["next_poll"] == "2026-11-26T09:01:00"            # first retry after 60 s


def test_a_fetch_function_that_raises_is_contained_per_feed(tmp_path):
    rig = Rig(tmp_path, [feed("a"), feed("b")])
    rig.fetch.fail_with[rig.feeds[0]["url"]] = RuntimeError("boom")
    rig.step()
    assert rig.status("a")["last_error"] == "unexpected error (RuntimeError)"
    assert rig.status("b")["event_count"] == 1 and rig.status("b")["last_error"] is None


# --- backoff ---------------------------------------------------------------------------------------------------------

def test_failures_back_off_exponentially_up_to_the_poll_interval(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], err())
    rig.step()
    seen = []
    for _ in range(7):
        seen.append(round(rig.seconds_to_next("a")))
        rig.step(rig.seconds_to_next("a"))
    assert seen == [60, 120, 240, 480, 900, 900, 900]
    assert len(rig.fetch.calls) == 8


def test_a_success_ends_the_backoff(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=30)])
    rig.fetch.set(rig.feeds[0]["url"], err(), err(), ok())
    rig.step()
    rig.step(60)
    assert round(rig.seconds_to_next("a")) == 120
    rig.step(120)
    assert rig.status("a")["last_error"] is None and round(rig.seconds_to_next("a")) == 30 * 60


def test_the_last_good_events_are_kept_while_the_feed_fails(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO), err("HTTP 503"))
    rig.step()
    assert rig.status("a")["event_count"] == 2
    rig.step(15 * 60)
    row = rig.status("a")
    assert row["event_count"] == 2 and row["last_error"] == "HTTP 503" and row["last_ok"] == "2026-11-26T09:00:00"
    cache = rig.cache()
    assert len(cache["events"]) == 2 and cache["feeds"][0]["last_error"] == "HTTP 503"


# --- conditional requests -----------------------------------------------------------------------------------------------

def test_etag_and_last_modified_are_sent_back_and_a_304_keeps_the_events(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO, etag='"v1"', modified="Wed, 25 Nov 2026 10:00:00 GMT"), not_modified())
    rig.step()
    assert rig.fetch.calls[0]["etag"] is None
    rig.step(15 * 60)
    assert rig.fetch.calls[1]["etag"] == '"v1"' and rig.fetch.calls[1]["last_modified"] == "Wed, 25 Nov 2026 10:00:00 GMT"
    row = rig.status("a")
    assert row["event_count"] == 2 and row["last_error"] is None and row["last_ok"] == "2026-11-26T09:15:00"


# --- config changes ------------------------------------------------------------------------------------------------------------

def test_a_new_feed_is_fetched_immediately_without_touching_the_others(rig):
    rig.step()
    rig.fetch.clear()
    rig.fetch.set("https://cal.example.com/new.ics", ok())
    rig.change(lambda feeds: feeds.append(feed("new")))
    rig.step(5)
    assert rig.fetch.urls() == ["https://cal.example.com/new.ics"]
    assert rig.status("a")["next_poll"] == "2026-11-26T09:30:00"             # a and b keep their own schedule


def test_enabling_a_feed_fetches_it_at_once(tmp_path):
    rig = Rig(tmp_path, [feed("a", enabled=False)])
    rig.step()
    assert rig.fetch.calls == []
    rig.change(lambda feeds: feeds[0].update(enabled=True))
    rig.step(3)
    assert len(rig.fetch.calls) == 1 and rig.status("a")["event_count"] == 1


def test_removing_a_feed_stops_it_and_drops_its_events_from_the_cache(rig):
    rig.step()
    assert {e["feed_id"] for e in rig.cache()["events"]} == {"a", "b"}
    rig.change(lambda feeds: feeds.pop(0))
    rig.step(1)
    assert [f["id"] for f in rig.cache()["feeds"]] == ["b"] and {e["feed_id"] for e in rig.cache()["events"]} == {"b"}
    rig.fetch.clear()
    rig.step(10 * 3600)
    assert rig.fetch.urls() == ["https://cal.example.com/b.ics"]


def test_disabling_a_feed_drops_its_events_and_its_schedule(rig):
    rig.step()
    rig.change(lambda feeds: feeds[0].update(enabled=False))
    rig.step(1)
    assert [f["id"] for f in rig.cache()["feeds"]] == ["b"]
    row = rig.status("a")
    assert row["enabled"] is False and row["event_count"] == 0 and row["next_poll"] is None and row["last_ok"] is None


def test_changing_the_interval_reschedules_only_that_feed(rig):
    rig.step()
    rig.step(10 * 60)                                                         # 09:10; a due 09:30, b due 10:00
    rig.change(lambda feeds: feeds[0].update(poll_minutes=60))
    rig.step(0)
    assert rig.status("a")["next_poll"] == "2026-11-26T10:00:00"             # last fetch 09:00 + 60 min
    assert rig.status("b")["next_poll"] == "2026-11-26T10:00:00"
    rig.change(lambda feeds: feeds[0].update(poll_minutes=15))
    rig.step(0)
    assert rig.status("a")["next_poll"] == "2026-11-26T09:15:00"
    rig.fetch.clear()
    rig.step(6 * 60)
    assert rig.fetch.urls() == ["https://cal.example.com/a.ics"]            # 09:16: a is due, b is not


def test_shrinking_an_interval_below_the_time_already_waited_makes_the_feed_due_now(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=1440)])
    rig.step()
    rig.step(3 * 3600)
    rig.fetch.clear()
    rig.change(lambda feeds: feeds[0].update(poll_minutes=15))
    rig.step(0)
    assert len(rig.fetch.calls) == 1


def test_changing_the_interval_of_a_failing_feed_keeps_its_backoff(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=60)])
    rig.fetch.set(rig.feeds[0]["url"], err())
    rig.step()
    rig.step(60)                                                              # two failures: next retry in 120 s
    rig.change(lambda feeds: feeds[0].update(poll_minutes=30))
    rig.step(0)
    assert round(rig.seconds_to_next("a")) == 120


def test_a_new_url_starts_the_feed_over(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO, etag='"old"'))
    rig.step()
    assert rig.status("a")["event_count"] == 2
    new_url = "https://other.example.org/moved.ics"
    rig.fetch.set(new_url, ok(ONE))
    rig.fetch.clear()
    rig.change(lambda feeds: feeds[0].update(url=new_url))
    rig.step(1)
    assert rig.fetch.calls == [{"url": new_url, "etag": None, "last_modified": None}]
    assert rig.status("a")["event_count"] == 1


def test_a_result_for_a_url_that_was_replaced_meanwhile_is_discarded(tmp_path):
    rig = Rig(tmp_path, [feed("a")])
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO))
    jobs = []
    rig.poller._spawn = jobs.append                                           # workers are held back
    rig.step()
    assert len(jobs) == 1 and rig.status("a")["fetching"] is True and rig.status("a")["next_poll"] is None
    rig.fetch.set("https://new.example.net/a.ics", ok(ONE))
    rig.change(lambda feeds: feeds[0].update(url="https://new.example.net/a.ics"))
    rig.step(1)
    assert len(jobs) == 2
    jobs[0]()                                                                  # the old fetch finishes late
    assert rig.status("a")["event_count"] == 0
    jobs[1]()
    assert rig.status("a")["event_count"] == 1


def test_renaming_or_recoloring_updates_the_cache_without_a_fetch(rig):
    rig.step()
    rig.fetch.clear()
    rig.change(lambda feeds: feeds[0].update(name="Renamed", color="#BA68C8"))
    rig.step(1)
    assert rig.fetch.calls == []
    cache = rig.cache()
    assert cache["feeds"][0]["name"] == "Renamed" and cache["feeds"][0]["color"] == "#BA68C8"
    assert {e["color"] for e in cache["events"] if e["feed_id"] == "a"} == {"#BA68C8"}


def test_config_read_errors_are_survived_and_retried(rig):
    rig.step()
    original = rig.poller._get_feeds
    rig.poller._get_feeds = lambda: (_ for _ in ()).throw(RuntimeError("config gone"))
    rig.poller.config_changed()
    rig.step(1)                                                                # no exception, nothing changes
    assert rig.status() == []                                                  # the status route cannot read it either
    rig.poller._get_feeds = original
    rig.step(1)                                                                # the failed read is retried on this pass
    assert [r["id"] for r in rig.status()] == ["a", "b"] and rig.status("a")["event_count"] == 1


# --- manual refresh ---------------------------------------------------------------------------------------------------------------

def test_refresh_all_makes_every_feed_due_after_the_minimum_gap(rig):
    rig.step()
    rig.fetch.clear()
    rig.step(5)
    assert rig.poller.refresh() == ["a", "b"]
    assert rig.seconds_to_next("a") == pytest.approx(MIN_REFRESH_GAP - 5)    # not hammered: 10 s after the last fetch
    rig.step(MIN_REFRESH_GAP)
    assert sorted(rig.fetch.urls()) == ["https://cal.example.com/a.ics", "https://cal.example.com/b.ics"]


def test_refresh_one_feed_leaves_the_others_alone(rig):
    rig.step()
    rig.fetch.clear()
    rig.step(60)
    assert rig.poller.refresh("b") == ["b"]
    rig.step(0)
    assert rig.fetch.urls() == ["https://cal.example.com/b.ics"]


def test_refresh_ignores_unknown_disabled_and_running_feeds(tmp_path):
    rig = Rig(tmp_path, [feed("a"), feed("off", enabled=False)])
    rig.step()
    assert rig.poller.refresh("nope") == [] and rig.poller.refresh("off") == []
    jobs = []
    rig.poller._spawn = jobs.append
    rig.step(1000)
    rig.step(900)                                                              # a is due and its worker is held back
    assert rig.status("a")["fetching"] is True
    assert rig.poller.refresh("a") == []


def test_refresh_knows_a_feed_that_was_only_just_added(tmp_path):
    rig = Rig(tmp_path, [feed("a")])
    rig.step()
    rig.fetch.set("https://cal.example.com/b.ics", ok())
    rig.change(lambda feeds: feeds.append(feed("b")))
    assert rig.poller.refresh("b") == ["b"]


# --- the cache file ----------------------------------------------------------------------------------------------------------------------

def test_the_cache_file_holds_the_events_in_local_time_with_the_feed_status(tmp_path):
    rig = Rig(tmp_path, [feed("a", name="Work", color="#4FC3F7")], tz=PLUS8)
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO))
    rig.step()
    cache = rig.cache()
    assert cache["generated_at"] == "2026-11-26T09:00:00"
    assert cache["feeds"] == [{"id": "a", "name": "Work", "color": "#4FC3F7", "last_ok": "2026-11-26T09:00:00",
                               "last_error": None, "event_count": 2}]
    assert [(e["title"], e["start"], e["end"], e["feed_id"], e["color"]) for e in cache["events"]] == [
        ("Standup", "2026-11-26T18:00:00", "2026-11-26T18:15:00", "a", "#4FC3F7"),
        ("Lunch", "2026-11-26T20:00:00", "2026-11-26T21:00:00", "a", "#4FC3F7")]
    assert [e["title"] for e in calendar_cache.events_for_day(cache, datetime(2026, 11, 26).date())] == ["Standup", "Lunch"]


def test_the_cache_is_rewritten_only_when_something_changed(tmp_path, monkeypatch):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    writes = []
    real = calendar_cache.write_cache
    monkeypatch.setattr(calendar_cache, "write_cache", lambda path, doc: (writes.append(doc), real(path, doc))[1])
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO))
    rig.step()
    assert len(writes) == 1
    rig.step(15 * 60)                                                         # the same events again: last_ok moved only
    rig.step(15 * 60)
    assert len(writes) == 1
    rig.fetch.set(rig.feeds[0]["url"], ok(ONE))
    rig.step(15 * 60)
    assert len(writes) == 2 and len(writes[-1]["events"]) == 1


def test_a_moved_last_ok_is_written_after_an_hour(tmp_path, monkeypatch):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.step()
    for _ in range(3):
        rig.step(15 * 60)
    assert rig.cache()["feeds"][0]["last_ok"] == "2026-11-26T09:00:00"
    rig.step(15 * 60)                                                         # one hour after the last write
    assert rig.cache()["feeds"][0]["last_ok"] == "2026-11-26T10:00:00"        # the fetch of this very pass: last_ok is the newest successful fetch
    assert TOUCH_SECONDS == 3600.0


def test_an_error_change_is_written_at_once(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(), err("HTTP 500"), ok())
    rig.step()
    rig.step(15 * 60)
    assert rig.cache()["feeds"][0]["last_error"] == "HTTP 500"
    rig.step(15 * 60)
    assert rig.cache()["feeds"][0]["last_error"] is None


def test_unchanged_page_is_not_parsed_again_the_same_day_but_is_after_midnight(tmp_path, monkeypatch):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    calls = []
    real = ical.parse_ics
    monkeypatch.setattr(ical, "parse_ics", lambda *a, **k: (calls.append(a[1]), real(*a, **k))[1])
    rig.step()
    rig.step(15 * 60)
    rig.step(15 * 60)
    assert len(calls) == 1
    rig.step(24 * 3600)                                                       # the window moved with the date
    assert len(calls) == 2 and calls[0] != calls[1]


def test_the_cache_survives_a_restart_and_is_the_base_until_the_first_fetch_ends(tmp_path):
    first = Rig(tmp_path, [feed("a"), feed("b")])
    first.fetch.set(first.feeds[0]["url"], ok(TWO))
    first.step()
    saved = first.cache()
    assert len(saved["events"]) == 3
    second = Rig(tmp_path, [feed("a"), feed("b"), feed("gone", enabled=False)])
    jobs = []
    second.poller._spawn = jobs.append                                        # no fetch finishes yet
    second.poller.load_cache()
    second.step()
    rows = {r["id"]: r for r in second.status()}
    assert rows["a"]["event_count"] == 2 and rows["b"]["event_count"] == 1
    assert rows["a"]["last_ok"] == "2026-11-26T09:00:00"
    assert calendar_cache.read_cache(second.path)["events"] == saved["events"]
    assert len(jobs) == 2                                                     # and both feeds are fetched again at start


def test_restored_events_of_a_feed_that_is_no_longer_configured_are_dropped(tmp_path):
    first = Rig(tmp_path, [feed("a"), feed("b")])
    first.step()
    second = Rig(tmp_path, [feed("b")])
    second.poller.load_cache()
    second.step()
    assert [f["id"] for f in second.cache()["feeds"]] == ["b"] and {e["feed_id"] for e in second.cache()["events"]} == {"b"}


def test_a_damaged_cache_file_is_ignored_at_start(tmp_path):
    (tmp_path / calendar_cache.CACHE_FILE).write_text("{ nope", encoding="utf-8")
    rig = Rig(tmp_path, [feed("a")])
    rig.poller.load_cache()
    rig.step()
    assert rig.cache()["feeds"][0]["id"] == "a"


def test_a_cache_write_failure_is_logged_once_and_retried(tmp_path, monkeypatch, logs):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    attempts = []

    def failing(path, doc):
        attempts.append(1)
        raise OSError("read-only file system: " + path)

    monkeypatch.setattr(calendar_cache, "write_cache", failing)
    rig.step()
    rig.step(1)
    rig.step(1)
    assert len(attempts) == 3
    assert len([l for l in logs if "cannot write the calendar cache" in l]) == 1
    assert not any(str(tmp_path) in l for l in logs)                          # no directory in the log
    monkeypatch.setattr(calendar_cache, "write_cache", REAL_WRITE)
    rig.step(1)
    assert rig.cache() is not None


# --- parsing integration -------------------------------------------------------------------------------------------------------------

def test_parser_warnings_and_skips_are_logged_once_per_feed(tmp_path, logs):
    rig = Rig(tmp_path, [feed("a", poll=15, name="Odd")])
    text = ics(("A", "20261127T100000Z", "20261127T110000Z"), extra="RRULE:FREQ=HOURLY\n").replace(
        "END:VCALENDAR", "BEGIN:VEVENT\nEND:VEVENT\nEND:VCALENDAR")
    rig.fetch.set(rig.feeds[0]["url"], ok(text), ok(text + "X-CHANGED:1\n"), ok(text + "X-CHANGED:2\n"))
    for _ in range(3):
        rig.step(15 * 60)
    mine = [l for l in logs if "Odd" in l]
    assert len([l for l in mine if "unsupported recurrence (FREQ=HOURLY)" in l]) == 1
    assert len([l for l in mine if "malformed events skipped" in l]) == 1


def test_a_bad_page_becomes_an_error_and_never_wipes_the_events(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(TWO), err("not an iCalendar feed"))
    rig.step()
    rig.step(15 * 60)
    assert rig.status("a")["event_count"] == 2 and rig.status("a")["last_error"] == "not an iCalendar feed"


# --- logs never carry the URL --------------------------------------------------------------------------------------------------------------

def test_no_log_line_status_or_cache_ever_contains_a_feed_url(tmp_path, logs):
    url = "https://cal.example.com/private/%s/basic.ics?key=%s" % (SECRET, SECRET)
    rig = Rig(tmp_path, [feed("a", url=url, name="Private", poll=15)])
    rig.fetch.set(url, ok(), err("failed to load " + url), err("HTTP 500"))
    rig.step()
    rig.step(15 * 60)
    rig.step(60)
    rig.fetch.set(url, ok(TWO))
    rig.step(120)
    rig.fetch.fail_with[url] = RuntimeError("socket error for " + url)
    rig.step(15 * 60)
    rig.change(lambda feeds: feeds.pop())
    rig.step(1)
    assert logs, "the poller must log something"
    blob = "\n".join(logs) + json.dumps(rig.status()) + open(rig.path, encoding="utf-8").read()
    assert SECRET not in blob and "basic.ics" not in blob
    assert any("Private" in l and "https://cal.example.com" in l for l in logs)


def test_failures_are_logged_once_until_the_feed_recovers(tmp_path, logs):
    rig = Rig(tmp_path, [feed("a", poll=15, name="Flaky")])
    rig.fetch.set(rig.feeds[0]["url"], err("HTTP 500"), err("HTTP 500"), err("HTTP 500"), ok(), err("HTTP 500"))
    rig.step()
    rig.step(rig.seconds_to_next("a"))
    rig.step(rig.seconds_to_next("a"))                                         # three failures in a row
    assert len([l for l in logs if "Flaky" in l and "HTTP 500" in l]) == 1
    rig.step(rig.seconds_to_next("a"))                                         # and then it works
    assert any("recovered" in l for l in logs if "Flaky" in l)
    rig.step(rig.seconds_to_next("a"))                                         # a new failure episode is logged again
    assert len([l for l in logs if "Flaky" in l and "HTTP 500" in l]) == 2


# --- status shape ---------------------------------------------------------------------------------------------------------------------------

def test_status_shape(rig):
    rig.step()
    row = rig.status("a")
    assert set(row) == {"id", "name", "color", "enabled", "poll_minutes", "last_ok", "last_error", "event_count",
                        "next_poll", "fetching"}
    assert row["poll_minutes"] == 30 and row["color"] == "#4FC3F7"


def test_status_lists_feeds_in_config_order_even_before_the_first_step(tmp_path):
    rig = Rig(tmp_path, [feed("b"), feed("a")])
    rows = rig.poller.status()
    assert [r["id"] for r in rows] == ["b", "a"] and all(r["next_poll"] is None for r in rows)


# --- real threads ---------------------------------------------------------------------------------------------------------------------------

def wait_for(predicate, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_the_thread_fetches_reacts_to_config_changes_and_stops_cleanly(tmp_path):
    before = set(threading.enumerate())
    fetch = FakeFetch()
    feeds = [feed("a")]
    fetch.set(feeds[0]["url"], ok(TWO))
    poller = CalendarPoller(lambda: copy.deepcopy(feeds), str(tmp_path / calendar_cache.CACHE_FILE), fetch=fetch)
    poller.start()
    try:
        assert wait_for(lambda: poller.status()[0]["event_count"] == 2)
        fetch.set("https://cal.example.com/b.ics", ok(ONE))
        feeds.append(feed("b"))
        poller.config_changed()
        assert wait_for(lambda: len(poller.status()) == 2 and poller.status()[1]["event_count"] == 1)
        assert poller.refresh("a") == ["a"]
        assert wait_for(lambda: len(calendar_cache.read_cache(str(tmp_path / calendar_cache.CACHE_FILE))["events"]) == 3)
    finally:
        started = time.monotonic()
        poller.stop()
        assert time.monotonic() - started < 2.0
    assert wait_for(lambda: not [t for t in threading.enumerate() if t not in before and t.is_alive()])


def test_stop_does_not_wait_for_a_slow_fetch(tmp_path):
    before = set(threading.enumerate())
    entered = threading.Event()

    def stuck(url, etag=None, last_modified=None, should_abort=None):
        entered.set()
        while not should_abort():                                              # a real fetch checks this between chunks
            time.sleep(0.01)
        return FetchResult.failed("aborted")

    feeds = [feed("a")]
    poller = CalendarPoller(lambda: copy.deepcopy(feeds), str(tmp_path / calendar_cache.CACHE_FILE), fetch=stuck)
    poller.start()
    assert entered.wait(3)
    started = time.monotonic()
    poller.stop()
    assert time.monotonic() - started < 2.0
    assert wait_for(lambda: not [t for t in threading.enumerate() if t not in before and t.is_alive()])
    assert poller.status()[0]["last_error"] is None                          # an aborted fetch is not reported as a failure


def test_a_worker_that_ignores_the_abort_flag_cannot_block_stop(tmp_path):
    release = threading.Event()
    entered = threading.Event()

    def deaf(url, etag=None, last_modified=None, should_abort=None):
        entered.set()
        release.wait(5)
        return FetchResult.failed("late")

    feeds = [feed("a")]
    poller = CalendarPoller(lambda: copy.deepcopy(feeds), str(tmp_path / calendar_cache.CACHE_FILE), fetch=deaf)
    poller.start()
    assert entered.wait(3)
    started = time.monotonic()
    poller.stop()
    assert time.monotonic() - started < 2.0                                    # the worker is a daemon: nobody joins it
    release.set()


def test_stop_and_start_are_safe_to_repeat_and_never_raise(tmp_path):
    poller = CalendarPoller(lambda: [], str(tmp_path / calendar_cache.CACHE_FILE), fetch=FakeFetch())
    poller.stop()
    poller.start()
    poller.start()
    poller.stop()
    poller.stop()
    poller.config_changed()
    assert poller.refresh() == [] and poller.status() == []


def test_a_slow_feed_does_not_hold_up_another_one(tmp_path):
    gate = threading.Event()
    done = []

    def fetch(url, etag=None, last_modified=None, should_abort=None):
        if url.endswith("/slow.ics"):
            gate.wait(5)
        done.append(url)
        return ok()

    feeds = [feed("slow", url="https://cal.example.com/slow.ics"), feed("fast", url="https://cal.example.com/fast.ics")]
    poller = CalendarPoller(lambda: copy.deepcopy(feeds), str(tmp_path / calendar_cache.CACHE_FILE), fetch=fetch)
    poller.start()
    try:
        assert wait_for(lambda: poller.status()[1]["event_count"] == 1)         # fast finished while slow is still running
        assert poller.status()[0]["fetching"] is True and poller.status()[0]["event_count"] == 0
    finally:
        gate.set()
        poller.stop()


# --- the freshness summary for the TV's "Updated" label (1.2.2) ---------------------------------------------------------

def test_the_first_pass_publishes_the_newest_success_and_no_failures(rig):
    rig.step()
    assert rig.published == [("2026-11-26T09:00:00", 0)]


def test_the_summary_is_published_only_when_it_changes(rig):
    rig.step()
    rig.step(60)                                                              # nothing is due: nothing changed
    rig.step(60)
    assert rig.published == [("2026-11-26T09:00:00", 0)]
    rig.step(28 * 60)                                                         # 09:30: a is due again and succeeds
    assert rig.published == [("2026-11-26T09:00:00", 0), ("2026-11-26T09:30:00", 0)]


def test_the_stamp_is_the_newest_success_across_the_enabled_feeds(rig):
    rig.step()
    rig.step(30 * 60)                                                         # only a (30 min) polled again; b is 60 min
    assert rig.published[-1] == ("2026-11-26T09:30:00", 0)
    rig.step(30 * 60)                                                         # now both are due: the later stamp wins
    assert rig.published[-1][0] == "2026-11-26T10:00:00"


def test_a_not_modified_poll_counts_as_a_successful_poll(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(etag='"v1"'), not_modified())
    rig.step()
    rig.step(15 * 60)
    assert rig.published == [("2026-11-26T09:00:00", 0), ("2026-11-26T09:15:00", 0)]
    assert rig.cache()["feeds"][0]["last_ok"] == "2026-11-26T09:00:00"        # the file is not rewritten: only the property is


def test_a_poll_with_the_same_content_counts_and_the_stamp_moves_without_a_cache_write(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.step()
    rig.step(15 * 60)                                                         # the same body again: "nothing changed"
    assert [p[0] for p in rig.published] == ["2026-11-26T09:00:00", "2026-11-26T09:15:00"]
    assert rig.cache()["feeds"][0]["last_ok"] == "2026-11-26T09:00:00"


def test_a_feed_that_never_succeeded_counts_as_failing_and_gives_no_stamp(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], err("HTTP 404"))
    rig.step()
    assert rig.published == [(None, 1)]


def test_failures_are_counted_per_enabled_feed_and_the_stamp_comes_from_the_ones_that_work(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15), feed("b", poll=15), feed("c", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], err())
    rig.fetch.set(rig.feeds[1]["url"], err())
    rig.step()
    assert rig.published == [("2026-11-26T09:00:00", 2)]


def test_a_feed_that_fails_after_a_success_keeps_the_last_stamp_and_counts_as_failing(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.fetch.set(rig.feeds[0]["url"], ok(), err("HTTP 503"), ok())
    rig.step()
    rig.step(15 * 60)
    assert rig.published == [("2026-11-26T09:00:00", 0), ("2026-11-26T09:00:00", 1)]
    rig.step(60)                                                              # recovery after the 60 s backoff
    assert rig.published[-1] == ("2026-11-26T09:16:00", 0)


def test_a_disabled_feed_is_not_part_of_the_summary(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15), feed("b", poll=15)])
    rig.fetch.set(rig.feeds[1]["url"], err())
    rig.step()
    assert rig.published[-1] == ("2026-11-26T09:00:00", 1)
    rig.change(lambda feeds: feeds[1].update(enabled=False))                  # the failing one is switched off
    rig.step()
    assert rig.published[-1] == ("2026-11-26T09:00:00", 0)
    rig.change(lambda feeds: feeds[0].update(enabled=False))                  # and now there is no enabled feed at all
    rig.step()
    assert rig.published[-1] == (None, 0)


def test_no_feeds_at_all_publishes_an_empty_summary_once(tmp_path):
    rig = Rig(tmp_path, [])
    rig.step()
    rig.step(10)
    assert rig.published == [(None, 0)]


def test_a_publish_callback_that_raises_is_logged_once_and_tried_again(tmp_path, logs):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    attempts = []

    def broken(last_ok, failing):
        attempts.append((last_ok, failing))
        raise RuntimeError("window gone")

    rig.poller._publish = broken
    rig.step()
    rig.step(60)
    rig.step(60)
    assert len(attempts) == 3                                                 # not accepted, so offered again each step
    assert len([m for m in logs if "calendar update stamp" in m]) == 1        # but logged once
    assert rig.status("a")["event_count"] == 1                                # and the scheduler carried on
    rig.poller._publish = lambda last_ok, failing: rig.published.append((last_ok, failing))
    rig.step(60)
    assert rig.published == [("2026-11-26T09:00:00", 0)]


def test_the_publish_callback_runs_without_the_scheduler_lock(tmp_path):
    rig = Rig(tmp_path, [feed("a")])
    free = []

    def probe(last_ok, failing):
        got = rig.poller._cond.acquire(False)
        free.append(got)
        if got:
            rig.poller._cond.release()

    rig.poller._publish = probe
    rig.step()
    assert free == [True]


def test_the_default_publish_callback_does_nothing(tmp_path):
    poller = CalendarPoller(lambda: [feed("a")], str(tmp_path / calendar_cache.CACHE_FILE), fetch=FakeFetch(),
                            spawn=lambda job: job())
    poller.step()


def test_after_a_restart_the_cache_stamps_are_published_before_any_fetch_ends(tmp_path):
    first = Rig(tmp_path, [feed("a"), feed("b")])
    first.fetch.set(first.feeds[1]["url"], err("HTTP 500"))
    first.step()
    second = Rig(tmp_path, [feed("a"), feed("b")])
    jobs = []
    second.poller._spawn = jobs.append                                        # no fetch finishes
    second.poller.load_cache()
    second.step()
    assert len(jobs) == 2
    assert second.published == [("2026-11-26T09:00:00", 1)]                   # feed b's last attempt had failed


def test_an_unreadable_stamp_in_the_cache_file_is_not_published(tmp_path):
    document = calendar_cache.build_cache(
        [{"id": "a", "name": "Feed a", "color": "#4FC3F7", "last_ok": "yesterday-ish", "last_error": None},
         {"id": "b", "name": "Feed b", "color": "#4FC3F7", "last_ok": "2026-11-25T08:00:00+02:00", "last_error": None}],
        {}, "2026-11-26T08:00:00")
    calendar_cache.write_cache(str(tmp_path / calendar_cache.CACHE_FILE), document)
    rig = Rig(tmp_path, [feed("a"), feed("b")])
    rig.poller._spawn = lambda job: None
    rig.poller.load_cache()
    rig.step()
    assert rig.published == [(None, 0)]


def test_a_new_url_drops_the_old_stamp_until_the_new_address_answers(tmp_path):
    rig = Rig(tmp_path, [feed("a", poll=15)])
    rig.step()
    assert rig.published[-1] == ("2026-11-26T09:00:00", 0)
    rig.fetch.set("https://cal.example.com/other.ics", err("HTTP 404"))
    rig.change(lambda feeds: feeds[0].update(url="https://cal.example.com/other.ics"))
    rig.step()
    assert rig.published[-1] == (None, 1)
