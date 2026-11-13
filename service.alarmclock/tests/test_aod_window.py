"""Smoke tests: the Kodi window class is thin; its decisions are tested in test_aod_controller."""
from __future__ import annotations

import os
import re
from pathlib import Path

from resources.lib.aod import window

SOURCE = Path(window.__file__).read_text(encoding="utf-8")


def test_window_class_and_runner_exist():
    assert hasattr(window, "AodWindow")
    assert callable(window.run_aod)


def test_control_id_constants():
    assert (window.ID_ROOT, window.ID_BACKGROUND, window.ID_PLACEHOLDER, window.ID_RINGING,
            window.ID_DIM) == (9000, 9001, 9002, 9003, 9004)


def test_constructor_accepts_auto_opened_keyword():
    w = window.AodWindow("aod.xml", "/addon", "Default", "1080i", auto_opened=True)
    assert w._auto_opened is True
    assert window.AodWindow("aod.xml", "/addon", "Default", "1080i")._auto_opened is False


def test_window_module_never_imports_the_gated_playback_class():
    assert not re.search(r"\bPlayback\b", SOURCE)
    assert re.search(r"\bPlaybackReader\b", SOURCE)


def test_window_module_has_no_player_api():
    for needle in ("xbmc.Player", "Player.", "Application.", "playSFX", "stopSFX"):
        assert needle not in SOURCE


# --- lifecycle (review fixes) ----------------------------------------------------------

import pytest

from resources.lib import config, ipc


class FakeControl:
    def __init__(self):
        self.calls = []

    def setImage(self, path):
        self.calls.append(("setImage", path))

    def setColorDiffuse(self, color):
        self.calls.append(("setColorDiffuse", color))

    def setPosition(self, x, y):
        self.calls.append(("setPosition", x, y))

    def setLabel(self, text):
        self.calls.append(("setLabel", text))

    def setVisible(self, flag):
        self.calls.append(("setVisible", flag))

    def setAnimations(self, anims):
        self.calls.append(("setAnimations", anims))


class FakeThread:
    started = []

    def __init__(self, target=None, name=None, daemon=None):
        self.target = target

    def start(self):
        FakeThread.started.append(self)


@pytest.fixture
def published(monkeypatch):
    events = []
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: events.append(is_open))
    return events


ANALOG_IDS = tuple(range(9100, 9107))


@pytest.fixture
def win(monkeypatch, published):
    FakeThread.started = []
    monkeypatch.setattr(window.threading, "Thread", FakeThread)
    w = window.AodWindow("aod.xml", "/addon", "Default", "1080i")
    controls = {cid: FakeControl() for cid in (window.ID_ROOT, window.ID_BACKGROUND,
                                               window.ID_PLACEHOLDER, window.ID_DIM) + ANALOG_IDS}
    w.getControl = controls.__getitem__
    w.controls = controls
    w.props = {}
    w.setProperty = lambda key, value: w.props.__setitem__(key, value)
    native = []
    w._native_close = native
    monkeypatch.setattr(xbmcgui.WindowXML, "close", lambda self: native.append("close"))
    return w


import xbmcgui  # noqa: E402


class RecordingWindow:
    """Stands in for AodWindow in run_aod: records construction and native calls."""
    instances = []
    doModal_error = None

    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs
        self._auto_opened = kwargs.get("auto_opened", False)
        self.calls = []
        RecordingWindow.instances.append(self)

    def doModal(self):
        self.calls.append("doModal")
        if RecordingWindow.doModal_error:
            raise RecordingWindow.doModal_error

    def close(self):
        self.calls.append("close")

    def _shutdown(self):
        self.calls.append("_shutdown")


@pytest.fixture
def recording(monkeypatch):
    RecordingWindow.instances = []
    RecordingWindow.doModal_error = None
    monkeypatch.setattr(window, "AodWindow", RecordingWindow)
    return RecordingWindow


@pytest.mark.parametrize("auto", [True, False])
def test_run_aod_constructs_with_positional_args_only(recording, auto):
    window.run_aod(auto_opened=auto)
    (w,) = recording.instances
    assert w.kwargs == {}
    assert w.args[0] == "aod.xml" and w.args[2:] == ("Default", "1080i")
    assert w._auto_opened is auto


def test_run_aod_sets_auto_opened_before_do_modal(monkeypatch, recording):
    seen = []
    monkeypatch.setattr(recording, "doModal", lambda self: seen.append(self._auto_opened))
    window.run_aod(auto_opened=True)
    assert seen == [True]


def test_controller_sees_the_attribute_set_after_construction(win, monkeypatch):
    seen = []
    real = window.AodController
    monkeypatch.setattr(window, "AodController",
                        lambda **kw: seen.append(kw["auto_opened"]) or real(**kw))
    win._auto_opened = True  # what run_aod does
    win.onInit()
    assert seen == [True]


def test_run_aod_finally_uses_shutdown_never_close(recording):
    window.run_aod()
    (w,) = recording.instances
    assert w.calls == ["doModal", "_shutdown"]


def test_run_aod_still_shuts_down_when_do_modal_raises(recording):
    recording.doModal_error = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        window.run_aod()
    assert recording.instances[0].calls == ["doModal", "_shutdown"]


def test_shutdown_is_idempotent_and_publishes_false_once(win, published):
    win._shutdown()
    win._shutdown()
    assert published == [False]
    assert win._stop.is_set()
    assert win._native_close == []


def test_close_twice_calls_native_close_once(win, published):
    win.close()
    win.close()
    assert win._native_close == ["close"]
    assert published == [False]


def test_shutdown_then_close_still_closes_native_once(win):
    win._shutdown()
    win.close()
    win.close()
    assert win._native_close == ["close"]


def test_run_aod_path_makes_no_native_close_and_clears_flag(monkeypatch, published):
    native = []
    monkeypatch.setattr(xbmcgui.WindowXML, "close", lambda self: native.append("close"))
    monkeypatch.setattr(xbmcgui.WindowXML, "doModal", lambda self: (_ for _ in ()).throw(
        RuntimeError("modal died")))
    with pytest.raises(RuntimeError):
        window.run_aod()
    assert native == []
    assert published == [False]


def test_first_oninit_applies_view_starts_one_thread_and_publishes(win, published):
    win.onInit()
    assert FakeThread.started and len(FakeThread.started) == 1
    assert published == [True]
    assert any(c[0] == "setColorDiffuse" for c in win.controls[window.ID_BACKGROUND].calls)


def test_oninit_reentry_reapplies_view_and_current_offset_without_new_thread(win, published):
    win.onInit()
    monitor = win._monitor
    win._controller._is_playing = lambda: False  # the real reader would call the JSON-RPC stub
    win._controller._read_ringing = lambda: None
    win._controller.tick()
    offset = win._controller.current_offset()
    for cid in (window.ID_BACKGROUND, window.ID_DIM, window.ID_ROOT):
        win.controls[cid].calls.clear()
    win.onInit()
    assert len(FakeThread.started) == 1
    assert win._monitor is monitor
    assert ("setPosition",) + offset in win.controls[window.ID_ROOT].calls
    for cid in (window.ID_BACKGROUND, window.ID_DIM):
        names = [c[0] for c in win.controls[cid].calls]
        assert "setImage" in names and "setColorDiffuse" in names


def test_oninit_failure_cleans_up(win, published, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no controls")

    win.getControl = boom
    win.onInit()
    assert published[-1] is False
    assert win._stop.is_set()
    assert win._native_close == ["close"]


# --- analog mode ----------------------------------------------------------------------------

import copy  # noqa: E402
from datetime import datetime  # noqa: E402

from resources.lib.aod import modes_analog  # noqa: E402


def analog_config(**over):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "analog"
    cfg["aod"]["analog"].update(over)
    return cfg


@pytest.fixture
def analog_win(win, monkeypatch):
    state = {"cfg": analog_config()}
    monkeypatch.setattr(window.config, "read_config", lambda path: copy.deepcopy(state["cfg"]))
    win.state = state
    return win


def analog_calls(win, cid, name):
    return [c for c in win.controls[cid].calls if c[0] == name]


def test_control_ids_for_analog():
    assert (window.ID_ANALOG, window.ID_ANALOG_DIAL, window.ID_ANALOG_HOUR, window.ID_ANALOG_MINUTE,
            window.ID_ANALOG_SECOND, window.ID_ANALOG_CAP, window.ID_ANALOG_DATE) == (
        9100, 9101, 9102, 9103, 9104, 9105, 9106)
    assert (modes_analog.ID_DIAL, modes_analog.ID_HOUR, modes_analog.ID_MINUTE, modes_analog.ID_SECOND,
            modes_analog.ID_CAP, modes_analog.ID_DATE) == tuple(range(9101, 9107))


def test_digital_mode_sets_the_property_and_has_no_analog(win):
    win.onInit()
    assert win.props["mode"] == "digital"
    assert win._analog is None
    assert analog_calls(win, window.ID_ANALOG_DIAL, "setImage") == []


def test_analog_mode_creates_and_applies_analog(analog_win):
    win = analog_win
    win.onInit()
    assert win.props["mode"] == "analog"
    assert isinstance(win._analog, modes_analog.AnalogMode)
    (call,) = analog_calls(win, window.ID_ANALOG_DIAL, "setImage")
    assert call[1].endswith(os.path.join("resources", "media", "analog", "classic", "dial.png"))
    assert analog_calls(win, window.ID_ANALOG_HOUR, "setColorDiffuse") == [("setColorDiffuse", "FFFFFFFF")]


def test_tick_drives_the_analog_hands(analog_win, monkeypatch):
    win = analog_win
    win.onInit()
    seen = []
    monkeypatch.setattr(win._analog, "tick", lambda now: seen.append(now))
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None
    win._tick_once()
    assert len(seen) == 1 and isinstance(seen[0], datetime)


def test_tick_does_not_touch_analog_in_other_modes(win):
    win.onInit()
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None
    win._tick_once()
    assert all(not analog_calls(win, cid, "setAnimations") for cid in ANALOG_IDS)


def test_tick_really_rotates_a_hand(analog_win):
    win = analog_win
    win.onInit()
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None
    win._tick_once()
    assert len(analog_calls(win, window.ID_ANALOG_HOUR, "setAnimations")) == 1


def test_a_failing_analog_tick_does_not_stop_the_window_tick(analog_win, monkeypatch):
    win = analog_win
    win.onInit()
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))

    def boom(now):
        raise RuntimeError("analog broke")

    monkeypatch.setattr(win._analog, "tick", boom)
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None
    win._tick_once()
    assert errors
    assert win.controls[window.ID_PLACEHOLDER].calls                        # the base tick still applied


def test_hot_swap_digital_to_analog_and_back(win, monkeypatch):
    state = {"cfg": copy.deepcopy(config.DEFAULT_CONFIG)}
    monkeypatch.setattr(window.config, "read_config", lambda path: copy.deepcopy(state["cfg"]))
    win.onInit()
    assert win._analog is None
    state["cfg"] = analog_config(face="bold")
    win.reload_view()
    assert win.props["mode"] == "analog"
    assert win._analog is not None
    assert analog_calls(win, window.ID_ANALOG_DIAL, "setImage")[-1][1].endswith(os.path.join("analog", "bold", "dial.png"))
    state["cfg"] = copy.deepcopy(config.DEFAULT_CONFIG)
    win.reload_view()
    assert win.props["mode"] == "digital"
    assert win._analog is None
    assert win._native_close == []                                          # the window stays open


def test_hot_swap_within_analog_reuses_the_mode_and_reapplies(analog_win):
    win = analog_win
    win.onInit()
    mode = win._analog
    win.state["cfg"] = analog_config(face="minimal", hand_color="#FF0000")
    win.reload_view()
    assert win._analog is mode
    assert analog_calls(win, window.ID_ANALOG_DIAL, "setImage")[-1][1].endswith(os.path.join("analog", "minimal", "dial.png"))
    assert analog_calls(win, window.ID_ANALOG_HOUR, "setColorDiffuse")[-1] == ("setColorDiffuse", "FFFF0000")


def test_oninit_reentry_reapplies_analog(analog_win):
    win = analog_win
    win.onInit()
    for cid in ANALOG_IDS:
        win.controls[cid].calls.clear()
    win.onInit()
    assert analog_calls(win, window.ID_ANALOG_DIAL, "setImage")
    assert analog_calls(win, window.ID_ANALOG_CAP, "setColorDiffuse")
    assert len(FakeThread.started) == 1


def test_an_analog_failure_in_apply_view_keeps_the_background_applied(analog_win, monkeypatch):
    win = analog_win
    monkeypatch.setattr(window.log, "error", lambda *a: None)

    class Broken(modes_analog.AnalogMode):
        def apply(self, cfg):
            raise RuntimeError("analog broke")

    monkeypatch.setattr(window, "AnalogMode", Broken)
    win.onInit()
    assert any(c[0] == "setColorDiffuse" for c in win.controls[window.ID_BACKGROUND].calls)
    assert FakeThread.started                                               # the window started anyway
    assert published_is_open(win)


def published_is_open(win):
    return not win._stop.is_set()


# --- calendar mode ---------------------------------------------------------------------------

from collections import defaultdict  # noqa: E402

from resources.lib.aod import modes_calendar  # noqa: E402

CALENDAR_IDS = tuple(range(9200, 9333))


def calendar_config(**over):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "calendar"
    cfg["aod"]["calendar"].update(over)
    return cfg


@pytest.fixture
def cal_win(win, monkeypatch):
    state = {"cfg": calendar_config()}
    monkeypatch.setattr(window.config, "read_config", lambda path: copy.deepcopy(state["cfg"]))
    pool = defaultdict(FakeControl, win.controls)
    win.getControl = pool.__getitem__
    win.controls = pool
    win.state = state
    return win


def cal_calls(win, cid, name):
    return [c for c in win.controls[cid].calls if c[0] == name]


def idle(win):
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None


def test_control_ids_for_calendar():
    assert (window.ID_CALENDAR, window.ID_CALENDAR_MONTH, window.ID_CALENDAR_WEEKDAY_FIRST,
            window.ID_CALENDAR_DAY_FIRST, window.ID_CALENDAR_WEEK_FIRST, window.ID_CALENDAR_TODAY,
            window.ID_CALENDAR_MARKER_FIRST, window.ID_CALENDAR_TIME, window.ID_CALENDAR_DATE,
            window.ID_CALENDAR_NEXT) == (9200, 9201, 9202, 9210, 9260, 9270, 9280, 9330, 9331, 9332)


def test_calendar_mode_creates_and_applies_calendar(cal_win):
    win = cal_win
    win.onInit()
    assert win.props["mode"] == "calendar"
    assert isinstance(win._calendar, modes_calendar.CalendarMode)
    assert win._analog is None
    assert cal_calls(win, window.ID_CALENDAR_WEEKDAY_FIRST, "setLabel")
    (call,) = cal_calls(win, window.ID_CALENDAR_TODAY, "setImage")
    assert call[1].endswith(os.path.join("resources", "media", "white.png"))


def test_the_calendar_gets_the_snooze_reader_and_the_alarms(cal_win):
    win = cal_win
    win.state["cfg"]["alarms"] = [{"id": "a1", "enabled": True, "time": "06:30", "days": [1]}]
    win.onInit()
    assert win._calendar._read_snooze is ipc.read_snooze
    assert win._calendar._alarms == win.state["cfg"]["alarms"]


def test_other_modes_have_no_calendar(win):
    win.onInit()
    assert win._calendar is None


def test_tick_drives_the_calendar(cal_win, monkeypatch):
    win = cal_win
    win.onInit()
    seen = []
    monkeypatch.setattr(win._calendar, "tick", lambda now: seen.append(now))
    idle(win)
    win._tick_once()
    assert len(seen) == 1 and isinstance(seen[0], datetime)


def test_tick_really_draws_the_calendar(cal_win):
    win = cal_win
    win.onInit()
    idle(win)
    win._tick_once()
    assert cal_calls(win, window.ID_CALENDAR_TIME, "setLabel")
    assert cal_calls(win, window.ID_CALENDAR_MONTH, "setLabel")


def test_tick_does_not_touch_the_calendar_in_other_modes(win, monkeypatch):
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    win.onInit()
    idle(win)
    win._tick_once()                    # the plain fixture has no calendar controls: touching one would log
    assert win._calendar is None and not errors


def test_a_failing_calendar_tick_does_not_stop_the_window_tick(cal_win, monkeypatch):
    win = cal_win
    win.onInit()
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))

    def boom(now):
        raise RuntimeError("calendar broke")

    monkeypatch.setattr(win._calendar, "tick", boom)
    idle(win)
    win._tick_once()
    assert errors
    assert win.controls[window.ID_PLACEHOLDER].calls


def test_hot_swap_calendar_analog_digital(cal_win):
    win = cal_win
    win.onInit()
    calendar_mode = win._calendar
    win.state["cfg"] = analog_config(face="bold")
    win.reload_view()
    assert win.props["mode"] == "analog" and win._analog is not None and win._calendar is None
    win.state["cfg"] = calendar_config(first_day="sun")
    win.reload_view()
    assert win.props["mode"] == "calendar" and win._calendar is not None and win._analog is None
    assert win._calendar is not calendar_mode
    win.state["cfg"] = copy.deepcopy(config.DEFAULT_CONFIG)
    win.reload_view()
    assert win.props["mode"] == "digital" and win._calendar is None and win._analog is None
    assert win._native_close == []                                          # the window stays open


def test_hot_swap_within_calendar_reuses_the_mode_and_reapplies(cal_win):
    win = cal_win
    win.onInit()
    mode = win._calendar
    win.state["cfg"] = calendar_config(first_day="sat")
    win.reload_view()
    assert win._calendar is mode
    assert cal_calls(win, window.ID_CALENDAR_WEEKDAY_FIRST, "setLabel")[-1][1] == modes_calendar.formats.KodiNames().weekday_short(5)


def test_oninit_reentry_reapplies_calendar(cal_win):
    win = cal_win
    win.onInit()
    for cid in (window.ID_CALENDAR_TODAY, window.ID_CALENDAR_WEEKDAY_FIRST):
        win.controls[cid].calls.clear()
    win.onInit()
    assert cal_calls(win, window.ID_CALENDAR_TODAY, "setImage")
    assert cal_calls(win, window.ID_CALENDAR_WEEKDAY_FIRST, "setLabel")
    assert len(FakeThread.started) == 1


def test_a_calendar_failure_in_apply_view_keeps_the_background_applied(cal_win, monkeypatch):
    win = cal_win
    monkeypatch.setattr(window.log, "error", lambda *a: None)

    class Broken(modes_calendar.CalendarMode):
        def apply(self, cfg, alarms):
            raise RuntimeError("calendar broke")

    monkeypatch.setattr(window, "CalendarMode", Broken)
    win.onInit()
    assert any(c[0] == "setColorDiffuse" for c in win.controls[window.ID_BACKGROUND].calls)
    assert FakeThread.started
    assert published_is_open(win)
