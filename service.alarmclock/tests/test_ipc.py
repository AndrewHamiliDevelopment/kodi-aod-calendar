from __future__ import annotations

import json
import time

import pytest
import xbmc
import xbmcgui

from resources.lib import ipc
from tests.helpers import T


class FakeWindow:
    """Dict-backed stand-in for xbmcgui.Window(10000); every instance shares one store."""
    store: dict = {}

    def __init__(self, window_id=0):
        self.window_id = window_id

    def setProperty(self, key, value):
        FakeWindow.store[key] = value

    def getProperty(self, key):
        return FakeWindow.store.get(key, "")

    def clearProperty(self, key):
        FakeWindow.store.pop(key, None)


@pytest.fixture
def window(monkeypatch):
    FakeWindow.store = {}
    monkeypatch.setattr(xbmcgui, "Window", FakeWindow)
    return FakeWindow.store


@pytest.fixture
def recorded(monkeypatch):
    calls = []
    monkeypatch.setattr(xbmc, "executebuiltin", lambda builtin, *a, **k: calls.append(builtin))
    return calls


# --- commands ------------------------------------------------------------------------

def test_send_command_builds_notifyall(recorded):
    ipc.send_command("snooze")
    assert recorded == ['NotifyAll(service.alarmclock,command,{"cmd": "snooze"})']


@pytest.mark.parametrize("cmd", ["snooze", "dismiss", "close_aod"])
def test_send_command_accepts_whitelist(recorded, cmd):
    ipc.send_command(cmd)
    assert recorded == ['NotifyAll(service.alarmclock,command,{"cmd": "%s"})' % cmd]


def test_send_command_rejects_unknown(recorded):
    with pytest.raises(ValueError):
        ipc.send_command("format_disk")
    assert recorded == []


def test_notify_config_changed(recorded):
    ipc.notify_config_changed()
    assert recorded == ["NotifyAll(service.alarmclock,config_changed)"]


def test_open_aod(recorded):
    ipc.open_aod()
    assert recorded == ["RunScript(service.alarmclock,aod)"]


def test_open_aod_auto(recorded):
    ipc.open_aod(auto=True)
    assert recorded == ["RunScript(service.alarmclock,aod,auto)"]


def test_open_aod_not_auto_is_the_plain_command(recorded):
    ipc.open_aod(auto=False)
    assert recorded == ["RunScript(service.alarmclock,aod)"]


# --- parse_notification --------------------------------------------------------------

def test_parse_notification():
    assert ipc.parse_notification("service.alarmclock", "Other.command", '{"cmd": "dismiss"}') == ("command", {"cmd": "dismiss"})
    assert ipc.parse_notification("other.addon", "Other.command", '{"cmd": "dismiss"}') is None
    assert ipc.parse_notification("service.alarmclock", "Other.command", "not json") is None
    assert ipc.parse_notification("service.alarmclock", "Other.command", '{"cmd": "rm -rf"}') is None


def test_parse_accepts_list_wrapped_json_string():
    data = json.dumps([json.dumps({"cmd": "dismiss"})])
    assert data == '["{\\"cmd\\": \\"dismiss\\"}"]'
    assert ipc.parse_notification("service.alarmclock", "Other.command", data) == ("command", {"cmd": "dismiss"})


def test_parse_accepts_list_with_object():
    assert ipc.parse_notification("service.alarmclock", "Other.command", '[{"cmd": "snooze"}]') == ("command", {"cmd": "snooze"})


def test_parse_accepts_bare_object():
    assert ipc.parse_notification("service.alarmclock", "Other.command", '{"cmd": "close_aod"}') == ("command", {"cmd": "close_aod"})


@pytest.mark.parametrize("data", [
    "", "[]", "[1]", "[\"not json\"]", '["[1, 2]"]', '"dismiss"', "42", "null", "[null]",
    "{}", '{"other": "x"}', '{"cmd": 5}', '{"cmd": null}', '{"cmd": ["snooze"]}', '[{"cmd": "rm -rf"}]',
])
def test_parse_rejects_malformed_payloads(data):
    assert ipc.parse_notification("service.alarmclock", "Other.command", data) is None


def test_parse_never_raises_on_non_string_data():
    assert ipc.parse_notification("service.alarmclock", "Other.command", None) is None


def test_parse_rejects_wrong_method():
    assert ipc.parse_notification("service.alarmclock", "Other.other", '{"cmd": "dismiss"}') is None
    assert ipc.parse_notification("service.alarmclock", "command", '{"cmd": "dismiss"}') is None


def test_parse_config_changed_ignores_data():
    assert ipc.parse_notification("service.alarmclock", "Other.config_changed", "") == ("config_changed", {})
    assert ipc.parse_notification("service.alarmclock", "Other.config_changed", "garbage") == ("config_changed", {})
    assert ipc.parse_notification("service.alarmclock", "Other.config_changed", '{"x": 1}') == ("config_changed", {})


def test_parse_config_changed_foreign_sender():
    assert ipc.parse_notification("other.addon", "Other.config_changed", "") is None


# --- window properties ---------------------------------------------------------------

def test_property_round_trips(window):
    ipc.publish_ringing({"label": "x", "alarm_id": "a1"})
    assert ipc.read_ringing()["alarm_id"] == "a1"
    ipc.publish_ringing(None)
    assert ipc.read_ringing() is None
    ipc.publish_preview({"mode": "analog"})
    assert ipc.read_preview() == {"mode": "analog"}
    ipc.publish_preview(None)
    assert ipc.read_preview() is None
    ipc.publish_aod_open(True)
    assert ipc.is_aod_open() is True
    ipc.publish_aod_open(False)
    assert ipc.is_aod_open() is False
    ipc.publish_snooze(T(2026, 11, 16, 6, 39, 10))
    assert ipc.read_snooze() == T(2026, 11, 16, 6, 39, 10)
    ipc.publish_snooze(None)
    assert ipc.read_snooze() is None


def test_properties_use_documented_names_and_formats(window):
    ipc.publish_ringing({"alarm_id": "a1"})
    ipc.publish_preview({"mode": "analog"})
    ipc.publish_snooze(T(2026, 11, 16, 6, 39, 10))
    ipc.publish_aod_open(True)
    assert json.loads(window["alarmclock.ringing"]) == {"alarm_id": "a1"}
    stored = json.loads(window["alarmclock.preview"])
    assert stored["aod"] == {"mode": "analog"} and set(stored) == {"aod", "expires_at"}
    assert window["alarmclock.snooze_until"] == "2026-11-16T06:39:10"
    assert window["alarmclock.aod_open"] == "true"


def test_publish_none_and_false_clear_properties(window):
    for key in ("alarmclock.ringing", "alarmclock.preview", "alarmclock.snooze_until", "alarmclock.aod_open"):
        window[key] = "something"
    ipc.publish_ringing(None)
    ipc.publish_preview(None)
    ipc.publish_snooze(None)
    ipc.publish_aod_open(False)
    assert window == {}


def test_unset_properties_read_as_empty(window):
    assert ipc.read_ringing() is None
    assert ipc.read_preview() is None
    assert ipc.read_snooze() is None
    assert ipc.is_aod_open() is False


def test_corrupt_property_reads_as_none(window):
    window["alarmclock.preview"] = "{bad"
    assert ipc.read_preview() is None


def test_corrupt_ringing_reads_as_none(window):
    window["alarmclock.ringing"] = "{bad"
    assert ipc.read_ringing() is None


def test_non_object_json_reads_as_none(window):
    window["alarmclock.ringing"] = "[1, 2]"
    window["alarmclock.preview"] = '"text"'
    assert ipc.read_ringing() is None
    assert ipc.read_preview() is None


def test_garbage_snooze_reads_as_none(window):
    window["alarmclock.snooze_until"] = "not a time"
    assert ipc.read_snooze() is None


def test_aod_open_only_true_for_true(window):
    window["alarmclock.aod_open"] = "yes"
    assert ipc.is_aod_open() is False
    window["alarmclock.aod_open"] = "true"
    assert ipc.is_aod_open() is True



# --- hostile payloads ------------------------------------------------------------------

def _parse(data):
    return ipc.parse_notification("service.alarmclock", "Other.command", data)


def test_parse_survives_deeply_nested_json():
    assert _parse("[" * 100000) is None
    assert _parse('["' + "[" * 100000 + '"]') is None


def test_parse_survives_deep_nesting_within_size_cap():
    assert _parse("[" * 3000 + "]" * 3000) is None
    nested = "[" * 2000 + "]" * 2000  # 4000 bytes: under the cap, so only the RecursionError guard stops it
    assert len(nested) <= ipc.MAX_NOTIFICATION_BYTES
    assert _parse(nested) is None
    # inner string holding deep nesting, outer under the cap
    assert _parse(json.dumps(["[" * 1500 + "]" * 1500])) is None


def test_parse_rejects_oversize_valid_payload():
    pad = "x" * ipc.MAX_NOTIFICATION_BYTES
    data = json.dumps({"cmd": "snooze", "pad": pad})
    assert len(data) > ipc.MAX_NOTIFICATION_BYTES
    assert _parse(data) is None


def test_parse_accepts_valid_payload_exactly_at_cap():
    base = json.dumps({"cmd": "snooze", "pad": ""})
    data = json.dumps({"cmd": "snooze", "pad": "x" * (ipc.MAX_NOTIFICATION_BYTES - len(base))})
    assert len(data) == ipc.MAX_NOTIFICATION_BYTES
    assert _parse(data) == ("command", {"cmd": "snooze"})


def test_parse_rejects_oversize_inner_string():
    inner = json.dumps({"cmd": "snooze", "pad": "x" * ipc.MAX_NOTIFICATION_BYTES})
    assert len(inner) > ipc.MAX_NOTIFICATION_BYTES
    assert _parse(json.dumps([inner])) is None


def test_parse_handles_bytes():
    assert _parse(b'{"cmd": "dismiss"}') == ("command", {"cmd": "dismiss"})
    assert _parse(b"x" * (ipc.MAX_NOTIFICATION_BYTES + 1)) is None
    assert _parse(b"\xff\xfe") is None


@pytest.mark.parametrize("data", [None, 5, [], {}, 1.5])
def test_parse_rejects_non_text_data(data):
    assert _parse(data) is None


# --- preview property: size cap and tolerant parsing ---------------------------------------------

def test_preview_read_ignores_oversize_text(window):
    window[ipc.PROP_PREVIEW] = '{"aod": {"mode": "%s"}, "expires_at": %r}' % (
        "x" * (ipc.MAX_PREVIEW_BYTES + ipc.PREVIEW_ENVELOPE_BYTES + 1), time.time() + 60)
    assert ipc.read_preview() is None


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", '"text"', "7", "null", "{"])
def test_preview_read_is_tolerant(window, raw):
    window[ipc.PROP_PREVIEW] = raw
    assert ipc.read_preview() is None


def test_preview_publish_refuses_oversize(window):
    with pytest.raises(ValueError):
        ipc.publish_preview({"x": "y" * (ipc.MAX_PREVIEW_BYTES + 1)})
    assert ipc.PROP_PREVIEW not in window


# --- preview time-to-live ---------------------------------------------------------------------------

class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_preview_is_stored_in_an_envelope_with_an_expiry(window):
    clock = Clock()
    ipc.publish_preview({"mode": "analog"}, now=clock)
    assert json.loads(window[ipc.PROP_PREVIEW]) == {"aod": {"mode": "analog"},
                                                    "expires_at": 1000.0 + ipc.PREVIEW_TTL_SECONDS}
    assert ipc.PREVIEW_TTL_SECONDS == 120.0
    assert ipc.read_preview(now=clock) == {"mode": "analog"}


def test_preview_expires_with_an_injected_clock(window):
    clock = Clock()
    ipc.publish_preview({"mode": "analog"}, now=clock)
    clock.t += ipc.PREVIEW_TTL_SECONDS - 0.5
    assert ipc.read_preview(now=clock) == {"mode": "analog"}
    clock.t += 0.5
    assert ipc.read_preview(now=clock) is None
    clock.t += 1000
    assert ipc.read_preview(now=clock) is None


def test_republishing_restarts_the_clock(window):
    clock = Clock()
    ipc.publish_preview({"mode": "analog"}, now=clock)
    clock.t += 100
    ipc.publish_preview({"mode": "calendar"}, now=clock)
    clock.t += 100                                         # 200 s after the first publish, 100 after the second
    assert ipc.read_preview(now=clock) == {"mode": "calendar"}


def test_publishing_none_clears_at_once(window):
    clock = Clock()
    ipc.publish_preview({"mode": "analog"}, now=clock)
    ipc.publish_preview(None, now=clock)
    assert ipc.PROP_PREVIEW not in window and ipc.read_preview(now=clock) is None


@pytest.mark.parametrize("raw", [
    '{"mode": "analog"}',                                   # a plain pre-upgrade payload
    '{"aod": {"mode": "analog"}}',                          # no expiry
    '{"aod": {"mode": "analog"}, "expires_at": "9999999999"}',
    '{"aod": {"mode": "analog"}, "expires_at": true}',
    '{"aod": {"mode": "analog"}, "expires_at": null}',
    '{"aod": {"mode": "analog"}, "expires_at": NaN}',
    '{"aod": {"mode": "analog"}, "expires_at": Infinity}',
    '{"aod": {"mode": "analog"}, "expires_at": 1050}',      # already past
    '{"aod": {"mode": "analog"}, "expires_at": 99999}',     # further ahead than the TTL allows
    '{"aod": ["x"], "expires_at": 1060}',                   # aod is not an object
    '{"aod": null, "expires_at": 1060}',
])
def test_preview_without_a_valid_expiry_is_ignored(window, raw):
    window[ipc.PROP_PREVIEW] = raw
    assert ipc.read_preview(now=Clock(1060.0)) is None


def test_a_valid_hand_made_envelope_is_read(window):
    window[ipc.PROP_PREVIEW] = '{"aod": {"mode": "analog"}, "expires_at": 1100}'
    assert ipc.read_preview(now=Clock(1060.0)) == {"mode": "analog"}


def test_the_size_cap_applies_to_the_aod_section_not_the_envelope(window):
    ipc.publish_preview({"x": "y" * (ipc.MAX_PREVIEW_BYTES - 200)})          # fits with the wrapper on top
    assert ipc.read_preview() is not None
    with pytest.raises(ValueError):
        ipc.publish_preview({"x": "y" * ipc.MAX_PREVIEW_BYTES})


# --- the AOD window's heartbeat (upgrade lifecycle) ---------------------------------------------------------------

def test_publish_aod_open_stamps_the_heartbeat_and_closing_clears_both(window):
    ipc.publish_aod_open(True, now=lambda: 1000.0)
    assert window["alarmclock.aod_open"] == "true" and float(window["alarmclock.aod_beat"]) == 1000.0
    ipc.publish_aod_open(False)
    assert window == {}


def test_a_window_is_alive_while_its_heartbeat_is_fresh(window):
    ipc.publish_aod_open(True, now=lambda: 1000.0)
    assert ipc.is_aod_window_alive(now=lambda: 1000.0) is True
    assert ipc.is_aod_window_alive(now=lambda: 1000.0 + ipc.AOD_BEAT_FRESH_SECONDS) is True
    assert ipc.is_aod_window_alive(now=lambda: 1000.1 + ipc.AOD_BEAT_FRESH_SECONDS) is False
    ipc.publish_aod_beat(now=lambda: 1010.0)                    # the tick thread beats again
    assert ipc.is_aod_window_alive(now=lambda: 1012.0) is True


def test_a_flag_without_a_heartbeat_is_not_a_live_window(window):
    window["alarmclock.aod_open"] = "true"                      # what a window of an older version, or a killed script, leaves
    assert ipc.is_aod_open() is True and ipc.is_aod_window_alive() is False


@pytest.mark.parametrize("beat", ["", "soon", "nan", "inf", "-inf", "1e999"])
def test_a_garbage_heartbeat_is_not_alive_and_never_raises(window, beat):
    window["alarmclock.aod_open"] = "true"
    window["alarmclock.aod_beat"] = beat
    assert ipc.is_aod_window_alive(now=lambda: 1000.0) is False


def test_a_heartbeat_from_the_future_is_not_alive(window):
    ipc.publish_aod_open(True, now=lambda: 5000.0)              # the clock stepped back since
    assert ipc.is_aod_window_alive(now=lambda: 1000.0) is False


def test_a_heartbeat_without_the_flag_is_not_alive(window):
    ipc.publish_aod_beat(now=lambda: 1000.0)
    assert ipc.is_aod_window_alive(now=lambda: 1000.0) is False


# --- the calendar freshness summary (1.2.2) ------------------------------------------------------------------------

def test_calendar_polled_round_trip_and_the_documented_name_and_shape(window):
    ipc.publish_calendar_polled("2026-11-26T09:29:58", 2)
    assert ipc.PROP_CALENDAR_POLLED == "alarmclock.calendar_polled"
    assert window["alarmclock.calendar_polled"] == '{"last_ok":"2026-11-26T09:29:58","failing":2}'   # compact JSON
    assert ipc.read_calendar_polled() == ipc.CalendarPolled(T(2026, 11, 26, 9, 29, 58), 2)


def test_calendar_polled_before_the_first_success_has_a_null_stamp(window):
    ipc.publish_calendar_polled(None, 1)
    assert json.loads(window["alarmclock.calendar_polled"]) == {"last_ok": None, "failing": 1}
    assert ipc.read_calendar_polled() == ipc.CalendarPolled(None, 1)


def test_calendar_polled_is_none_when_absent_and_after_clearing(window):
    assert ipc.read_calendar_polled() is None
    ipc.publish_calendar_polled("2026-11-26T09:29:58", 0)
    ipc.clear_calendar_polled()
    assert ipc.read_calendar_polled() is None and "alarmclock.calendar_polled" not in window


@pytest.mark.parametrize("raw", [
    "not json", "[]", "5", "null", '"x"', "{}", '{"failing": 1}', '{"last_ok": null}',
    '{"last_ok": null, "failing": -1}', '{"last_ok": null, "failing": 1.5}', '{"last_ok": null, "failing": "1"}',
    '{"last_ok": null, "failing": true}', '{"last_ok": 5, "failing": 0}', '{"last_ok": ["x"], "failing": 0}',
    '{"last_ok": "yesterday", "failing": 0}', '{"last_ok": "", "failing": 0}',
    '{"last_ok": "2026-11-26T09:29:58+00:00", "failing": 0}',               # a time zone: the TV compares naive times
    "[" * 5000,                                                             # deep nesting must not raise
])
def test_calendar_polled_rejects_bad_payloads_without_raising(window, raw):
    window["alarmclock.calendar_polled"] = raw
    assert ipc.read_calendar_polled() is None


def test_calendar_polled_larger_than_the_cap_is_ignored(window):
    window["alarmclock.calendar_polled"] = json.dumps({"last_ok": None, "failing": 0, "pad": "x" * ipc.MAX_POLLED_BYTES})
    assert ipc.read_calendar_polled() is None
