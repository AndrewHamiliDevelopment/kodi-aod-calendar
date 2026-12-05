"""The window property the TV reads for the Claude status: written compact and capped, read back strictly."""
from __future__ import annotations

import json

import pytest
import xbmcgui

from resources.lib import claude_summary as cs
from resources.lib import ipc


class FakeWindow:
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


OK = cs.Summary("ok", (1, 0, 2, 0, 3, 0), (("Home Server", "needs_you"), ("Docs", "working")))


def test_the_property_name_and_cap_are_the_documented_ones():
    assert ipc.PROP_CLAUDE_STATUS == "alarmclock.claude_status" and ipc.MAX_CLAUDE_BYTES == 512


def test_publishing_writes_the_compact_json_and_reading_gives_the_summary_back(window):
    ipc.publish_claude_status(OK)
    assert window[ipc.PROP_CLAUDE_STATUS] == cs.to_json(OK)
    assert ipc.read_claude_status() == OK


def test_nothing_published_reads_as_none(window):
    assert ipc.read_claude_status() is None


def test_publishing_none_clears_the_property(window):
    ipc.publish_claude_status(OK)
    ipc.publish_claude_status(None)
    assert ipc.PROP_CLAUDE_STATUS not in window and ipc.read_claude_status() is None


def test_clear_is_harmless_when_nothing_is_there(window):
    ipc.clear_claude_status()
    ipc.clear_claude_status()
    assert window == {}


def test_a_new_summary_replaces_the_old_one(window):
    ipc.publish_claude_status(OK)
    offline = cs.offline("unreachable", "2026-12-02T10:15")
    ipc.publish_claude_status(offline)
    assert ipc.read_claude_status() == offline


def test_an_oversize_summary_is_trimmed_to_the_cap_when_published(window):
    rows = tuple(("中" * 24, "idle") for _ in range(12))
    ipc.publish_claude_status(cs.Summary("ok", (0, 0, 0, 0, 12, 0), rows))
    assert len(window[ipc.PROP_CLAUDE_STATUS].encode("utf-8")) <= ipc.MAX_CLAUDE_BYTES
    assert len(ipc.read_claude_status().agents) < 12


@pytest.mark.parametrize("raw", [
    "", "not json", "[]", "{}", '{"v":2,"s":"ok","c":[0,0,0,0,0,0],"a":[]}', '{"v":1,"s":"ok","c":[0,0,0,0,0],"a":[]}',
    '{"v":1,"s":"ok","c":[0,0,0,0,0,0],"a":[["[B]x","idle"]]}', '{"v":1,"s":"ok","c":[0,0,0,0,0,0],"a":[],"token":"x"}',
    json.dumps({"v": 1, "s": "ok", "c": [0] * 6, "a": [], "pad": "x" * 600}),
])
def test_a_property_that_is_not_exactly_a_summary_reads_as_none(window, raw):
    window[ipc.PROP_CLAUDE_STATUS] = raw
    assert ipc.read_claude_status() is None


def test_reading_never_raises_even_when_the_window_does(monkeypatch):
    class Broken:
        def __init__(self, window_id=0):
            pass

        def getProperty(self, key):
            raise RuntimeError("no window")

    monkeypatch.setattr(xbmcgui, "Window", Broken)
    assert ipc.read_claude_status() is None


def test_other_properties_are_left_alone(window):
    window[ipc.PROP_CALENDAR_POLLED] = '{"last_ok":null,"failing":0}'
    window[ipc.PROP_RINGING] = '{"x":1}'
    ipc.publish_claude_status(OK)
    ipc.clear_claude_status()
    assert window == {ipc.PROP_CALENDAR_POLLED: '{"last_ok":null,"failing":0}', ipc.PROP_RINGING: '{"x":1}'}


def test_the_published_text_holds_no_secret_shaped_field(window):
    ipc.publish_claude_status(cs.Summary("source", why="error", code="command_timeout"))
    text = window[ipc.PROP_CLAUDE_STATUS]
    assert all(word not in text for word in ("token", "url", "http", "password", "Bearer"))
