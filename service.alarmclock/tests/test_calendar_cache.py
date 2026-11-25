"""The calendar event cache file and the pure helpers the display uses."""
from __future__ import annotations

import json
import os
from datetime import date

import pytest

from resources.lib import calendar_cache as cc

BLUE, GREEN, RED = "#4FC3F7", "#81C784", "#F06292"


def ev(title, start, end, all_day=False):
    return {"title": title, "start": start, "end": end, "all_day": all_day}


def feed(fid, name="Feed", color=BLUE, last_ok=None, last_error=None):
    return {"id": fid, "name": name, "color": color, "last_ok": last_ok, "last_error": last_error}


def sample():
    return cc.build_cache(
        [feed("a", "Work", BLUE, "2026-11-26T09:00:00"), feed("b", "Home", GREEN, last_error="HTTP 500")],
        {"a": [ev("Standup", "2026-11-26T10:00:00", "2026-11-26T10:15:00"),
               ev("Holiday", "2026-11-26T00:00:00", "2026-11-27T00:00:00", True),
               ev("Trip", "2026-11-25T00:00:00", "2026-11-28T00:00:00", True)],
         "b": [ev("Dentist", "2026-11-26T09:00:00", "2026-11-26T09:45:00"),
               ev("Night shift", "2026-11-25T22:00:00", "2026-11-26T06:00:00")]},
        "2026-11-26T09:30:00")


# --- build and the file ----------------------------------------------------------------------------------

def test_build_cache_has_the_documented_shape():
    cache = sample()
    assert set(cache) == {"version", "generated_at", "feeds", "events"}
    assert cache["version"] == cc.CACHE_VERSION == 1 and cache["generated_at"] == "2026-11-26T09:30:00"
    assert cache["feeds"] == [
        {"id": "a", "name": "Work", "color": BLUE, "last_ok": "2026-11-26T09:00:00", "last_error": None, "event_count": 3},
        {"id": "b", "name": "Home", "color": GREEN, "last_ok": None, "last_error": "HTTP 500", "event_count": 2}]
    assert all(set(e) == {"feed_id", "color", "title", "start", "end", "all_day"} for e in cache["events"])
    assert [e["start"] for e in cache["events"]] == sorted(e["start"] for e in cache["events"])
    assert {e["color"] for e in cache["events"] if e["feed_id"] == "b"} == {GREEN}


def test_a_feed_without_events_is_listed_with_a_zero_count():
    cache = cc.build_cache([feed("a")], {}, "2026-11-26T09:30:00")
    assert cache["feeds"][0]["event_count"] == 0 and cache["events"] == []


def test_write_then_read_round_trips_compact_json(tmp_path):
    path = str(tmp_path / cc.CACHE_FILE)
    cache = sample()
    cc.write_cache(path, cache)
    raw = open(path, encoding="utf-8").read()
    assert "\n" not in raw and ": " not in raw                              # compact
    assert cc.read_cache(path) == cache
    assert json.loads(raw)["version"] == 1


def test_cache_path_and_file_name():
    assert cc.cache_path("/data") == os.path.join("/data", "calendar_cache.json")


def test_unicode_titles_survive(tmp_path):
    path = str(tmp_path / cc.CACHE_FILE)
    cache = cc.build_cache([feed("a")], {"a": [ev("Zahnarzt äö 日本 \U0001F600", "2026-11-26T10:00:00",
                                                  "2026-11-26T11:00:00")]}, "2026-11-26T09:30:00")
    cc.write_cache(path, cache)
    assert cc.read_cache(path)["events"][0]["title"] == "Zahnarzt äö 日本 \U0001F600"


def test_the_write_is_atomic_a_failure_keeps_the_old_file_and_leaves_no_temp_file(tmp_path, monkeypatch):
    path = str(tmp_path / cc.CACHE_FILE)
    old = sample()
    cc.write_cache(path, old)

    def boom(src, dst):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        cc.write_cache(path, cc.build_cache([], {}, "2026-11-27T00:00:00"))
    monkeypatch.undo()
    assert cc.read_cache(path) == old
    assert [n for n in os.listdir(str(tmp_path)) if n != cc.CACHE_FILE] == []


def test_a_reader_never_sees_a_half_written_file(tmp_path):
    path = str(tmp_path / cc.CACHE_FILE)
    cc.write_cache(path, sample())
    sig = cc.cache_signature(path)
    cc.write_cache(path, cc.build_cache([feed("z")], {"z": [ev("x", "2026-11-26T10:00:00", "2026-11-26T11:00:00")]},
                                        "2026-11-26T09:31:00"))
    assert cc.cache_signature(path) != sig                                    # replaced: the inode changed
    assert cc.read_cache(path)["feeds"][0]["id"] == "z"


# --- reading what is damaged -------------------------------------------------------------------------------

@pytest.mark.parametrize("content", ["", "{", "[]", "null", '{"version": 2, "feeds": [], "events": []}',
                                     '{"version": 1, "feeds": {}, "events": []}', '{"version": 1, "feeds": []}',
                                     "\xff\xfe not utf8", "[" * 100000])
def test_read_cache_gives_none_for_a_file_that_is_not_a_cache(tmp_path, content):
    path = tmp_path / cc.CACHE_FILE
    path.write_bytes(content.encode("latin-1", "replace"))
    assert cc.read_cache(str(path)) is None


def test_read_cache_gives_none_for_a_missing_file_or_a_directory(tmp_path):
    assert cc.read_cache(str(tmp_path / "nope.json")) is None
    assert cc.read_cache(str(tmp_path)) is None


def test_malformed_entries_are_dropped_and_the_rest_kept(tmp_path):
    good = {"feed_id": "a", "color": "#4fc3f7", "title": "ok", "start": "2026-11-26T10:00:00",
            "end": "2026-11-26T11:00:00", "all_day": False}
    doc = {"version": 1, "generated_at": 5, "feeds": [{"id": "a", "name": "A", "color": "bad", "event_count": "x"}, 7, {"name": "no id"}],
           "events": [good, 7, None, dict(good, start="yesterday"), dict(good, color="blue"), dict(good, all_day="no"),
                      dict(good, feed_id=3), {k: v for k, v in good.items() if k != "end"}]}
    path = tmp_path / cc.CACHE_FILE
    path.write_text(json.dumps(doc), encoding="utf-8")
    cache = cc.read_cache(str(path))
    assert cache["generated_at"] is None
    assert cache["feeds"] == [{"id": "a", "name": "A", "color": "#FFFFFF", "last_ok": None, "last_error": None,
                               "event_count": 0}]
    assert cache["events"] == [dict(good, color="#4FC3F7")]


def test_an_offset_in_a_stored_time_is_tolerated(tmp_path):
    ok = {"feed_id": "a", "color": BLUE, "title": "t", "start": "2026-11-26T10:00:00+00:00", "end": "2026-11-26T11:00:00",
          "all_day": False}
    path = tmp_path / cc.CACHE_FILE
    path.write_text(json.dumps({"version": 1, "feeds": [], "events": [ok]}), encoding="utf-8")
    assert len(cc.read_cache(str(path))["events"]) == 1


def test_a_file_over_the_size_limit_is_not_read(tmp_path, monkeypatch):
    path = tmp_path / cc.CACHE_FILE
    cc.write_cache(str(path), sample())
    monkeypatch.setattr(cc, "MAX_CACHE_BYTES", 10)
    assert cc.read_cache(str(path)) is None


# --- CacheReader ----------------------------------------------------------------------------------------------

def test_reader_starts_empty_when_there_is_no_file(tmp_path):
    reader = cc.CacheReader(str(tmp_path / cc.CACHE_FILE))
    assert reader.cache == cc.empty_cache()
    assert reader.poll() is True and reader.cache == cc.empty_cache()           # the first poll always reports
    assert reader.poll() is False


def test_reader_loads_the_last_cache_at_start_and_only_reports_a_replacement(tmp_path):
    path = str(tmp_path / cc.CACHE_FILE)
    cc.write_cache(path, sample())
    reader = cc.CacheReader(path)
    assert reader.poll() is True and reader.cache == sample()                    # survives a reboot: read before any fetch
    assert reader.poll() is False and reader.poll() is False
    newer = cc.build_cache([feed("n")], {}, "2026-11-26T10:00:00")
    cc.write_cache(path, newer)
    assert reader.poll() is True and reader.cache == newer
    assert reader.poll() is False


def test_reader_keeps_the_last_good_cache_when_the_file_is_damaged_and_recovers(tmp_path):
    path = tmp_path / cc.CACHE_FILE
    cc.write_cache(str(path), sample())
    reader = cc.CacheReader(str(path))
    reader.poll()
    path.write_text("{ broken", encoding="utf-8")
    assert reader.poll() is False and reader.cache == sample()
    assert reader.poll() is False                                                # not re-read until it is replaced
    cc.write_cache(str(path), cc.build_cache([], {}, "2026-11-26T11:00:00"))
    assert reader.poll() is True and reader.cache["feeds"] == []


def test_reader_goes_empty_when_the_file_is_removed(tmp_path):
    path = tmp_path / cc.CACHE_FILE
    cc.write_cache(str(path), sample())
    reader = cc.CacheReader(str(path))
    reader.poll()
    path.unlink()
    assert reader.poll() is True and reader.cache == cc.empty_cache()


def test_reader_poll_never_raises(tmp_path, monkeypatch):
    reader = cc.CacheReader(str(tmp_path / cc.CACHE_FILE))
    monkeypatch.setattr(cc, "cache_signature", lambda p: (_ for _ in ()).throw(RuntimeError("x")))
    assert reader.poll() is False


# --- events_for_day --------------------------------------------------------------------------------------------

def titles(cache, day):
    return [e["title"] for e in cc.events_for_day(cache, day)]


def test_events_for_day_puts_all_day_first_then_sorts_by_start():
    # Trip (all-day, started the day before), Holiday (all-day), Night shift (started yesterday 22:00), Dentist, Standup
    assert titles(sample(), date(2026, 11, 26)) == ["Trip", "Holiday", "Night shift", "Dentist", "Standup"]


def test_all_day_events_sort_among_themselves_by_start_then_title():
    cache = cc.build_cache([feed("a")], {"a": [ev("B", "2026-11-26T00:00:00", "2026-11-27T00:00:00", True),
                                               ev("A", "2026-11-26T00:00:00", "2026-11-27T00:00:00", True),
                                               ev("Earlier", "2026-11-24T00:00:00", "2026-11-27T00:00:00", True)]}, "g")
    assert titles(cache, date(2026, 11, 26)) == ["Earlier", "A", "B"]


def test_multi_day_events_appear_on_every_day_they_cover_and_all_day_end_is_exclusive():
    cache = sample()
    assert "Trip" in titles(cache, date(2026, 11, 25)) and "Trip" in titles(cache, date(2026, 11, 27))
    assert "Trip" not in titles(cache, date(2026, 11, 24)) and "Trip" not in titles(cache, date(2026, 11, 28))
    assert "Holiday" not in titles(cache, date(2026, 11, 27))
    assert titles(cache, date(2026, 11, 25)) == ["Trip", "Night shift"]


def test_an_event_ending_exactly_at_midnight_does_not_touch_the_next_day():
    cache = cc.build_cache([feed("a")], {"a": [ev("Late", "2026-11-26T22:00:00", "2026-11-27T00:00:00")]}, "g")
    assert titles(cache, date(2026, 11, 26)) == ["Late"] and titles(cache, date(2026, 11, 27)) == []


def test_zero_length_events_belong_to_the_day_they_start():
    cache = cc.build_cache([feed("a")], {"a": [ev("Ping", "2026-11-26T00:00:00", "2026-11-26T00:00:00"),
                                               ev("Pong", "2026-11-26T23:59:59", "2026-11-26T23:59:59")]}, "g")
    assert titles(cache, date(2026, 11, 26)) == ["Ping", "Pong"]
    assert titles(cache, date(2026, 11, 25)) == [] and titles(cache, date(2026, 11, 27)) == []


def test_a_day_with_nothing_and_a_broken_cache_give_an_empty_list():
    assert cc.events_for_day(sample(), date(2030, 1, 1)) == []
    for junk in (None, {}, {"events": None}, {"events": [None, 3, {"start": "x"}, {"start": "2026-11-26T10:00:00"}]}, [], "x"):
        assert cc.events_for_day(junk, date(2026, 11, 26)) == []


def test_events_keep_their_feed_color_and_id():
    first = cc.events_for_day(sample(), date(2026, 11, 26))
    colors = {e["title"]: (e["feed_id"], e["color"]) for e in first}
    assert colors["Standup"] == ("a", BLUE) and colors["Dentist"] == ("b", GREEN)


# --- month_summary ---------------------------------------------------------------------------------------------------

def test_month_summary_lists_distinct_colors_per_day_in_feed_order():
    summary = cc.month_summary(sample(), 2026, 11)
    assert summary[26] == [BLUE, GREEN]
    assert summary[25] == [BLUE, GREEN]                                         # Trip (a) and Night shift (b)
    assert summary[27] == [BLUE] and 28 not in summary and 24 not in summary


def test_month_summary_caps_colors_and_clips_to_the_month():
    palette = ["#111111", "#222222", "#333333", "#444444"]
    feeds = [feed("f%d" % i, color=c) for i, c in enumerate(palette)]
    events = {"f%d" % i: [ev("x", "2026-11-10T10:00:00", "2026-11-10T11:00:00")] for i in range(4)}
    events["f0"].append(ev("long", "2026-10-30T00:00:00", "2026-12-03T00:00:00", True))
    cache = cc.build_cache(feeds, events, "g")
    assert cc.month_summary(cache, 2026, 11)[10] == ["#111111", "#222222", "#333333"]
    assert cc.month_summary(cache, 2026, 11, max_colors=1)[10] == ["#111111"]
    assert sorted(cc.month_summary(cache, 2026, 11)) == list(range(1, 31))     # the long event marks the whole month
    assert cc.month_summary(cache, 2026, 12)[1] == ["#111111"] and 3 not in cc.month_summary(cache, 2026, 12)


def test_month_summary_survives_bad_input():
    assert cc.month_summary({}, 2026, 11) == {}
    assert cc.month_summary(None, 2026, 11) == {}
    assert cc.month_summary(sample(), 2026, 13) == {}
