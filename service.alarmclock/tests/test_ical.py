"""The iCalendar reader (resources/lib/ical.py): fixtures for every feature, the window, and hostile input."""
from __future__ import annotations

import os
import random
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from resources.lib import ical

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ical"
TODAY = date(2026, 11, 26)                      # a Thursday
WINDOW_FIRST, WINDOW_LAST = date(2026, 10, 26), date(2027, 2, 26)
UTC = timezone.utc
PLUS8 = timezone(timedelta(hours=8))


def fx(name, eol="\n"):
    text = (FIXTURES / name).read_bytes().decode("utf-8")
    return text.replace("\r\n", "\n").replace("\n", eol)


def parse(source, today=TODAY, tz=UTC):
    text = fx(source) if source.endswith(".ics") else source
    return ical.parse_ics(text, today, tz)


def by_title(result, title):
    return [e for e in result.events if e["title"] == title]


def starts(result, title):
    return [e["start"] for e in by_title(result, title)]


def vevent(summary, start, end=None, extra=""):
    lines = ["BEGIN:VEVENT", "UID:%s@t" % summary, "SUMMARY:%s" % summary, "DTSTART:%s" % start]
    if end:
        lines.append("DTEND:%s" % end)
    if extra:
        lines.append(extra)
    lines.append("END:VEVENT")
    return "\n".join(lines)


def calendar_of(*events):
    return "BEGIN:VCALENDAR\nVERSION:2.0\n%s\nEND:VCALENDAR\n" % "\n".join(events)


# --- output shape ---------------------------------------------------------------------------------

def test_event_dicts_have_exactly_the_documented_keys_and_local_iso_strings():
    result = parse("allday_multiday.ics")
    assert result.events
    for event in result.events:
        assert set(event) == {"title", "start", "end", "all_day"}
        start, end = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        assert start.tzinfo is None and end.tzinfo is None and end >= start
        assert isinstance(event["all_day"], bool)


def test_events_are_sorted_by_start():
    result = parse("rrule.ics")
    keys = [(e["start"], e["end"], e["title"]) for e in result.events]
    assert keys == sorted(keys)


# --- the real Google free/busy feed -------------------------------------------------------------------

def test_the_google_fixture_holds_no_real_address():
    raw = (FIXTURES / "google_busy.ics").read_bytes()
    assert b"kail" not in raw and b"gsupport" not in raw
    assert b"user@example.com" in raw and raw.count(b"\r\n") > 100          # CRLF line ends are kept


def test_google_feed_expands_the_window_only_in_local_time():
    result = parse("google_busy.ics", tz=PLUS8)
    assert result.skipped == 0 and result.warnings == [] and not result.truncated
    assert len(result.events) == 13                                           # 20 in the file, 7 outside the window
    assert {e["title"] for e in result.events} == {"Busy"}
    assert all(not e["all_day"] for e in result.events)
    # DTSTART:20261123T023000Z is 10:30 in UTC+8
    assert "2026-11-23T10:30:00" in starts(result, "Busy")
    assert all(WINDOW_FIRST.isoformat() <= e["start"][:10] <= WINDOW_LAST.isoformat() for e in result.events)


def test_google_feed_local_zone_decides_the_day():
    # 2026-11-20T23:30Z..: the same instants fall on a different date when the device zone differs
    text = calendar_of(vevent("late", "20261120T233000Z", "20261121T003000Z"))
    assert parse(text, tz=UTC).events[0]["start"] == "2026-11-20T23:30:00"
    assert parse(text, tz=PLUS8).events[0]["start"] == "2026-11-21T07:30:00"
    assert parse(text, tz=timezone(timedelta(hours=-5))).events[0]["start"] == "2026-11-20T18:30:00"


def test_recurrence_id_events_without_a_master_are_plain_events():
    text = calendar_of(vevent("lone", "20261127T090000Z", "20261127T100000Z", "RECURRENCE-ID:20261127T090000Z"))
    assert starts(parse(text), "lone") == ["2026-11-27T09:00:00"]


# --- text level -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("eol", ["\n", "\r\n", "\r"])
def test_line_endings_crlf_lf_and_cr_parse_the_same(eol):
    expected = parse(fx("folded_text.ics")).events
    assert len(expected) == 4
    assert ical.parse_ics(fx("folded_text.ics", eol), TODAY, UTC).events == expected


def test_folded_lines_are_joined_without_the_fold_character():
    [event] = by_title(parse("folded_text.ics"), "A very long summary that the producer folded in the middle of a word "
                                                 "and again after a space and then continued with a tab")
    assert event["start"] == "2026-11-26T09:00:00"                           # DTSTART itself was folded


def test_text_escapes_and_control_characters():
    assert starts(parse("folded_text.ics"), "Lunch, then dinner; bring\\cake second line") == ["2026-11-27T12:00:00"]
    assert ical.unescape_text("a\\nb\\Nc\\,d\\;e\\\\f\\xg") == "a\nb\nc,d;e\\f\\xg"
    text = calendar_of(vevent("x", "20261127T090000Z", None).replace("SUMMARY:x", "SUMMARY:ti\\ntle\x01\x07 with   spaces"))
    assert parse(text).events[0]["title"] == "ti tle with spaces"


def test_property_names_are_case_insensitive_and_alarms_do_not_leak_into_the_event():
    result = parse("folded_text.ics")
    assert by_title(result, "lower case names")
    assert by_title(result, "With an alarm inside")[0]["start"] == "2026-11-28T12:00:00"
    assert not by_title(result, "Alarm text must not win")


def test_quoted_parameter_values_may_contain_separators():
    parsed = ical.split_line('ATTENDEE;CN="Doe, John; Jr.";ROLE=CHAIR:mailto:a@b.example')
    assert parsed == ("ATTENDEE", {"CN": "Doe, John; Jr.", "ROLE": "CHAIR"}, "mailto:a@b.example")
    assert ical.split_line("DTSTART;TZID=Europe/Paris:20261126T090000") == (
        "DTSTART", {"TZID": "Europe/Paris"}, "20261126T090000")
    assert ical.split_line("X:a:b;c") == ("X", {}, "a:b;c")


@pytest.mark.parametrize("line", ["", "no colon here", ":value", "BAD;PARAM:v", 'X;P="open:v', "SUMMARY;BROKEN"])
def test_split_line_rejects_what_is_not_a_content_line(line):
    assert ical.split_line(line) is None


def test_unfold_joins_continuations_keeps_a_leading_one_as_a_line_and_drops_blank_lines():
    assert ical.unfold("\n A\nB\n C\n\n\nD") == [" A", "BC", "D"]
    assert ical.unfold("") == []


def test_title_is_capped_and_may_be_empty():
    assert len(parse(calendar_of(vevent("x", "20261127T090000Z").replace("SUMMARY:x", "SUMMARY:" + "y" * 900))
                     ).events[0]["title"]) == ical.MAX_TITLE
    text = calendar_of("BEGIN:VEVENT\nDTSTART:20261127T090000Z\nEND:VEVENT")
    assert parse(text).events[0]["title"] == ""


# --- DTSTART / DTEND / DURATION ------------------------------------------------------------------------------

def test_utc_floating_and_z_suffix_values_with_a_utc_device():
    result = parse("timezones.ics")
    assert starts(result, "UTC") == ["2026-11-26T09:00:00"]
    assert starts(result, "Floating") == ["2026-11-26T09:00:00"]
    assert starts(result, "Z wins over TZID") == ["2026-11-28T09:00:00"]


def test_utc_converts_to_the_device_zone_but_floating_stays_put():
    result = parse("timezones.ics", tz=PLUS8)
    assert starts(result, "UTC") == ["2026-11-26T17:00:00"]
    assert starts(result, "Floating") == ["2026-11-26T09:00:00"]
    assert starts(result, "New York morning") == ["2026-11-26T22:00:00"]      # 09:00 EST is 14:00Z


def test_the_system_local_zone_is_used_when_none_is_given(us_eastern):
    result = ical.parse_ics(fx("timezones.ics"), TODAY)
    assert starts(result, "UTC") == ["2026-11-26T04:00:00"]                  # 09:00Z is 04:00 EST
    assert starts(result, "Floating") == ["2026-11-26T09:00:00"]
    assert starts(result, "New York morning") == ["2026-11-26T09:00:00"]
    assert starts(ical.parse_ics(calendar_of(vevent("jul", "20270710T120000Z")), date(2027, 7, 1)), "jul") \
        == ["2027-07-10T08:00:00"]                                           # EDT in July


def test_tzid_zone_from_the_database_and_from_the_files_own_vtimezone(monkeypatch):
    assert starts(parse("timezones.ics"), "New York morning") == ["2026-11-26T14:00:00"]
    if ical.ZoneInfo is not None:
        monkeypatch.setattr(ical, "ZoneInfo", None)                           # no tz database: VTIMEZONE only
    assert starts(parse("timezones.ics"), "New York morning") == ["2026-11-26T14:00:00"]
    assert starts(parse("timezones.ics", date(2027, 3, 10)), "Weekly across DST") == [
        "2027-03-01T14:00:00", "2027-03-08T14:00:00", "2027-03-15T13:00:00"]


def test_a_vtimezone_with_dst_rules_for_a_zone_nobody_has_heard_of():
    assert starts(parse("timezones.ics"), "Custom zone winter") == ["2026-12-10T09:00:00"]          # +01:00
    assert starts(parse("timezones.ics", date(2027, 6, 15)), "Custom zone summer") == ["2027-06-20T08:00:00"]  # +02:00


def test_a_windows_style_zone_name_resolves_through_the_files_vtimezone():
    assert starts(parse("timezones.ics"), "Outlook style zone") == ["2026-12-03T14:00:00"]


def test_recurrence_in_a_zone_keeps_the_wall_clock_across_dst():
    result = parse("timezones.ics", date(2027, 3, 10))
    assert starts(result, "Weekly across DST") == ["2027-03-01T14:00:00", "2027-03-08T14:00:00", "2027-03-15T13:00:00"]


def test_an_unknown_zone_is_treated_as_local_time_with_one_warning():
    result = parse("timezones.ics", tz=PLUS8)
    assert starts(result, "Unknown zone") == ["2026-11-27T09:00:00"]
    assert result.warnings == ["unknown time zone 'Mars/Olympus_Mons': treated as local time"]


def test_all_day_event_without_dtend_lasts_one_day_and_ignores_the_device_zone():
    result = parse("allday_multiday.ics", tz=PLUS8)
    [event] = by_title(result, "No end given")
    assert (event["start"], event["end"], event["all_day"]) == ("2026-12-01T00:00:00", "2026-12-02T00:00:00", True)


def test_all_day_multi_day_dtend_is_exclusive():
    [event] = by_title(parse("allday_multiday.ics"), "Trip")
    assert (event["start"], event["end"], event["all_day"]) == ("2026-12-24T00:00:00", "2026-12-28T00:00:00", True)


def test_all_day_with_a_duration_in_days():
    [event] = by_title(parse("allday_multiday.ics"), "Conference")
    assert (event["start"], event["end"]) == ("2026-12-10T00:00:00", "2026-12-12T00:00:00")


def test_timed_event_with_duration_and_without_any_end():
    result = parse("allday_multiday.ics")
    [event] = by_title(result, "One and a half hours")
    assert (event["start"], event["end"], event["all_day"]) == ("2026-12-05T14:30:00", "2026-12-05T16:00:00", False)
    [instant] = by_title(result, "Instant")
    assert instant["start"] == instant["end"] == "2026-12-06T10:00:00"


@pytest.mark.parametrize("duration,seconds", [("PT30M", 1800), ("P1D", 86400), ("P1W", 604800), ("PT1H30M15S", 5415),
                                              ("P1DT2H", 93600), ("-PT15M", -900)])
def test_duration_values(duration, seconds):
    assert ical._parse_duration(duration) == timedelta(seconds=seconds)


@pytest.mark.parametrize("duration", ["", "P", "PT", "soon", "1H", "PT1X"])
def test_bad_duration_values_are_rejected(duration):
    with pytest.raises(ValueError):
        ical._parse_duration(duration)


def test_dtend_before_dtstart_becomes_a_zero_length_event():
    [event] = by_title(parse("malformed.ics"), "Ends before it starts")
    assert event["start"] == event["end"] == "2026-11-28T10:00:00"


def test_multi_day_timed_event_keeps_its_real_end():
    [event] = by_title(parse("allday_multiday.ics"), "Overnight timed")
    assert (event["start"], event["end"]) == ("2026-11-27T22:00:00", "2026-11-30T08:00:00")


# --- the window -----------------------------------------------------------------------------------------------

def test_window_is_31_days_back_and_92_days_ahead_inclusive():
    assert (TODAY - WINDOW_FIRST).days == ical.WINDOW_PAST_DAYS == 31
    assert (WINDOW_LAST - TODAY).days == ical.WINDOW_FUTURE_DAYS == 92
    result = parse(calendar_of(
        vevent("before", "20261025T233000Z", "20261025T235959Z"),
        vevent("first", "20261026T000000Z", "20261026T010000Z"),
        vevent("last", "20270226T233000Z", "20270226T235959Z"),
        vevent("after", "20270227T000000Z", "20270227T010000Z"),
        vevent("touching", "20261025T230000Z", "20261026T000000Z"),
        vevent("spanning in", "20261025T230000Z", "20261026T000001Z"),
        vevent("spanning out", "20270226T230000Z", "20270227T060000Z")))
    assert sorted(e["title"] for e in result.events) == ["first", "last", "spanning in", "spanning out"]


def test_window_uses_local_dates_not_utc_dates():
    text = calendar_of(vevent("edge", "20261025T170000Z", "20261025T173000Z"))     # 01:00 on Oct 26 in UTC+8
    assert [e["start"] for e in parse(text, tz=PLUS8).events] == ["2026-10-26T01:00:00"]
    assert parse(text, tz=UTC).events == []


def test_events_far_outside_the_window_are_dropped_but_old_series_still_reach_it():
    result = parse("google_busy.ics")
    assert not [e for e in result.events if e["start"] < "2026-10-26" or e["start"] >= "2027-02-27"]
    assert len(by_title(parse("rrule.ics"), "Daily forever")) == (WINDOW_LAST - WINDOW_FIRST).days + 1


def test_a_series_that_started_before_the_window_is_only_expanded_inside_it():
    result = parse("rrule.ics")
    assert starts(result, "Every three days")[0] == "2026-10-28T06:00:00"
    assert starts(result, "Every three days")[-1] == "2026-12-30T06:00:00"     # UNTIL=20261231, every 3rd day from Jan 1


# --- RRULE ----------------------------------------------------------------------------------------------------

def test_daily_with_count():
    assert [s[:10] for s in starts(parse("rrule.ics"), "Daily count 5")] == [
        "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28"]


def test_weekly_byday_with_a_utc_until_on_a_floating_event():
    days = [s[:10] for s in starts(parse("rrule.ics"), "Weekly MWF until")]
    assert days[0] == "2026-11-02" and days[-1] == "2026-12-04"
    assert len(days) == 15                                                     # five weeks of Mo/We/Fr, Dec 4 included
    assert all(date.fromisoformat(d).weekday() in (0, 2, 4) for d in days)


def test_weekly_interval_two_with_wkst_sunday():
    days = [s[:10] for s in starts(parse("rrule.ics"), "Every other week")]
    assert days == ["2026-11-01", "2026-11-03", "2026-11-15", "2026-11-17", "2026-11-29", "2026-12-01"]


def test_monthly_nth_weekday_counts_from_dtstart_even_before_the_window():
    # 1MO from 2026-09-07 with COUNT=6: Sep 7, Oct 5 (both before the window), Nov 2, Dec 7, Jan 4, Feb 1
    assert [s[:10] for s in starts(parse("rrule.ics"), "First Monday")] == ["2026-11-02", "2026-12-07", "2027-01-04", "2027-02-01"]


def test_monthly_last_friday():
    assert [s[:10] for s in starts(parse("rrule.ics"), "Last Friday")] == ["2026-10-30", "2026-11-27", "2026-12-25", "2027-01-29"]


def test_monthly_day_31_skips_short_months_and_count_counts_real_instances():
    # Oct 31, Dec 31, Jan 31 and (4th, outside the window) Mar 31
    assert [s[:10] for s in starts(parse("rrule.ics"), "Day 31")] == ["2026-10-31", "2026-12-31", "2027-01-31"]


def test_monthly_bymonthday_and_byday_must_both_match():
    assert [s[:10] for s in starts(parse("rrule.ics"), "Friday the 13th")] == ["2026-11-13"]


def test_yearly_fourth_thursday_of_november():
    assert [s[:10] for s in starts(parse("rrule.ics"), "Fourth Thursday of November")] == ["2026-11-26"]
    assert [s[:10] for s in starts(parse("rrule.ics", date(2027, 11, 20)), "Fourth Thursday of November")] == ["2027-11-25"]


def test_yearly_all_day_anniversary():
    [event] = by_title(parse("rrule.ics"), "Birthday")
    assert (event["start"], event["end"], event["all_day"]) == ("2027-01-15T00:00:00", "2027-01-16T00:00:00", True)


def test_unsupported_rule_parts_leave_the_first_instance_and_warn():
    result = parse("rrule.ics")
    assert starts(result, "Last weekday of the month") == ["2026-11-30T16:00:00"]
    assert starts(result, "Hourly") == ["2026-11-15T08:00:00"]
    assert "unsupported recurrence (BYSETPOS): only the first instance is shown" in result.warnings
    assert "unsupported recurrence (FREQ=HOURLY): only the first instance is shown" in result.warnings
    assert len(result.warnings) == 2                                           # one per distinct problem


def test_rule_parsing_details():
    ctx = ical._Context(UTC, {}, ical.ParseResult())
    rule = ical._parse_rule("FREQ=MONTHLY;INTERVAL=2;COUNT=7;BYDAY=1MO,-1FR,SU;BYMONTH=1,7;BYMONTHDAY=1,-1;WKST=SU", ctx)
    assert (rule.freq, rule.interval, rule.count, rule.wkst) == ("MONTHLY", 2, 7, 6)
    assert rule.byday == [(1, 0), (-1, 4), (0, 6)] and rule.bymonth == [1, 7] and rule.bymonthday == [1, -1]
    assert rule.unsupported is None
    for text in ("FREQ=WEEKLY;BYDAY=1MO", "FREQ=DAILY;BYDAY=-1FR", "FREQ=YEARLY;BYDAY=1MO", "FREQ=SECONDLY", "COUNT=3",
                 "FREQ=DAILY;INTERVAL=x", "FREQ=DAILY;BYMONTHDAY=0", "FREQ=DAILY;BYMONTH=13", "FREQ=DAILY;BYDAY=XX",
                 "FREQ=DAILY;BYHOUR=9", "FREQ=DAILY;X-FANCY=1", "FREQ=DAILY;UNTIL=soon"):
        assert ical._parse_rule(text, ctx).unsupported, text


def test_a_series_of_all_day_events_honours_count_and_exdate():
    assert [s[:10] for s in starts(parse("allday_multiday.ics"), "Bin day")] == [
        "2026-11-03", "2026-11-10", "2026-11-24", "2026-12-01"]


def test_an_event_that_started_long_ago_does_not_walk_every_day_since():
    start = time.monotonic()
    text = calendar_of(vevent("old", "19700101T090000Z", "19700101T100000Z", "RRULE:FREQ=DAILY"))
    assert len(parse(text).events) == (WINDOW_LAST - WINDOW_FIRST).days + 1
    assert time.monotonic() - start < 5


def test_until_as_a_date_and_as_a_utc_instant_in_a_zone():
    text = calendar_of(
        vevent("until date", "20261120T090000Z", "20261120T093000Z", "RRULE:FREQ=DAILY;UNTIL=20261122"),
        vevent("until utc", "20261120T090000Z", "20261120T093000Z", "RRULE:FREQ=DAILY;UNTIL=20261122T090000Z"),
        vevent("until before", "20261120T090000Z", "20261120T093000Z", "RRULE:FREQ=DAILY;UNTIL=20261122T085959Z"))
    result = parse(text)
    assert [s[:10] for s in starts(result, "until date")] == ["2026-11-20", "2026-11-21", "2026-11-22"]
    assert [s[:10] for s in starts(result, "until utc")] == ["2026-11-20", "2026-11-21", "2026-11-22"]
    assert [s[:10] for s in starts(result, "until before")] == ["2026-11-20", "2026-11-21"]


def test_rdate_adds_instances():
    text = calendar_of(vevent("extra", "20261120T090000Z", "20261120T093000Z",
                              "RRULE:FREQ=DAILY;COUNT=2\nRDATE:20261201T090000Z,20261202T090000Z"))
    assert [s[:10] for s in starts(parse(text), "extra")] == ["2026-11-20", "2026-11-21", "2026-12-01", "2026-12-02"]


# --- EXDATE, RECURRENCE-ID, STATUS --------------------------------------------------------------------------------

def test_exdate_override_and_cancelled_instance_of_one_series():
    result = parse("exdate_override.ics")
    assert starts(result, "Standup") == ["2026-11-03T10:00:00", "2026-11-10T10:00:00", "2026-12-08T10:00:00"]
    assert starts(result, "Standup (moved)") == ["2026-11-25T11:30:00"]
    assert by_title(result, "Standup (cancelled)") == []


def test_exdate_with_several_values_and_with_a_zone():
    result = parse("exdate_override.ics")
    assert [s[:10] for s in starts(result, "Two exdates in one line")] == ["2026-11-20", "2026-11-22", "2026-11-24"]
    assert [s[:10] for s in starts(result, "Zone exdate")] == ["2026-11-20", "2026-11-22"]


def test_cancelled_series_and_single_events_are_removed():
    result = parse("exdate_override.ics")
    assert by_title(result, "Cancelled series") == [] and by_title(result, "Cancelled single") == []
    assert starts(result, "Confirmed") == ["2026-11-12T12:00:00"]


def test_override_without_master_is_shown_as_it_is():
    assert starts(parse("exdate_override.ics"), "Override without a master") == ["2026-11-13T12:00:00"]


def test_override_that_moves_an_instance_out_of_the_window_removes_it():
    text = calendar_of(
        vevent("series", "20261201T100000Z", "20261201T103000Z", "RRULE:FREQ=DAILY;COUNT=3"),
        vevent("series", "20300101T100000Z", "20300101T103000Z", "RECURRENCE-ID:20261202T100000Z"))
    assert [s[:10] for s in starts(parse(text), "series")] == ["2026-12-01", "2026-12-03"]


def test_override_matches_the_instance_by_uid():
    text = calendar_of(
        vevent("a", "20261201T100000Z", "20261201T103000Z", "RRULE:FREQ=DAILY;COUNT=2"),
        vevent("b", "20261201T100000Z", "20261201T103000Z", "UID:other@t\nRECURRENCE-ID:20261201T100000Z")
        .replace("UID:b@t\n", ""))
    assert len(starts(parse(text), "a")) == 2


# --- malformed input ---------------------------------------------------------------------------------------------

def test_malformed_events_are_skipped_and_the_rest_is_kept():
    result = parse("malformed.ics")
    assert result.skipped == 4                                                # no DTSTART, bad date, month 13, bad duration
    assert sorted(e["title"] for e in result.events) == [
        "Bad rule", "Ends before it starts", "Good one", "Good two", "Never closed"]
    assert starts(result, "Bad rule") == ["2026-11-27T09:00:00"]


@pytest.mark.parametrize("junk", [None, 5, b"BEGIN:VCALENDAR", "", "\x00\x01\x02", "BEGIN:VEVENT", "END:VEVENT\nEND:VEVENT",
                                  "BEGIN:VCALENDAR\nEND:VCALENDAR", "x" * 100000, ":" * 5000, "BEGIN:" * 2000,
                                  "\ud800 lone surrogate"])
def test_garbage_never_raises(junk):
    result = ical.parse_ics(junk, TODAY, UTC)
    assert result.events == [] or isinstance(result.events, list)


def test_random_bytes_and_truncated_fixtures_never_raise():
    rng = random.Random(7)
    for _ in range(40):
        blob = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 600))).decode("latin-1")
        ical.parse_ics(blob, TODAY, UTC)
    for name in ("rrule.ics", "timezones.ics", "exdate_override.ics", "allday_multiday.ics"):
        text = fx(name)
        for cut in range(0, len(text), 97):
            ical.parse_ics(text[:cut], TODAY, UTC)


def test_dates_at_the_edge_of_the_calendar_do_not_raise():
    text = calendar_of(vevent("max", "99991231T235959Z", "99991231T235959Z"),
                       vevent("min", "00010101T000000Z", "00010101T010000Z", "RRULE:FREQ=YEARLY"),
                       vevent("fine", "20261127T090000Z", "20261127T100000Z"))
    assert starts(ical.parse_ics(text, TODAY, UTC), "fine") == ["2026-11-27T09:00:00"]


# --- pathological input -----------------------------------------------------------------------------------------------

def test_event_count_is_capped_per_feed():
    many = [vevent("e%d" % i, (datetime(2026, 11, 26, 9) + timedelta(minutes=i)).strftime("%Y%m%dT%H%M%SZ"))
            for i in range(ical.MAX_EVENTS + 500)]
    result = parse(calendar_of(*many))
    assert len(result.events) == ical.MAX_EVENTS and result.truncated
    assert any("more than" in w for w in result.warnings)


def test_a_rule_that_would_make_millions_of_instances_is_bounded():
    start = time.monotonic()
    text = calendar_of(vevent("flood", "20200101T000000Z", "20200101T000100Z", "RRULE:FREQ=DAILY;COUNT=99999999"),
                       vevent("deep", "00010101T000000Z", "00010101T000100Z", "RRULE:FREQ=DAILY;COUNT=99999999"))
    result = parse(text)
    assert len(result.events) <= ical.MAX_EVENTS
    assert time.monotonic() - start < 20
    assert any("stopped" in w for w in result.warnings)                        # the year-1 series hits the period cap


def test_a_rule_that_never_matches_terminates():
    text = calendar_of(vevent("never", "20240229T090000Z", "20240229T100000Z", "RRULE:FREQ=YEARLY;BYMONTHDAY=30;BYMONTH=2"))
    assert parse(text).events == []


def test_too_many_vevent_blocks_are_ignored_with_a_warning():
    text = calendar_of(*["BEGIN:VEVENT\nEND:VEVENT"] * (ical.MAX_VEVENTS + 10))
    result = parse(text)
    assert result.skipped == ical.MAX_VEVENTS
    assert any("more than" in w for w in result.warnings)


def test_a_huge_folded_line_is_cut():
    text = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:" + "a\n b" * 200000 + "\nDTSTART:20261127T090000Z\nEND:VEVENT\nEND:VCALENDAR\n"
    result = parse(text)
    assert len(result.events) == 1 and len(result.events[0]["title"]) <= ical.MAX_TITLE


def test_warnings_are_unique_and_capped():
    events = [vevent("e%d" % i, "20261127T090000Z", None, "RRULE:FREQ=DAILY;X-PART%d=1" % i) for i in range(60)]
    result = parse(calendar_of(*events))
    assert len(result.warnings) <= ical.MAX_WARNINGS and len(set(result.warnings)) == len(result.warnings)
