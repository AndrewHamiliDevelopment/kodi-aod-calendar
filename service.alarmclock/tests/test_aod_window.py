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
    assert (window.ID_ROOT, window.ID_BACKGROUND, window.ID_RINGING, window.ID_DIM) == (9000, 9001, 9003, 9004)
    assert not hasattr(window, "ID_PLACEHOLDER")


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

import io

import pytest

from resources.lib import config, ipc
from resources.lib.aod import formats, modes_custom
from resources.lib.aod.modes_custom import make_resolver


class FakeControl:
    def __init__(self):
        self.calls = []

    def setImage(self, path):
        self.calls.append(("setImage", path))

    def setColorDiffuse(self, color):
        self.calls.append(("setColorDiffuse", color))

    def setPosition(self, x, y):
        self.calls.append(("setPosition", x, y))

    def setLabel(self, text, font=None, textColor=None, **kw):
        self.calls.append(("setLabel", text))

    def setVisible(self, flag):
        self.calls.append(("setVisible", flag))

    def setWidth(self, width):
        self.calls.append(("setWidth", width))

    def setHeight(self, height):
        self.calls.append(("setHeight", height))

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


class DynamicControl:
    """What the layer renderer's controls look like to the tests (modes_custom.make_control is patched)."""

    def __init__(self, spec, dx, dy):
        self.spec = spec
        self.position = (spec.x + dx, spec.y + dy)
        self.calls = []

    def setImage(self, path):
        self.calls.append(("setImage", path))

    def setLabel(self, label="", font=None, textColor=None, **kw):
        self.calls.append(("setLabel", label, font, textColor))

    def setColorDiffuse(self, color):
        self.calls.append(("setColorDiffuse", color))

    def setPosition(self, x, y):
        self.position = (x, y)
        self.calls.append(("setPosition", x, y))


class FakeMusicReader:
    """What the window reads the music options from; `settings` is the live value the tests edit."""
    settings = None

    def read(self):
        from resources.lib.aod.music_settings import MusicSettings
        return FakeMusicReader.settings if FakeMusicReader.settings is not None else MusicSettings()


@pytest.fixture
def win(monkeypatch, published):
    FakeMusicReader.settings = None
    FakeThread.started = []
    monkeypatch.setattr(window.threading, "Thread", FakeThread)
    w = window.AodWindow("aod.xml", "/addon", "Default", "1080i")
    controls = {cid: FakeControl() for cid in (window.ID_ROOT, window.ID_BACKGROUND, window.ID_DIM,
                                               window.ID_RINGING_PANEL) + ANALOG_IDS}
    w.getControl = controls.__getitem__
    w.controls = controls
    w.props = {}
    w.setProperty = lambda key, value: w.props.__setitem__(key, value)
    w.dynamic = []          # the controls the layer renderer added (and has not removed)
    w.addControl = lambda control: w.dynamic.append(control)
    w.removeControl = lambda control: w.dynamic.remove(control)
    monkeypatch.setattr(modes_custom, "make_control", lambda spec, dx, dy: DynamicControl(spec, dx, dy))
    monkeypatch.setattr(window, "make_resolver",
                        lambda addon_dir, check_exists=False, stored=None: make_resolver(addon_dir, stored=stored))
    w._names = formats.ENGLISH
    monkeypatch.setattr(window, "MusicSettingsReader", lambda: FakeMusicReader())   # the Kodi stub says True to every bool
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
    assert win.props["ringing"] == ""                                       # the base tick still applied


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

from resources.lib.aod import calendar_geometry as geo, modes_calendar  # noqa: E402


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
    assert window.ID_CALENDAR == 9200
    assert (geo.ID_MONTH_GROUP, geo.ID_DAY_GROUP) == (9201, 9202)


def test_calendar_mode_creates_and_applies_calendar(cal_win):
    win = cal_win
    win.onInit()
    assert win.props["mode"] == "calendar"
    assert isinstance(win._calendar, modes_calendar.CalendarMode)
    assert win._analog is None
    assert win.props["calendar_view"] == "day"                              # the default view
    (call,) = cal_calls(win, geo.D_NOW, "setImage")
    assert call[1].endswith(os.path.join("resources", "media", "white.png"))
    pill = cal_calls(win, geo.D_PILL_IMG_FIRST, "setImage")
    assert pill and pill[0][1].endswith(os.path.join("resources", "skins", "Default", "media", "pill.png"))


def test_the_calendar_mode_gets_the_configured_dim_level(cal_win):
    win = cal_win
    win.state["cfg"]["aod"]["common"]["dim_level"] = 0.3
    win.onInit()
    assert win._calendar._dim == 0.3
    assert win._calendar._surface.dim_level == 0.3
    win.state["cfg"]["aod"]["common"]["dim_level"] = 0.6
    win.reload_view()
    assert win._calendar._surface.dim_level == 0.6


def test_calendar_mode_month_view_is_chosen_by_the_config(cal_win):
    win = cal_win
    win.state["cfg"] = calendar_config(view="month")
    win.onInit()
    assert win.props["calendar_view"] == "month"
    assert cal_calls(win, geo.M_WEEKDAY_FIRST, "setLabel")
    (call,) = cal_calls(win, geo.M_TODAY, "setImage")
    assert call[1].endswith(os.path.join("media", "pill.png"))


def test_the_calendar_reads_the_event_cache_in_the_profile_directory(cal_win, monkeypatch, tmp_path):
    import xbmcvfs
    from resources.lib import calendar_cache
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    win = cal_win
    win.onInit()
    reader = win._calendar._reader
    assert isinstance(reader, calendar_cache.CacheReader)
    assert reader._path == os.path.join(str(tmp_path), "calendar_cache.json")


def test_calendar_hot_swap_between_views_keeps_the_mode_and_the_reader(cal_win):
    win = cal_win
    win.onInit()
    mode, reader = win._calendar, win._calendar._reader
    win.state["cfg"] = calendar_config(view="month")
    win.reload_view()
    assert win._calendar is mode and win._calendar._reader is reader
    assert win.props["calendar_view"] == "month"


def test_the_calendar_gets_the_snooze_reader_and_the_alarms(cal_win):
    win = cal_win
    win.state["cfg"]["alarms"] = [{"id": "a1", "enabled": True, "time": "06:30", "days": [1]}]
    win.onInit()
    assert win._calendar._read_snooze is ipc.read_snooze
    assert win._calendar._read_polled is ipc.read_calendar_polled                  # the service's live "Updated" summary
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
    assert cal_calls(win, geo.D_TIME, "setLabel")
    assert cal_calls(win, geo.D_HOUR_FIRST, "setLabel")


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
    assert win.props["ringing"] == ""                                       # the base tick still applied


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
    win.state["cfg"] = calendar_config(view="month")
    win.onInit()
    mode = win._calendar
    win.state["cfg"] = calendar_config(view="month", first_day="sat")
    win.reload_view()
    assert win._calendar is mode
    assert cal_calls(win, geo.M_WEEKDAY_FIRST, "setLabel")[-1][1] == modes_calendar.formats.KodiNames().weekday_short(5)


def test_oninit_reentry_reapplies_calendar(cal_win):
    win = cal_win
    win.onInit()
    win.controls[geo.D_NOW].calls.clear()
    win.props.clear()
    win.onInit()
    assert cal_calls(win, geo.D_NOW, "setImage")
    assert win.props["calendar_view"] == "day"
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


# --- digital and custom modes (LayerRenderer) -------------------------------------------------

from resources.lib.aod import templates  # noqa: E402
from resources.lib.aod.controller import TickResult  # noqa: E402
from resources.lib.aod.modes_custom import LayerRenderer, RenderContext, plan_controls  # noqa: E402
from tests.helpers import T  # noqa: E402

MON_6 = T(2026, 11, 16, 6, 0)


def custom_config(template="clock", params=None, layers=None, **common):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "custom"
    cfg["aod"]["custom"].update(template=template, params=params or {}, layers=layers or [])
    cfg["aod"]["common"].update(common)
    return cfg


@pytest.fixture
def lwin(cal_win):
    """The window with every control pool and a switchable config, starting in digital mode."""
    cal_win.state["cfg"] = copy.deepcopy(config.DEFAULT_CONFIG)
    cal_win.state["cfg"]["alarms"] = [{"id": "a1", "enabled": True, "time": "06:30", "days": [1, 2, 3, 4, 5],
                                       "one_shot_date": None}]
    return cal_win


def texts(win):
    return [s.text for s in win._layers.specs if s.kind == "label"]


def glyphs(win):
    return [s for s in win._layers.specs if s.kind == "image" and "digits" in s.texture]


def test_digital_mode_draws_time_date_and_next_alarm_through_the_renderer(lwin):
    win = lwin
    win.onInit()
    assert isinstance(win._layers, LayerRenderer)
    assert len(glyphs(win)) == 8                                       # "06:30:00"-style row: seconds are on by default
    win._tick_layers(MON_6)
    assert texts(win) == ["Monday, 16 November", "Alarm Mon 06:30"]
    assert all(g.color == "#FFFFFF" for g in glyphs(win))


def test_no_next_alarm_line_when_the_setting_is_off(lwin):
    win = lwin
    win.state["cfg"]["aod"]["common"]["show_next_alarm"] = False
    win.onInit()
    win._tick_layers(MON_6)
    assert texts(win) == ["Monday, 16 November"]


def test_the_next_alarm_line_reads_the_snooze(lwin, monkeypatch):
    win = lwin
    monkeypatch.setattr(window.ipc, "read_snooze", lambda: T(2026, 11, 16, 6, 39))
    win.onInit()
    win._tick_layers(MON_6)
    assert texts(win)[-1] == "Snoozed until 06:39"


def test_the_tick_thread_step_ticks_the_renderer(lwin, monkeypatch):
    win = lwin
    win.onInit()
    idle(win)
    seen = []
    monkeypatch.setattr(win._layers, "tick", lambda now, ctx: seen.append((now, ctx)))
    win._tick_once()
    assert len(seen) == 1 and isinstance(seen[0][0], datetime) and isinstance(seen[0][1], RenderContext)


def test_a_repeated_tick_changes_nothing_when_nothing_changed(lwin):
    win = lwin
    win.onInit()
    win._tick_layers(MON_6)
    before = [list(c.calls) for c in win.dynamic]
    win._tick_layers(MON_6)
    assert [list(c.calls) for c in win.dynamic] == before


def test_custom_template_mode_draws_the_expanded_template(lwin):
    win = lwin
    win.state["cfg"] = custom_config("clock", {"size": "m"}, dim_level=0.0)
    win.onInit()
    assert win.props["mode"] == "custom"
    win._tick_layers(MON_6)
    expected = plan_controls(templates.expand("clock", {"size": "m"}), win._layers._resolve, MON_6,
                             RenderContext(formats.ENGLISH, None, None))
    assert win._layers.specs == expected


def test_custom_freeform_mode_draws_the_stored_layers(lwin):
    win = lwin
    layer = {"id": "t", "type": "text", "x": 10, "y": 20, "w": 500, "h": 60, "opacity": 0.5, "text": "hello",
             "size": 45, "color": "#00FF00", "align": "left"}
    win.state["cfg"] = custom_config("freeform", layers=[layer])
    win.onInit()
    (label,) = [c for c in win.dynamic if c.spec.kind == "label"]
    assert (label.spec.text, label.spec.color, label.spec.opacity, label.position) == ("hello", "#00FF00", 0.5,
                                                                                         (10, 20))


def test_a_stale_template_param_falls_back_to_digital_and_logs_once(lwin, monkeypatch):
    win = lwin
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    win.state["cfg"] = custom_config("clock", {"overlay": 0.5})               # a key of another template
    win.onInit()
    assert len(glyphs(win)) == 8                                              # never a blank screen
    assert len(errors) == 1 and "overlay" in str(errors[0])
    win.reload_view()
    win.reload_view()
    assert len(errors) == 1                                                   # rate limited
    win.state["cfg"] = custom_config("clock", {"size": "s"})                  # fixed: the line is armed again
    win.reload_view()
    win.state["cfg"] = custom_config("clock", {"overlay": 0.5})
    win.reload_view()
    assert len(errors) == 2


def test_the_valueerror_fallback_survives_a_tick(lwin, monkeypatch):
    win = lwin
    win.state["cfg"] = custom_config("clock", {"nope": 1})
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    win.onInit()
    del errors[:]
    idle(win)
    win._tick_once()
    assert not errors and glyphs(win)


def test_hot_swap_between_every_pair_of_modes(lwin):
    win = lwin
    cfgs = {"digital": copy.deepcopy(config.DEFAULT_CONFIG), "custom": custom_config("clock"),
            "analog": analog_config(), "calendar": calendar_config()}
    win.state["cfg"] = cfgs["digital"]
    win.onInit()
    for a in cfgs:
        for b in cfgs:
            win.state["cfg"] = copy.deepcopy(cfgs[a])
            win.reload_view()
            win.state["cfg"] = copy.deepcopy(cfgs[b])
            win.reload_view()
            assert win.props["mode"] == b
            assert bool(win.dynamic) == (b in ("digital", "custom")), (a, b)
            assert (win._layers is not None) == (b in ("digital", "custom"))
            assert (win._analog is not None) == (b == "analog") and (win._calendar is not None) == (b == "calendar")
            assert win._native_close == []
    assert len(FakeThread.started) == 1


def test_leaving_a_layer_mode_removes_every_dynamic_control(lwin):
    win = lwin
    win.onInit()
    assert win.dynamic
    win.state["cfg"] = analog_config()
    win.reload_view()
    assert win.dynamic == [] and win._layers is None


def test_digital_to_custom_reuses_the_renderer_and_rebuilds_the_controls(lwin):
    win = lwin
    win.onInit()
    renderer, first = win._layers, list(win.dynamic)
    win.state["cfg"] = custom_config("clock")
    win.reload_view()
    assert win._layers is renderer
    assert win.dynamic and all(c not in win.dynamic for c in first)


def test_a_config_change_within_digital_redraws_immediately(lwin):
    win = lwin
    win.onInit()
    assert len(glyphs(win)) == 8                                       # seconds on by default
    win.state["cfg"]["aod"]["digital"]["show_seconds"] = False
    win.reload_view()
    assert len(glyphs(win)) == 5


def test_oninit_reentry_redraws_the_layers_without_a_new_thread(lwin):
    win = lwin
    win.onInit()
    old = list(win.dynamic)
    assert old
    win.onInit()
    assert win.dynamic and all(c not in win.dynamic for c in old) and len(win.dynamic) == len(old)
    assert len(FakeThread.started) == 1


def test_oninit_reentry_uses_the_current_burn_in_offset(lwin):
    win = lwin
    win.onInit()
    idle(win)
    win._tick_once()
    offset = win._controller.current_offset()
    assert offset != (0, 0)
    win.onInit()
    assert all(c.position == (c.spec.x + offset[0], c.spec.y + offset[1]) for c in win.dynamic)


def test_the_burn_in_shift_moves_the_root_and_every_dynamic_control_together(lwin):
    win = lwin
    win.onInit()
    win._apply(TickResult(close=False, offset=(5, -3), reset_screensaver=False, ringing=False))
    assert ("setPosition", 5, -3) in win.controls[window.ID_ROOT].calls
    assert win.dynamic and all(c.position == (c.spec.x + 5, c.spec.y - 3) for c in win.dynamic)
    win._apply(TickResult(close=False, offset=(0, 0), reset_screensaver=False, ringing=False))
    assert all(c.position == (c.spec.x, c.spec.y) for c in win.dynamic)


def test_a_rebuild_after_a_shift_uses_the_shift(lwin):
    win = lwin
    win.onInit()
    win._apply(TickResult(False, (5, -3), False, False))
    assert len(glyphs(win)) == 8                                       # seconds on by default
    win.state["cfg"]["aod"]["digital"]["show_seconds"] = False
    win.reload_view()
    assert len(glyphs(win)) == 5
    assert all(c.position == (c.spec.x + 5, c.spec.y - 3) for c in win.dynamic)


def test_no_offset_in_the_result_leaves_the_controls_alone(lwin):
    win = lwin
    win.onInit()
    win._apply(TickResult(False, (5, -3), False, False))
    calls = [len(c.calls) for c in win.dynamic]
    win._apply(TickResult(False, None, False, False))
    assert [len(c.calls) for c in win.dynamic] == calls


def test_the_dim_overlay_is_drawn_last_with_the_configured_level(lwin):
    win = lwin
    win.state["cfg"]["aod"]["common"]["dim_level"] = 0.5
    win.onInit()
    top = win.dynamic[-1]
    assert (top.spec.texture.endswith("black.png"), top.spec.opacity) == (True, 0.5)
    win.state["cfg"]["aod"]["common"]["dim_level"] = 0.0
    win.reload_view()
    assert not any(c.spec.texture and c.spec.texture.endswith("black.png") for c in win.dynamic)


def test_a_failing_control_does_not_stop_the_others_or_the_tick(lwin, monkeypatch):
    win = lwin
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    real = modes_custom.make_control

    def flaky(spec, dx, dy):
        if spec.kind == "label" and spec.text.startswith("Alarm"):
            raise RuntimeError("no such font")
        return real(spec, dx, dy)

    monkeypatch.setattr(modes_custom, "make_control", flaky)
    win.onInit()
    idle(win)
    win._tick_once()
    win._tick_once()
    assert len([c for c in win.dynamic if c.spec.kind == "image"]) == 9      # eight glyphs and the dim overlay drew
    assert len([c for c in win.dynamic if c.spec.kind == "label"]) == 1      # the date; the alarm line failed
    assert len(errors) == 1
    assert win.props["ringing"] == ""


def test_a_failing_layer_tick_does_not_stop_the_window_tick(lwin, monkeypatch):
    win = lwin
    win.onInit()
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))

    def boom(now, ctx):
        raise RuntimeError("renderer broke")

    monkeypatch.setattr(win._layers, "tick", boom)
    idle(win)
    win._tick_once()
    assert errors and win.props["ringing"] == ""


def test_a_renderer_failure_in_apply_view_keeps_the_background_applied(lwin, monkeypatch):
    win = lwin
    monkeypatch.setattr(window.log, "error", lambda *a: None)

    class Broken(LayerRenderer):
        def apply(self, layers):
            raise RuntimeError("renderer broke")

    monkeypatch.setattr(window, "LayerRenderer", Broken)
    win.onInit()
    assert any(c[0] == "setColorDiffuse" for c in win.controls[window.ID_BACKGROUND].calls)
    assert FakeThread.started and published_is_open(win)


def test_a_failing_next_alarm_lookup_still_draws_the_clock(lwin, monkeypatch):
    win = lwin
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    monkeypatch.setattr(window.scheduler, "next_alarm", lambda alarms, now: 1 / 0)
    win.onInit()
    win._tick_layers(MON_6)
    win._tick_layers(MON_6)
    assert len(glyphs(win)) == 8 and len(errors) == 1


def test_digital_and_custom_are_dimmed_once_by_the_renderer_overlay(lwin):
    win = lwin
    for cfg in (copy.deepcopy(config.DEFAULT_CONFIG), custom_config("clock")):
        cfg["aod"]["common"]["dim_level"] = 0.4
        win.state["cfg"] = cfg
        win.reload_view() if win._controller else win.onInit()
        overlays = [c for c in win.dynamic if c.spec.texture and c.spec.texture.endswith("black.png")]
        assert [o.spec.opacity for o in overlays] == [0.4]
        assert win.dynamic[-1] is overlays[0]
        assert win.props["mode"] in ("digital", "custom")        # the XML hides 9004 for these modes


def test_a_dim_level_change_reaches_the_renderer_overlay_in_layer_modes(lwin):
    win = lwin
    win.onInit()
    win.state["cfg"]["aod"]["common"]["dim_level"] = 0.2
    win.reload_view()
    assert win._layers.specs[-1].opacity == 0.2
    assert win.dynamic[-1].calls[-1] == ("setColorDiffuse", "33000000")


def test_analog_and_calendar_are_dimmed_by_the_skin_overlay_and_have_no_renderer_overlay(lwin):
    win = lwin
    for cfg in (analog_config(), calendar_config()):
        cfg["aod"]["common"]["dim_level"] = 0.4
        win.state["cfg"] = cfg
        win.reload_view() if win._controller else win.onInit()
        assert win._layers is None and win.dynamic == []
        assert win.controls[window.ID_DIM].calls[-1] == ("setColorDiffuse", "66000000")


def test_a_tick_on_a_renderer_dropped_by_a_mode_change_draws_nothing(lwin):
    win = lwin
    win.onInit()
    captured = win._layers
    win.state["cfg"] = analog_config()
    win.reload_view()                                               # drops and clears the renderer
    captured.tick(MON_6, RenderContext(formats.ENGLISH, None, None))
    assert win.dynamic == []


# --- ringing UI, key actions, hot-swap and preview (Task 17) ---------------------------------------------

import xbmcaddon  # noqa: E402

BLACK_PANEL = "E0000000"


class Act:
    def __init__(self, action_id):
        self.id = action_id

    def getId(self):
        return self.id


class Ringer:
    """Drives the ringing state the way the tick thread would: property first, then the window tick result."""

    def __init__(self, win, monkeypatch):
        self.win = win
        self.info = None
        self.sent = []
        self.settings = {}
        self.addons_built = 0
        self.focus = 0
        monkeypatch.setattr(window.ipc, "read_ringing", lambda: self.info)
        monkeypatch.setattr(window.ipc, "send_command", lambda cmd: self.sent.append(cmd))
        ringer = self

        class FakeAddon:
            def __init__(self, *a):
                ringer.addons_built += 1

            def getSetting(self, key):
                return ringer.settings.get(key, "")

            def getAddonInfo(self, key):
                return "/addon" if key == "path" else "/profile"

        monkeypatch.setattr(window.xbmcaddon, "Addon", FakeAddon)
        win.getFocusId = lambda: self.focus

    def tick(self, ringing, close=False):
        self.info = {"label": "Wake up", "alarm_id": "a1"} if ringing else None
        self.win._apply(TickResult(close=close, offset=None, reset_screensaver=False, ringing=ringing))

    def start(self):
        self.tick(True)

    def stop(self):
        self.tick(False)


@pytest.fixture
def ringer(lwin, monkeypatch):
    return Ringer(lwin, monkeypatch)


def dim_overlays(win):
    return [c for c in win.dynamic if c.spec.texture and c.spec.texture.endswith("black.png")]


def test_control_ids_of_the_ringing_ui():
    assert (window.ID_RINGING_PANEL, window.ID_RINGING_BANNER, window.ID_RINGING_LABEL, window.ID_SNOOZE,
            window.ID_DISMISS) == (9010, 9011, 9012, 9013, 9014)


def test_ringing_toggles_the_property_and_the_label(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    assert win.props["ringing"] == "true" and win.props["ringing_label"] == "Wake up"
    ringer.stop()
    assert win.props["ringing"] == "" and win.props["ringing_label"] == ""


def test_the_ringing_panel_gets_its_texture_with_the_view(ringer):
    win = ringer.win
    win.onInit()
    calls = win.controls[window.ID_RINGING_PANEL].calls
    assert ("setImage", os.path.join("/addon", "resources", "media", "black.png")) in calls
    assert ("setColorDiffuse", BLACK_PANEL) in calls


@pytest.mark.parametrize("mode_cfg", ["digital", "custom"])
def test_ringing_in_a_layer_mode_hides_the_clock_and_the_dim_overlay(ringer, mode_cfg):
    win = ringer.win
    win.state["cfg"] = custom_config("clock") if mode_cfg == "custom" else copy.deepcopy(config.DEFAULT_CONFIG)
    win.onInit()
    assert win.dynamic and dim_overlays(win)                       # drawn and dimmed before the alarm
    ringer.start()
    assert win.dynamic == []                                       # nothing above the XML ringing group
    assert win.props["ringing"] == "true"
    win._tick_layers(MON_6)                                        # the tick thread keeps ticking: still nothing
    win._tick_once()
    assert win.dynamic == []


@pytest.mark.parametrize("mode_cfg", ["digital", "custom"])
@pytest.mark.parametrize("how", ["dismiss", "snooze"])
def test_the_clock_and_dim_overlay_come_back_after_snooze_or_dismiss(ringer, mode_cfg, how):
    win = ringer.win
    cfg = custom_config("clock") if mode_cfg == "custom" else copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["common"]["dim_level"] = 0.4
    win.state["cfg"] = cfg
    win.onInit()
    before = [c.spec for c in win.dynamic]
    ringer.start()
    ringer.stop()                                                  # snooze and dismiss both clear the property
    win._tick_layers(MON_6)
    assert [c.spec for c in win.dynamic] == before
    assert [o.spec.opacity for o in dim_overlays(win)] == [0.4]
    assert win.dynamic[-1] is dim_overlays(win)[0]


@pytest.mark.parametrize("cfg_factory", [analog_config, calendar_config])
def test_ringing_in_analog_and_calendar_modes_uses_the_xml_group_above_the_dim(ringer, cfg_factory):
    win = ringer.win
    win.state["cfg"] = cfg_factory()
    win.onInit()
    ringer.start()
    assert win.props["ringing"] == "true" and win.dynamic == [] and win._layers is None
    assert win.props["mode"] in ("analog", "calendar")             # the XML dim 9004 is below group 9003
    ringer.stop()
    assert win.props["ringing"] == ""


def test_a_hot_swap_while_ringing_keeps_the_layer_modes_hidden_and_restores_after(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    for cfg in (custom_config("clock"), copy.deepcopy(config.DEFAULT_CONFIG), analog_config(),
                copy.deepcopy(config.DEFAULT_CONFIG)):
        win.state["cfg"] = cfg
        win.reload_view()
        assert win.dynamic == []
    ringer.stop()
    win._tick_layers(MON_6)
    assert win.dynamic and dim_overlays(win)


def test_a_renderer_made_while_ringing_is_born_suspended(ringer):
    win = ringer.win
    win.state["cfg"] = analog_config()
    win.onInit()
    ringer.start()
    win.state["cfg"] = copy.deepcopy(config.DEFAULT_CONFIG)
    win.reload_view()
    assert win._layers is not None and win.dynamic == []


def test_oninit_reentry_while_ringing_keeps_the_ringing_ui(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    win.props.clear()
    win.onInit()
    assert win.props["ringing"] == "true" and win.dynamic == []


def test_a_failing_renderer_suspend_does_not_stop_the_ringing_ui(ringer, monkeypatch):
    win = ringer.win
    win.onInit()
    monkeypatch.setattr(window.log, "error", lambda *a: None)

    def boom(flag):
        raise RuntimeError("renderer broke")

    monkeypatch.setattr(win._layers, "set_suspended", boom)
    ringer.start()
    assert win.props["ringing"] == "true"


def test_a_failing_label_read_still_shows_the_banner(ringer, monkeypatch):
    win = ringer.win
    win.onInit()
    monkeypatch.setattr(window.log, "error", lambda *a: None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("no window")
        return {"label": "x"}

    ringer.tick(True)
    monkeypatch.setattr(window.ipc, "read_ringing", flaky)
    ringer.stop()
    ringer.tick(True)
    assert win.props["ringing"] == "true"


# --- key and button actions

def test_ok_snoozes_and_back_and_stop_dismiss_by_default(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    for action_id in (7, 10, 92, 13):
        win.onAction(Act(action_id))
    assert ringer.sent == ["snooze", "dismiss", "dismiss", "dismiss"]
    assert win._native_close == []                                  # ringing keys never close the window


def test_the_settings_choose_the_ok_and_back_actions(ringer):
    win = ringer.win
    ringer.settings = {"ringing_ok_action": "dismiss", "ringing_back_action": "snooze"}
    win.onInit()
    ringer.start()
    for action_id in (7, 10, 92, 13):
        win.onAction(Act(action_id))
    assert ringer.sent == ["dismiss", "snooze", "snooze", "snooze"]


@pytest.mark.parametrize("bad", ["", "nap", "SNOOZE!"])
def test_invalid_setting_values_fall_back_to_the_defaults(ringer, bad):
    win = ringer.win
    ringer.settings = {"ringing_ok_action": bad, "ringing_back_action": bad}
    win.onInit()
    ringer.start()
    win.onAction(Act(7))
    win.onAction(Act(10))
    assert ringer.sent == ["snooze", "dismiss"]


def test_settings_are_read_through_a_fresh_addon_each_time_ringing_starts(ringer):
    win = ringer.win
    win.onInit()
    ringer.settings = {"ringing_ok_action": "dismiss"}
    built = ringer.addons_built
    ringer.start()
    assert ringer.addons_built == built + 1
    win.onAction(Act(7))
    ringer.stop()
    ringer.settings = {"ringing_ok_action": "snooze"}               # edited between two alarms
    ringer.start()
    assert ringer.addons_built == built + 2
    win.onAction(Act(7))
    assert ringer.sent == ["dismiss", "snooze"]
    ringer.tick(True)                                               # still ringing: no re-read
    assert ringer.addons_built == built + 2


def test_a_failing_settings_read_uses_the_defaults(ringer, monkeypatch):
    win = ringer.win
    win.onInit()
    monkeypatch.setattr(window.log, "error", lambda *a: None)

    def boom(*a):
        raise RuntimeError("no addon")

    monkeypatch.setattr(window.xbmcaddon, "Addon", boom)
    ringer.start()
    win.onAction(Act(7))
    win.onAction(Act(10))
    assert ringer.sent == ["snooze", "dismiss"]


def test_unknown_keys_do_nothing_while_ringing(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    for action_id in (1, 2, 3, 4, 100, 999, -1):
        win.onAction(Act(action_id))
    assert ringer.sent == [] and win._native_close == []


def test_odd_actions_never_raise(ringer, monkeypatch):
    win = ringer.win
    win.onInit()
    monkeypatch.setattr(window.log, "error", lambda *a: None)
    ringer.start()

    class Broken:
        def getId(self):
            raise RuntimeError("bad action")

    win.onAction(Broken())
    win.onAction(object())
    win.onAction(Act(None))
    win.onAction(Act("7"))
    assert ringer.sent == []


def test_keys_before_the_first_tick_still_use_the_published_ringing_state(ringer):
    win = ringer.win
    win.onInit()
    ringer.info = {"label": "Wake up", "alarm_id": "a1"}            # published, the tick has not seen it yet
    win.onAction(Act(7))
    win.onAction(Act(13))
    assert ringer.sent == ["snooze", "dismiss"] and win._native_close == []


@pytest.mark.parametrize("action_id", [10, 13, 92])
def test_back_stop_close_the_window_when_not_ringing(ringer, action_id):
    win = ringer.win
    win.onInit()
    win.onAction(Act(action_id))
    assert win._native_close == ["close"] and ringer.sent == []


def test_ok_and_other_keys_do_nothing_when_not_ringing(ringer):
    win = ringer.win
    win.onInit()
    for action_id in (7, 1, 999):
        win.onAction(Act(action_id))
    assert ringer.sent == [] and win._native_close == []


def test_keys_do_not_snooze_or_dismiss_after_the_alarm_ended(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    ringer.stop()
    win.onAction(Act(7))
    win.onAction(Act(10))
    assert ringer.sent == [] and win._native_close == ["close"]


def test_a_failing_send_is_logged_and_never_raised(ringer, monkeypatch):
    win = ringer.win
    win.onInit()
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))

    def boom(cmd):
        raise RuntimeError("no notify")

    monkeypatch.setattr(window.ipc, "send_command", boom)
    ringer.start()
    win.onAction(Act(7))
    win.onAction(Act(7))
    assert len(errors) == 1                                         # rate limited


def test_the_buttons_send_snooze_and_dismiss(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    win.onClick(window.ID_SNOOZE)
    win.onClick(window.ID_DISMISS)
    assert ringer.sent == ["snooze", "dismiss"]


def test_other_controls_and_idle_clicks_send_nothing(ringer):
    win = ringer.win
    win.onInit()
    win.onClick(window.ID_SNOOZE)                                   # not ringing
    win.onClick(window.ID_DISMISS)
    ringer.start()
    win.onClick(window.ID_ROOT)
    win.onClick(window.ID_RINGING_PANEL)
    win.onClick(0)
    assert ringer.sent == []


def test_ok_on_a_focused_ringing_button_is_left_to_the_button(ringer):
    win = ringer.win
    ringer.settings = {"ringing_ok_action": "dismiss"}
    win.onInit()
    ringer.start()
    ringer.focus = window.ID_SNOOZE
    win.onAction(Act(7))                                            # Kodi turns this into onClick(9013)
    win.onClick(window.ID_SNOOZE)
    assert ringer.sent == ["snooze"]                                # once, by the button, not twice
    ringer.focus = window.ID_ROOT
    win.onAction(Act(7))
    assert ringer.sent == ["snooze", "dismiss"]


def test_a_failing_focus_query_falls_back_to_the_ok_setting(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()

    def boom():
        raise RuntimeError("no focus")

    win.getFocusId = boom
    win.onAction(Act(7))
    assert ringer.sent == ["snooze"]


def test_back_on_a_focused_button_still_uses_the_back_setting(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    ringer.focus = window.ID_SNOOZE
    win.onAction(Act(10))
    assert ringer.sent == ["dismiss"]


def test_the_window_never_sends_anything_but_the_two_ringing_commands(ringer):
    win = ringer.win
    win.onInit()
    ringer.start()
    for action_id in range(0, 120):
        win.onAction(Act(action_id))
    win.onClick(window.ID_SNOOZE)
    assert set(ringer.sent) <= {"snooze", "dismiss"}


# --- auto-opened windows close through the controller, manual windows stay

def test_an_alarm_opened_window_closes_after_the_resumed_media_plays(ringer):
    win = ringer.win
    win._auto_opened = True
    win.onInit()
    win._controller._is_playing = lambda: True
    ringer.info = {"label": "x", "alarm_id": "a1"}
    win._tick_once()
    assert win._native_close == []                                  # ringing: stays
    ringer.info = None
    win._tick_once()
    assert win._native_close == ["close"]                           # dismissed and media playing again
    assert win._stop.is_set()


def test_a_manually_opened_window_stays_after_dismiss(ringer):
    win = ringer.win
    win.onInit()
    win._controller._is_playing = lambda: True
    for info in ({"label": "x", "alarm_id": "a1"}, None, None):
        ringer.info = info
        win._tick_once()
    assert win._native_close == [] and not win._stop.is_set()


def test_the_tick_thread_step_drives_the_ringing_ui(ringer):
    win = ringer.win
    win.onInit()
    win._controller._is_playing = lambda: False
    ringer.info = {"label": "Wake up", "alarm_id": "a1"}
    win._tick_once()
    assert win.props["ringing"] == "true" and win.props["ringing_label"] == "Wake up" and win.dynamic == []
    ringer.info = None
    win._tick_once()
    assert win.props["ringing"] == "" and win.dynamic


# --- preview and notifications

class Preview:
    def __init__(self, win, monkeypatch):
        self.value = None
        self.reads = 0
        monkeypatch.setattr(window.ipc, "read_preview", self._read)

    def _read(self):
        self.reads += 1
        return self.value


@pytest.fixture
def preview(lwin, monkeypatch):
    return Preview(lwin, monkeypatch)


def test_a_preview_overrides_the_config_until_cleared_without_closing(lwin, preview):
    win = lwin
    win.onInit()
    assert win.props["mode"] == "digital"
    preview.value = {"mode": "analog"}
    win.reload_view()
    assert win.props["mode"] == "analog" and win._analog is not None and win.dynamic == []
    preview.value = {"mode": "calendar"}
    win.reload_view()
    assert win.props["mode"] == "calendar"
    preview.value = None
    win.reload_view()
    assert win.props["mode"] == "digital" and win.dynamic
    assert win._native_close == [] and len(FakeThread.started) == 1


def test_a_preview_present_when_the_window_opens_is_used(lwin, preview):
    preview.value = {"mode": "calendar"}
    lwin.onInit()
    assert lwin.props["mode"] == "calendar"


def test_a_preview_dim_level_reaches_the_renderer_and_a_junk_preview_is_harmless(lwin, preview):
    win = lwin
    win.onInit()
    preview.value = {"common": {"dim_level": 0.2}}
    win.reload_view()
    assert win._layers.specs[-1].opacity == 0.2
    preview.value = {"mode": 5, "common": "junk"}
    win.reload_view()
    assert win.props["mode"] in ("digital", "analog", "calendar", "custom")


def test_an_expired_preview_reverts_to_the_saved_config_on_the_tick_without_closing(lwin, preview):
    win = lwin
    win.onInit()
    idle(win)
    preview.value = {"mode": "analog"}
    run_notification(win, "Other.config_changed")
    assert win.props["mode"] == "analog"
    win._tick_once()
    assert win.props["mode"] == "analog"                 # still published: stays
    preview.value = None                                 # lapsed; no notification arrives
    win._tick_once()
    assert win.props["mode"] == "digital" and win._analog is None and win.dynamic
    assert win._native_close == [] and len(FakeThread.started) == 1


def test_a_refreshed_preview_keeps_showing_across_ticks(lwin, preview):
    win = lwin
    win.onInit()
    idle(win)
    preview.value = {"mode": "calendar"}
    run_notification(win, "Other.config_changed")
    for _ in range(3):
        preview.value = {"mode": "calendar"}             # each refresh re-publishes with a later expiry
        win._tick_once()
        assert win.props["mode"] == "calendar"


def test_the_tick_reads_the_preview_only_while_one_is_active(lwin, preview):
    win = lwin
    win.onInit()
    idle(win)
    preview.reads = 0
    win._tick_once()
    win._tick_once()
    assert preview.reads == 0                            # no preview applied: no extra property read
    preview.value = {"mode": "analog"}
    run_notification(win, "Other.config_changed")
    preview.reads = 0
    win._tick_once()
    win._tick_once()
    assert preview.reads == 2                            # exactly one read per tick while previewing
    preview.value = None
    win._tick_once()
    preview.reads = 0
    win._tick_once()
    assert preview.reads == 0                            # back to saved: idle again


def test_a_failing_expiry_check_does_not_stop_the_tick(lwin, preview):
    win = lwin
    win.onInit()
    idle(win)
    preview.value = {"mode": "analog"}
    run_notification(win, "Other.config_changed")

    def boom():
        raise RuntimeError("property gone")

    win._controller.preview_expired = boom
    win._tick_once()
    win._tick_once()
    assert win.props["mode"] == "analog" and win._native_close == []


def run_notification(win, method, data=""):
    monitor = window._AodMonitor(win)
    monitor.onNotification("service.alarmclock", method, data)


def test_a_config_changed_notification_reloads_in_place(lwin):
    win = lwin
    win.onInit()
    win.state["cfg"] = analog_config()
    run_notification(win, "Other.config_changed")
    assert win.props["mode"] == "analog" and win._native_close == []
    win.state["cfg"] = copy.deepcopy(config.DEFAULT_CONFIG)
    run_notification(win, "Other.config_changed")
    assert win.props["mode"] == "digital" and win.dynamic and win._native_close == []


def test_a_close_aod_command_closes_the_window(lwin):
    win = lwin
    win.onInit()
    run_notification(win, "Other.command", '{"cmd": "close_aod"}')
    assert win._native_close == ["close"]


@pytest.mark.parametrize("cmd", ["snooze", "dismiss"])
def test_the_window_ignores_the_alarm_commands_it_sends_itself(lwin, cmd):
    win = lwin
    win.onInit()
    run_notification(win, "Other.command", '{"cmd": "%s"}' % cmd)
    assert win._native_close == []


def test_notifications_from_other_senders_and_garbage_are_ignored(lwin):
    win = lwin
    win.onInit()
    window._AodMonitor(win).onNotification("other.addon", "Other.command", '{"cmd": "close_aod"}')
    run_notification(win, "Other.command", "garbage")
    run_notification(win, "Other.command", None)
    assert win._native_close == []


def test_a_notification_handler_failure_is_contained(lwin, monkeypatch):
    win = lwin
    win.onInit()
    monkeypatch.setattr(window.log, "error", lambda *a: None)
    monkeypatch.setattr(win, "reload_view", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    run_notification(win, "Other.config_changed")


def test_the_window_reads_the_preview_property_through_ipc():
    assert "read_preview=ipc.read_preview" in SOURCE


def test_the_layer_renderer_resolves_stored_media_from_the_profile_directory(lwin, monkeypatch, tmp_path):
    """The AOD runs in its own process: it builds `Media` over the add-on profile, like the service does."""
    import xbmcvfs
    from resources.lib.media import Media
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    from tests import blobs
    png = blobs.png()
    blob = Media(str(tmp_path)).save("pic.png", io.BytesIO(png), len(png))
    win = lwin
    layers = [{"id": "i", "type": "image", "x": 0, "y": 0, "w": 100, "h": 100, "opacity": 1.0, "src": blob.id,
               "fit": "fit"},
              {"id": "j", "type": "image", "x": 0, "y": 0, "w": 100, "h": 100, "opacity": 1.0, "src": "f" * 32,
               "fit": "fit"}]
    win.state["cfg"] = custom_config("freeform", layers=layers, dim_level=0.0)
    win.onInit()
    assert [c.spec.texture for c in win.dynamic] == [str(tmp_path / "media" / (blob.id + ".png"))]


def test_a_media_failure_drops_only_the_images_never_the_clock(lwin, monkeypatch, tmp_path):
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))

    class BrokenMedia:
        def __init__(self, directory):
            raise OSError("profile unreadable")

    monkeypatch.setattr(window, "Media", BrokenMedia)
    win = lwin
    text = {"id": "t", "type": "text", "x": 10, "y": 20, "w": 500, "h": 60, "opacity": 1.0, "text": "hello",
            "size": 45, "color": "#00FF00", "align": "left"}
    image = {"id": "i", "type": "image", "x": 0, "y": 0, "w": 100, "h": 100, "opacity": 1.0, "src": "a" * 32,
             "fit": "fit"}
    builtin = dict(image, id="b", src="builtin:black")
    win.state["cfg"] = custom_config("freeform", layers=[text, image, builtin], dim_level=0.0)
    win.onInit()
    assert win._layers is not None
    kinds = sorted(c.spec.kind + ":" + (c.spec.text or c.spec.texture) for c in win.dynamic)
    assert kinds == ["image:" + modes_custom.resolve_builtin(win._addon_path, "builtin:black"), "label:hello"]


# --- music band (Task 24b) -----------------------------------------------------------------------------------

from resources.lib.aod import music_band  # noqa: E402
from resources.lib.aod.music_settings import MusicSettings  # noqa: E402
from resources.lib.playback import NowPlaying  # noqa: E402

BAND_IDS = (music_band.ID_COVER, music_band.ID_TITLE, music_band.ID_LINE)
TRACK = NowPlaying("Song", "Band", "Record", "image://cover/")


class MusicRig:
    """The window with music playing: the player, ringing and now-playing reads are scripted."""

    def __init__(self, win, kind="audio", settings=MusicSettings(True, True, True)):
        for cid in BAND_IDS:
            win.controls[cid] = FakeControl()
        self.win, self.kind, self.np, self.reads, self.ringing = win, kind, TRACK, 0, None
        FakeMusicReader.settings = settings
        win.onInit()
        c = win._controller
        c._playing_kind = lambda: self.kind
        c._is_playing = lambda: self.kind is not None
        c._read_ringing = lambda: self.ringing
        win._band._read_now_playing = self.read_np
        win._is_ringing = lambda: self.ringing is not None

    def read_np(self):
        self.reads += 1
        return self.np

    def tick(self):
        self.win._tick_once()

    def band_calls(self):
        return [(cid, c) for cid in BAND_IDS for c in self.win.controls[cid].calls]


def test_the_band_shows_while_audio_plays_and_is_driven_by_the_tick(win):
    r = MusicRig(win)
    assert "music_band" not in win.props
    r.tick()
    assert win.props["music_band"] == "true" and win.props["music_cover"] == "true"
    assert ("setImage", "image://cover/") in win.controls[music_band.ID_COVER].calls
    assert ("setLabel", "[B]Song[/B]") in win.controls[music_band.ID_TITLE].calls


def test_a_steady_window_tick_makes_no_band_calls(win):
    r = MusicRig(win)
    r.tick()
    before = len(r.band_calls())
    for _ in range(4):
        r.tick()
    assert len(r.band_calls()) == before and r.reads == 1


def test_flag_off_shows_no_band_and_reads_no_track(win):
    r = MusicRig(win, settings=MusicSettings(False, True, True))
    r.tick()
    assert win.props.get("music_band", "") == "" and r.reads == 0 and r.band_calls() == []


def test_video_closes_an_auto_opened_window_and_never_shows_the_band(win):
    r = MusicRig(win, kind="video")
    win._controller._auto_opened = True
    r.tick()
    assert win._native_close == ["close"] and r.reads == 0 and r.band_calls() == []


def test_audio_keeps_an_auto_opened_window_open(win):
    r = MusicRig(win)
    win._controller._auto_opened = True
    r.tick()
    assert win._native_close == [] and win.props["music_band"] == "true"


def test_ringing_hides_the_band_without_reading_the_track_and_it_returns(win):
    r = MusicRig(win)
    r.tick()
    reads = r.reads
    r.ringing = {"alarm_id": "a1", "label": "x"}
    r.tick()
    assert win.props["ringing"] == "true" and win.props["music_band"] == "" and r.reads == reads
    r.ringing = None
    r.tick()
    assert win.props["ringing"] == "" and win.props["music_band"] == "true"


def mode_config(mode):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = mode
    return cfg


def test_the_band_survives_a_hot_swap_through_every_mode(win, monkeypatch):
    from collections import defaultdict
    state = {"cfg": mode_config("digital")}
    monkeypatch.setattr(window.config, "read_config", lambda path: copy.deepcopy(state["cfg"]))
    pool = defaultdict(FakeControl, win.controls)          # the analog and calendar controls exist in the skin
    win.getControl = pool.__getitem__
    win.controls = pool
    r = MusicRig(win)
    r.tick()
    n = len(r.band_calls())
    assert n and win.props["music_band"] == "true"
    for mode in ("analog", "calendar", "custom", "digital", "calendar", "analog", "digital"):
        state["cfg"] = mode_config(mode)
        win.reload_view()
        assert win.props["mode"] == mode
        assert win.props["music_band"] == "true" and win.props["music_cover"] == "true", mode
        r.tick()
        assert len(r.band_calls()) == n, mode                # no band control was touched by the swap or a tick
    assert win._native_close == []


def test_oninit_reentry_redraws_the_band_and_starts_no_new_thread(win):
    r = MusicRig(win)
    r.tick()
    win.props.clear()                                   # Kodi rebuilt the window: the properties are gone
    for cid in BAND_IDS:
        win.controls[cid].calls.clear()
    win.onInit()
    assert win.props["music_band"] == "true" and win.props["music_cover"] == "true"
    assert ("setImage", "image://cover/") in win.controls[music_band.ID_COVER].calls
    assert len(FakeThread.started) == 1


def test_a_failing_band_never_stops_the_window_tick(win, monkeypatch):
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    r = MusicRig(win)

    def boom(*a):
        raise RuntimeError("band broke")

    win._band.tick = boom
    r.tick()
    assert errors and win.props["ringing"] == ""


def test_band_controls_missing_from_the_skin_do_not_break_the_tick(win):
    r = MusicRig(win)
    for cid in BAND_IDS:
        del win.controls[cid]
    r.tick()
    assert win.props["ringing"] == ""


def test_the_band_moves_with_the_burn_in_offset_because_it_lives_in_the_root_group():
    from resources.lib.aod import window as w
    tree = ET.parse(w.__file__.replace("resources/lib/aod/window.py", "resources/skins/Default/1080i/aod.xml")).getroot()
    root = [c for c in tree.iter("control") if c.get("id") == "9000"][0]
    assert "9400" in [c.get("id") for c in root.findall("control")]


import xml.etree.ElementTree as ET  # noqa: E402


# --- Claude status strip (group 9410, spec 16.9) --------------------------------------------------------------

from resources.lib.aod import status_strip  # noqa: E402
from resources.lib.claude_summary import COUNT_ORDER, Summary  # noqa: E402

STRIP_CONTROLS = (status_strip.ID_MAIN, status_strip.ID_DETAIL)
BUSY = Summary("ok", tuple({"needs_you": 1, "working": 2}.get(n, 0) for n in COUNT_ORDER), (("Docs", "needs_you"),))


class StripRig:
    """The window with a scripted Claude status: `summary` is what ipc.read_claude_status would return."""

    def __init__(self, win, summary=BUSY):
        for cid in STRIP_CONTROLS:
            win.controls[cid] = FakeControl()
        self.win, self.summary, self.reads, self.ringing = win, summary, 0, None
        win.onInit()
        win._controller._read_ringing = lambda: self.ringing
        win._strip._read_status = self.read
        win._is_ringing = lambda: self.ringing is not None
        # no Kodi JSON-RPC in tests: stub both player reads (which one tick makes depends on the music setting)
        win._controller._is_playing = lambda: False
        win._controller._playing_kind = lambda: None
        # fail loudly: the window swallows a controller tick exception into an 'AOD tick failed' log line
        self.tick_errors, real_tick = [], win._controller.tick

        def tick():
            try:
                return real_tick()
            except Exception as exc:
                self.tick_errors.append(exc)
                raise
        win._controller.tick = tick

    def read(self):
        self.reads += 1
        return self.summary

    def tick(self):
        self.win._tick_once()
        assert not self.tick_errors, "controller tick failed (swallowed by the window): %r" % self.tick_errors

    def strip_calls(self):
        return [(cid, c) for cid in STRIP_CONTROLS for c in self.win.controls[cid].calls]


def test_the_window_builds_the_strip_with_the_one_reader_of_the_property(win):
    win.onInit()
    assert win._strip is not None and win._strip._read_status == ipc.read_claude_status


def test_the_strip_is_drawn_by_the_window_tick_and_shown_through_its_property(win):
    r = StripRig(win)
    assert "claude_strip" not in win.props
    r.tick()
    assert win.props["claude_strip"] == "true"
    assert ("setLabel", "Claude: 1 needs you · 2 working") in win.controls[status_strip.ID_MAIN].calls
    assert ("setLabel", "Docs") in win.controls[status_strip.ID_DETAIL].calls


def test_a_steady_window_tick_makes_no_strip_call_but_reads_the_property_each_time(win):
    r = StripRig(win)
    r.tick()
    before, reads = len(r.strip_calls()), r.reads
    for _ in range(4):
        r.tick()
    assert len(r.strip_calls()) == before and r.reads == reads + 4


def test_nothing_published_shows_no_strip_and_touches_no_control(win):
    r = StripRig(win, summary=None)
    for _ in range(3):
        r.tick()
    assert win.props.get("claude_strip", "") == "" and r.strip_calls() == []


def test_ringing_hides_the_strip_and_it_returns_with_its_text_unchanged(win):
    r = StripRig(win)
    r.tick()
    reads, calls = r.reads, len(r.strip_calls())
    r.ringing = {"alarm_id": "a1", "label": "x"}
    r.tick()
    assert win.props["ringing"] == "true" and win.props["claude_strip"] == "" and r.reads == reads
    r.ringing = None
    r.tick()
    assert win.props["ringing"] == "" and win.props["claude_strip"] == "true" and len(r.strip_calls()) == calls


def test_the_strip_and_the_music_band_are_independent(win):
    r = StripRig(win)
    r.tick()
    assert "music_band" not in win.props and win.props["claude_strip"] == "true"


def test_video_closes_an_auto_opened_window_without_drawing_the_strip(win):
    r = StripRig(win)
    win._controller._auto_opened = True
    win._controller._playing_kind = lambda: "video"
    win._controller._is_playing = lambda: True
    r.tick()
    assert win._native_close == ["close"] and r.strip_calls() == []


def test_the_strip_survives_a_hot_swap_through_every_mode(win, monkeypatch):
    from collections import defaultdict
    state = {"cfg": mode_config("digital")}
    monkeypatch.setattr(window.config, "read_config", lambda path: copy.deepcopy(state["cfg"]))
    pool = defaultdict(FakeControl, win.controls)
    win.getControl = pool.__getitem__
    win.controls = pool
    r = StripRig(win)
    r.tick()
    n = len(r.strip_calls())
    assert n and win.props["claude_strip"] == "true"
    for mode in ("analog", "calendar", "custom", "digital", "calendar", "analog", "digital"):
        state["cfg"] = mode_config(mode)
        win.reload_view()
        assert win.props["mode"] == mode and win.props["claude_strip"] == "true", mode
        r.tick()
        assert len(r.strip_calls()) == n, mode               # no strip control was touched by the swap or a tick
    assert win._native_close == []


def test_oninit_reentry_redraws_the_strip_and_starts_no_new_thread(win):
    r = StripRig(win)
    r.tick()
    win.props.clear()                                   # Kodi rebuilt the window: the properties are gone
    for cid in STRIP_CONTROLS:
        win.controls[cid].calls.clear()
    win.onInit()
    assert win.props["claude_strip"] == "true"
    assert ("setLabel", "Claude: 1 needs you · 2 working") in win.controls[status_strip.ID_MAIN].calls
    assert len(FakeThread.started) == 1


def test_a_failing_strip_never_stops_the_window_tick(win, monkeypatch):
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))
    r = StripRig(win)

    def boom(*a):
        raise RuntimeError("strip broke")

    win._strip.tick = boom
    r.tick()
    assert errors and win.props["ringing"] == ""


def test_strip_controls_missing_from_the_skin_do_not_break_the_tick(win):
    r = StripRig(win)
    for cid in STRIP_CONTROLS:
        del win.controls[cid]
    r.tick()
    assert win.props["ringing"] == ""


def test_the_strip_moves_with_the_burn_in_offset_because_it_lives_in_the_root_group():
    from resources.lib.aod import window as w
    tree = ET.parse(w.__file__.replace("resources/lib/aod/window.py", "resources/skins/Default/1080i/aod.xml")).getroot()
    root = [c for c in tree.iter("control") if c.get("id") == "9000"][0]
    assert "9410" in [c.get("id") for c in root.findall("control")]


def test_the_window_reads_the_status_only_through_the_ipc_reader():
    assert "read_claude_status" in SOURCE and "alarmclock.claude_status" not in SOURCE and "PROP_CLAUDE" not in SOURCE


# --- screensaver mode (Task 24c): started by screensaver.py ---------------------------------------------

from resources.lib.aod import ringing as ringing_rules  # noqa: E402


class FakeAction:
    def __init__(self, action_id):
        self._id = action_id

    def getId(self):
        return self._id


class FakeMonitor:
    """xbmc.Monitor stand-in for the tick thread: abortRequested() walks `script`, then keeps the last value."""
    script = [False]

    def abortRequested(self):
        if len(FakeMonitor.script) > 1:
            return FakeMonitor.script.pop(0)
        return FakeMonitor.script[0]


@pytest.fixture
def fake_monitor(monkeypatch):
    FakeMonitor.script = [False]
    monkeypatch.setattr(window.xbmc, "Monitor", FakeMonitor)   # _AodMonitor already derives from the real class
    monkeypatch.setattr(window, "TICK_SECONDS", 0.01)
    return FakeMonitor


def test_a_new_window_is_not_a_screensaver_by_default(win):
    assert win._screensaver is False


def test_run_aod_screensaver_sets_both_flags_before_do_modal(monkeypatch, recording):
    seen = []
    monkeypatch.setattr(recording, "doModal", lambda self: seen.append((self._auto_opened, self._screensaver)))
    window.run_aod(auto_opened=False, screensaver=True)     # screensaver implies auto-opened
    (w,) = recording.instances
    assert seen == [(True, True)]
    assert w.kwargs == {} and w.args[0] == "aod.xml" and w.args[2:] == ("Default", "1080i")


def test_run_aod_screensaver_still_shuts_down_in_finally_and_never_closes_natively(recording):
    window.run_aod(auto_opened=True, screensaver=True)
    (w,) = recording.instances
    assert w.calls == ["doModal", "_shutdown"]


def test_run_aod_without_the_flag_does_not_touch_the_screensaver_attribute(recording):
    window.run_aod(auto_opened=True)
    (w,) = recording.instances
    assert "_screensaver" not in vars(w) and w._auto_opened is True


def test_oninit_gives_the_controller_the_screensaver_flag(win, monkeypatch):
    seen = []
    real = window.AodController
    monkeypatch.setattr(window, "AodController", lambda **kw: seen.append(kw["screensaver"]) or real(**kw))
    win._screensaver = True
    win.onInit()
    assert seen == [True] and win._controller._screensaver is True


def test_oninit_default_passes_screensaver_false(win, monkeypatch):
    seen = []
    real = window.AodController
    monkeypatch.setattr(window, "AodController", lambda **kw: seen.append(kw["screensaver"]) or real(**kw))
    win.onInit()
    assert seen == [False]


def test_a_screensaver_window_never_runs_reset_screensaver(win, monkeypatch):
    win._screensaver = True
    win.onInit()
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None
    calls = []
    monkeypatch.setattr(window.xbmc, "executebuiltin", calls.append)
    for _ in range(3):
        win._apply(win._controller.tick())
    assert "ResetScreensaver" not in calls


def test_the_normal_window_still_runs_reset_screensaver_when_idle(win, monkeypatch):
    win.onInit()
    win._controller._is_playing = lambda: False
    win._controller._read_ringing = lambda: None
    calls = []
    monkeypatch.setattr(window.xbmc, "executebuiltin", calls.append)
    win._apply(win._controller.tick())
    assert "ResetScreensaver" in calls


def test_tick_thread_closes_the_screensaver_window_once_when_the_script_is_stopped(win, published, fake_monitor):
    win._screensaver = True
    fake_monitor.script = [True]
    win._run()
    win._run()                      # a second observation (or a late close) must not repeat anything
    assert win._native_close == ["close"]
    assert published == [False]
    assert win._stop.is_set()


def test_tick_thread_closes_after_some_ticks_when_the_stop_arrives_later(win, published, fake_monitor, monkeypatch):
    win._screensaver = True
    ticks = []
    monkeypatch.setattr(win, "_tick_once", lambda: ticks.append(1))
    fake_monitor.script = [False, False, True]
    win._run()
    assert len(ticks) == 2
    assert win._native_close == ["close"] and published == [False]


def test_an_abort_closes_a_normal_window_too_once(win, published, fake_monitor):
    fake_monitor.script = [True]                                # Kodi is shutting down; no screensaver involved
    win._run()
    win._run()                                                  # idempotent: nothing repeats
    assert win._native_close == ["close"] and published == [False]
    assert win._stop.is_set()


def test_an_abort_after_some_ticks_closes_a_normal_window(win, published, fake_monitor, monkeypatch):
    ticks = []
    monkeypatch.setattr(win, "_tick_once", lambda: ticks.append(1))
    fake_monitor.script = [False, False, True]
    win._run()
    assert len(ticks) == 2 and win._native_close == ["close"] and published == [False]


def test_a_window_that_was_closed_by_the_user_is_not_closed_again_by_the_exit_path(win, published, fake_monitor):
    win.close()                                                 # the user closed it: _stop is set
    win._run()
    assert win._native_close == ["close"] and published == [False]


def test_the_exit_path_logs_which_kind_of_window_it_closed(win, fake_monitor, monkeypatch):
    lines = []
    monkeypatch.setattr(window.log, "info", lambda msg, *a: lines.append(msg % a))
    fake_monitor.script = [True]
    win._run()
    assert any("window" in line and "closing" in line for line in lines)


def test_a_normal_stop_of_the_screensaver_window_does_not_close_again(win, published, fake_monitor):
    win._screensaver = True
    win._shutdown()                  # what run_aod's finally does once doModal returned
    win._run()
    assert win._native_close == [] and published == [False]


def test_script_stop_then_run_aod_finally_clears_the_flag_exactly_once(win, published, fake_monitor):
    win._screensaver = True
    fake_monitor.script = [True]
    win._run()                       # tick thread closes
    win._shutdown()                  # run_aod's finally afterwards
    assert published == [False] and win._native_close == ["close"]


@pytest.mark.parametrize("action_id", [1, 2, 7, 10, 92, 107])
def test_any_input_closes_the_idle_screensaver_window(win, published, action_id):
    win._screensaver = True
    win.onAction(FakeAction(action_id))
    assert win._native_close == ["close"] and published == [False]


def test_a_normal_window_still_ignores_non_close_actions(win, published):
    win.onAction(FakeAction(1))
    assert win._native_close == [] and published == []
    win.onAction(FakeAction(window.ACTION_NAV_BACK))
    assert win._native_close == ["close"]


def test_ringing_in_the_screensaver_window_uses_the_ringing_actions_and_does_not_close(win, published, monkeypatch):
    win._screensaver = True
    monkeypatch.setattr(ipc, "read_ringing", lambda: {"alarm_id": "a1", "label": "Wake"})
    sent = []
    monkeypatch.setattr(win, "_send", sent.append)
    monkeypatch.setattr(win, "_read_actions", lambda: ("snooze", "dismiss"))
    monkeypatch.setattr(win, "_button_focused", lambda: False)
    win.onAction(FakeAction(ringing_rules.ACTION_SELECT_ITEM))
    win.onAction(FakeAction(ringing_rules.ACTION_NAV_BACK))
    win.onAction(FakeAction(1))      # a stray key while ringing maps to nothing
    assert sent == ["snooze", "dismiss"]
    assert win._native_close == [] and published == []


def test_the_ringing_banner_label_cannot_carry_label_markup(ringer):
    win = ringer.win
    win.onInit()
    ringer.info = {"label": "[B]Wake[/B] [COLOR red]up[/COLOR] $INFO[System.Time]", "alarm_id": "a1"}
    win._apply(TickResult(close=False, offset=None, reset_screensaver=False, ringing=True))
    assert win.props["ringing_label"] == "(B)Wake(/B) (COLOR red)up(/COLOR) $INFO(System.Time)"
    assert "[" not in win.props["ringing_label"] and "]" not in win.props["ringing_label"]


# --- final UI review (R3): background image, ringing race, analog log ------------------------------------------------

def background_config(value, kind="image"):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["common"]["background"] = {"type": kind, "value": value}
    cfg["alarms"] = []
    return cfg


def stored_image(tmp_path):
    from resources.lib.media import Media
    from tests import blobs
    png = blobs.png()
    return Media(str(tmp_path)).save("bg.png", io.BytesIO(png), len(png))


def test_an_image_background_reaches_the_background_control(lwin, monkeypatch, tmp_path):
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    blob = stored_image(tmp_path)
    lwin.state["cfg"] = background_config(blob.id)
    lwin.onInit()
    calls = lwin.controls[window.ID_BACKGROUND].calls
    assert ("setImage", str(tmp_path / "media" / (blob.id + ".png"))) in calls
    assert ("setColorDiffuse", "FFFFFFFF") in calls                 # untinted: the picture itself


@pytest.mark.parametrize("value", ["f" * 32, "not an id", "builtin:black", ""])
def test_an_unresolvable_image_background_falls_back_to_black(lwin, monkeypatch, tmp_path, value):
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    lwin.state["cfg"] = background_config(value)
    lwin.onInit()
    calls = lwin.controls[window.ID_BACKGROUND].calls
    image = [c for c in calls if c[0] == "setImage"][-1][1]
    assert image.endswith("white.png") and ("setColorDiffuse", "FF000000") in calls
    assert lwin._native_close == []


def test_a_broken_media_store_gives_a_black_background_and_keeps_the_clock(lwin, monkeypatch, tmp_path):
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))

    class BrokenMedia:
        def __init__(self, directory):
            raise OSError("profile unreadable")

    monkeypatch.setattr(window, "Media", BrokenMedia)
    monkeypatch.setattr(window.log, "error", lambda *a: None)
    lwin.state["cfg"] = background_config("a" * 32)
    lwin.onInit()
    calls = lwin.controls[window.ID_BACKGROUND].calls
    assert ("setColorDiffuse", "FF000000") in calls and lwin._native_close == []
    assert lwin._layers is not None                                  # the clock is up


def test_a_lookup_that_raises_gives_a_black_background(lwin, monkeypatch, tmp_path):
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(window.log, "error", lambda *a: None)

    class RaisingMedia:
        def __init__(self, directory):
            pass

        def path_for(self, media_id):
            raise RuntimeError("index unreadable")

    monkeypatch.setattr(window, "Media", RaisingMedia)
    lwin.state["cfg"] = background_config("a" * 32)
    lwin.onInit()
    assert ("setColorDiffuse", "FF000000") in lwin.controls[window.ID_BACKGROUND].calls


def test_a_solid_background_is_unchanged(lwin):
    lwin.state["cfg"] = background_config("#102030", kind="solid")
    lwin.onInit()
    calls = lwin.controls[window.ID_BACKGROUND].calls
    assert ("setColorDiffuse", "FF102030") in calls and [c for c in calls if c[0] == "setImage"][-1][1].endswith("white.png")


def test_the_renderer_born_while_ringing_is_suspended(lwin, monkeypatch):
    lwin.onInit()
    lwin._drop_layers()
    lwin._ringing = True
    lwin.apply_view()
    assert lwin._layers._suspended is True


def test_a_stale_ringing_value_never_leaves_a_new_renderer_suspended(lwin, monkeypatch):
    """The tick thread ends the ring (flag first, then it resumes the renderer) while the other thread builds one."""
    lwin.onInit()
    lwin._drop_layers()
    lwin._ringing = True
    real = LayerRenderer.set_suspended
    state = {"calls": 0}

    def racing(self, suspended):
        state["calls"] += 1
        if state["calls"] == 1:                    # the tick thread acts between the read of the flag and the call
            lwin._ringing = False
            real(self, False)
        real(self, suspended)                      # ... and the stale value lands afterwards

    monkeypatch.setattr(LayerRenderer, "set_suspended", racing)
    lwin.apply_view()
    assert lwin._ringing is False
    assert lwin._layers._suspended is False        # the re-check put it right
    assert state["calls"] >= 2


def test_a_stale_not_ringing_value_never_leaves_a_ringing_ui_covered_by_the_clock(lwin, monkeypatch):
    lwin.onInit()
    lwin._drop_layers()
    lwin._ringing = False
    real = LayerRenderer.set_suspended
    state = {"calls": 0}

    def racing(self, suspended):
        state["calls"] += 1
        if state["calls"] == 1:
            lwin._ringing = True
            real(self, True)
        real(self, suspended)

    monkeypatch.setattr(LayerRenderer, "set_suspended", racing)
    lwin.apply_view()
    assert lwin._ringing is True and lwin._layers._suspended is True


# --- upgrade lifecycle: the window leaves when its add-on is gone, and never stacks -------------------------------

_REAL_PUBLISH_AOD_OPEN = ipc.publish_aod_open          # taken at import, before any fixture patches it

def test_addon_available_is_false_only_for_the_unknown_addon_runtime_error(monkeypatch):
    def unknown(*a):
        raise RuntimeError("Unknown addon id 'service.alarmclock'")

    def other(*a):
        raise OSError("disk")

    monkeypatch.setattr(window.xbmcaddon, "Addon", unknown)
    assert window.addon_available() is False
    monkeypatch.setattr(window.xbmcaddon, "Addon", other)
    assert window.addon_available() is True              # not evidence that the add-on is gone
    monkeypatch.setattr(window.xbmcaddon, "Addon", lambda *a: object())
    assert window.addon_available() is True


@pytest.fixture
def lines(monkeypatch):
    out = []
    for name in ("info", "warning", "error"):
        monkeypatch.setattr(window.log, name,
                            lambda msg, *a, _n=name: out.append((_n, msg % a if a else msg)))
    return out


def test_the_window_closes_itself_when_the_addon_is_gone(win, published, fake_monitor, monkeypatch, lines):
    win._addon_probe = lambda: False
    ticks = []
    monkeypatch.setattr(win, "_tick_once", lambda: ticks.append(1))
    fake_monitor.script = [False]                          # Kodi itself keeps running
    win._run()
    assert win._native_close == ["close"]                  # the native window is closed once
    assert published == [False]                            # and the flag cleared
    assert win._stop.is_set()
    assert len(ticks) == 1                                 # one forgiven tick, then gone (ADDON_GONE_TICKS == 2)
    assert [kind for kind, _ in lines] == ["info"]         # exactly one line, no traceback
    assert "no longer available" in lines[0][1]


def test_the_window_closes_with_one_line_and_no_traceback_when_addon_construction_raises(
        win, published, fake_monitor, monkeypatch, lines):
    """The device case: old code, add-on disabled, every xbmcaddon.Addon() raises RuntimeError."""
    def unknown(*a):
        raise RuntimeError("Unknown addon id 'service.alarmclock'")

    monkeypatch.setattr(window.xbmcaddon, "Addon", unknown)
    monkeypatch.setattr(win, "_tick_once", lambda: None)
    fake_monitor.script = [False]
    win._run()
    assert win._native_close == ["close"] and published == [False]
    assert all(kind != "error" for kind, _ in lines)
    assert [kind for kind, _ in lines] == ["info"]


def test_a_screensaver_window_leaves_too_and_says_so(win, published, fake_monitor, monkeypatch, lines):
    win._screensaver = True
    win._addon_probe = lambda: False
    monkeypatch.setattr(win, "_tick_once", lambda: None)
    fake_monitor.script = [False]
    win._run()
    assert win._native_close == ["close"] and published == [False]
    assert "screensaver" in lines[0][1]


def test_one_failed_probe_is_forgiven(win, published, fake_monitor, monkeypatch):
    answers = iter([False, True, False, True])
    win._addon_probe = lambda: next(answers)
    results = [win._addon_is_gone() for _ in range(4)]
    assert results == [False, False, False, False]
    assert win._native_close == [] and published == [] and not win._stop.is_set()


def test_two_failed_probes_in_a_row_close(win, published):
    win._addon_probe = lambda: False
    assert win._addon_is_gone() is False
    assert win._addon_is_gone() is True
    assert win._native_close == ["close"] and published == [False]


def test_a_probe_that_raises_counts_as_available(win, published):
    def boom():
        raise ValueError("odd")

    win._addon_probe = boom
    assert [win._addon_is_gone() for _ in range(3)] == [False, False, False]
    assert win._native_close == []


def test_a_window_with_its_addon_keeps_ticking_and_beats_every_tick(win, published, fake_monitor, monkeypatch):
    beats, ticks = [], []
    monkeypatch.setattr(window.ipc, "publish_aod_beat", lambda: beats.append(1))
    monkeypatch.setattr(win, "_tick_once", lambda: ticks.append(1))
    fake_monitor.script = [False, False, False, True]
    win._run()
    assert len(beats) == len(ticks) == 3
    assert win._addon_missing == 0


def test_a_failing_heartbeat_never_stops_the_tick(win, published, fake_monitor, monkeypatch, lines):
    def boom():
        raise RuntimeError("no window")

    ticks = []
    monkeypatch.setattr(window.ipc, "publish_aod_beat", boom)
    monkeypatch.setattr(win, "_tick_once", lambda: ticks.append(1))
    fake_monitor.script = [False, False, True]
    win._run()
    assert len(ticks) == 2
    assert len([1 for kind, _ in lines if kind == "error"]) == 1     # logged once until it recovers


def test_reading_the_ringing_settings_of_a_gone_addon_is_one_warning_line(win, monkeypatch, lines):
    def unknown(*a):
        raise RuntimeError("Unknown addon id 'service.alarmclock'")

    monkeypatch.setattr(window.xbmcaddon, "Addon", unknown)
    assert win._read_actions() == ringing_rules.normalize_actions(None, None)
    assert [kind for kind, _ in lines] == ["warning"]


def test_run_aod_does_not_open_a_second_window_on_a_live_one(recording, monkeypatch, lines):
    monkeypatch.setattr(window.ipc, "is_aod_window_alive", lambda: True)
    window.run_aod(auto_opened=True)
    window.run_aod(auto_opened=False, screensaver=True)
    assert recording.instances == []
    assert [kind for kind, _ in lines] == ["info", "info"]


def test_run_aod_opens_when_no_window_is_beating(recording, monkeypatch):
    monkeypatch.setattr(window.ipc, "is_aod_window_alive", lambda: False)
    window.run_aod()
    assert len(recording.instances) == 1


def test_the_flag_is_kept_by_a_live_window_and_cleared_when_it_closes(win, monkeypatch):
    """ipc end to end with a dict-backed Home window: open -> a service start finds it alive -> close clears it."""
    store = {}

    class DictWindow:
        def __init__(self, window_id=0):
            pass

        def setProperty(self, key, value):
            store[key] = value

        def getProperty(self, key):
            return store.get(key, "")

        def clearProperty(self, key):
            store.pop(key, None)

    monkeypatch.setattr(xbmcgui, "Window", DictWindow)
    monkeypatch.setattr(ipc, "publish_aod_open", _REAL_PUBLISH_AOD_OPEN)   # the `published` fixture replaced it
    win.onInit()                                    # publishes the flag and the first heartbeat
    assert ipc.is_aod_open() and ipc.is_aod_window_alive()
    win._shutdown()                                 # what close() / run_aod's finally do
    assert not ipc.is_aod_open() and not ipc.is_aod_window_alive()
    assert ipc.PROP_AOD_OPEN not in store and ipc.PROP_AOD_BEAT not in store


# --- switching the calendar view with the remote (1.2.3) -------------------------------------------------------------
# Kodi's ACTION_MOVE_LEFT is 1 and ACTION_MOVE_RIGHT is 2. Left/Right switch only as a program (not the screensaver), in
# calendar mode, while nothing rings; every other key, mode and state behaves as before. The decisions of the switch itself
# (cycle, override, hint, one rebuild) are tested in test_calendar_switch.

LEFT_KEY, RIGHT_KEY = 1, 2


def press(win, *action_ids):
    for action_id in action_ids:
        win.onAction(Act(action_id))


def saved_view(win):
    return win.state["cfg"]["aod"]["calendar"]["view"]


@pytest.fixture
def remote(cal_win, monkeypatch):
    """A calendar-mode window that is open and idle, with the ringing state under the test's control (`.ringer`)."""
    ringer = Ringer(cal_win, monkeypatch)
    cal_win.onInit()
    idle(cal_win)
    cal_win.ringer = ringer
    return cal_win


@pytest.fixture
def previewed(cal_win, monkeypatch):
    """Like `remote`, plus the preview port: `.preview.value` is what ipc.read_preview answers. The port is patched BEFORE
    onInit because the controller keeps the reader it is built with (as in the real path: ipc.read_preview, published by
    POST /api/aod/preview)."""
    preview = Preview(cal_win, monkeypatch)
    ringer = Ringer(cal_win, monkeypatch)
    cal_win.onInit()
    idle(cal_win)
    cal_win.ringer, cal_win.preview = ringer, preview
    return cal_win


def reopen(win):
    """A second window object over the same fake controls: what the next run_aod makes after the first one closed."""
    second = window.AodWindow("aod.xml", "/addon", "Default", "1080i")
    second.getControl = win.getControl
    second.props = {}
    second.setProperty = lambda key, value: second.props.__setitem__(key, value)
    second._names = formats.ENGLISH
    return second


def test_right_cycles_day_week_month_day_and_left_goes_back(remote):
    win = remote
    assert win.props["calendar_view"] == "day"
    seen = []
    for key in (RIGHT_KEY, RIGHT_KEY, RIGHT_KEY, LEFT_KEY, LEFT_KEY, LEFT_KEY):
        press(win, key)
        seen.append(win.props["calendar_view"])
    assert seen == ["week", "month", "day", "month", "week", "day"]
    assert win._native_close == []


def test_the_switch_shows_the_hint_and_never_touches_the_saved_config(remote):
    win = remote
    before = copy.deepcopy(win.state["cfg"])
    press(win, RIGHT_KEY)
    assert win.props["calendar_hint"] == "Week"
    press(win, LEFT_KEY, LEFT_KEY)
    assert win.props["calendar_hint"] == "Month"
    assert win.state["cfg"] == before and saved_view(win) == "day"


def test_the_switch_is_drawn_at_once_with_the_header_of_the_new_view(remote):
    win = remote
    press(win, RIGHT_KEY)
    assert cal_calls(win, geo.W_DATE, "setLabel") and cal_calls(win, geo.W_TIME, "setLabel")


def test_the_window_gives_its_own_override_to_the_calendar_mode(remote):
    win = remote
    assert win._calendar._override is win._view_override


def test_ringing_keys_are_unchanged_and_left_right_do_not_switch_while_it_rings(remote):
    win = remote
    ringer = win.ringer
    ringer.start()
    press(win, LEFT_KEY, RIGHT_KEY, RIGHT_KEY)
    assert win.props["calendar_view"] == "day" and not win._view_override.active
    assert win.props["calendar_hint"] == "" and ringer.sent == [] and win._native_close == []
    press(win, 7, 10)                                              # OK snoozes and Back dismisses, as before
    assert ringer.sent == ["snooze", "dismiss"] and win._native_close == []
    ringer.stop()
    press(win, RIGHT_KEY)
    assert win.props["calendar_view"] == "week"                    # and the remote works again afterwards


def test_the_published_ringing_state_blocks_the_switch_before_the_tick_has_seen_it(remote):
    win = remote
    win.ringer.info = {"label": "Wake up", "alarm_id": "a1"}        # published, the tick thread has not applied it yet
    press(win, RIGHT_KEY)
    assert win.props["calendar_view"] == "day"


@pytest.mark.parametrize("action_id", [LEFT_KEY, RIGHT_KEY, 3, 4, 7, 107])
def test_as_the_screensaver_any_key_wakes_and_nothing_switches(cal_win, action_id):
    win = cal_win
    win._screensaver = True
    win.onInit()
    idle(win)
    press(win, action_id)
    assert win._native_close == ["close"] and win.props["calendar_view"] == "day" and not win._view_override.active


@pytest.mark.parametrize("mode", ["digital", "analog", "custom"])
def test_other_modes_ignore_left_and_right(cal_win, mode):
    win = cal_win
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = mode
    win.state["cfg"] = cfg
    win.onInit()
    idle(win)
    press(win, LEFT_KEY, RIGHT_KEY)
    assert win._calendar is None and win._native_close == [] and not win._view_override.active
    assert "calendar_view" not in win.props and "calendar_hint" not in win.props


@pytest.mark.parametrize("action_id", [0, 3, 4, 7, 100, 107, -1])
def test_every_other_key_leaves_the_calendar_alone(remote, action_id):
    win = remote
    press(win, action_id)
    assert win.props["calendar_view"] == "day" and not win._view_override.active and win._native_close == []


@pytest.mark.parametrize("action_id", [10, 13, 92])
def test_back_and_stop_still_close_the_calendar_window(remote, action_id):
    win = remote
    press(win, action_id)
    assert win._native_close == ["close"]


def test_a_failing_switch_is_logged_and_never_raised(remote, monkeypatch):
    win = remote
    errors = []
    monkeypatch.setattr(window.log, "error", lambda *a: errors.append(a))

    def boom(direction, now):
        raise RuntimeError("calendar broke")

    monkeypatch.setattr(win._calendar, "switch", boom)
    press(win, RIGHT_KEY)
    assert errors and win._native_close == []


# --- the override lives until the window closes ----------------------------------------------------------------------------

def test_the_choice_is_gone_when_the_window_closes_and_opens_again(remote):
    win = remote
    press(win, RIGHT_KEY)
    assert win.props["calendar_view"] == "week"
    win.close()
    second = reopen(win)
    second.onInit()
    assert second._view_override is not win._view_override and not second._view_override.active
    assert second.props["calendar_view"] == "day" and saved_view(win) == "day"      # the saved view, which never changed


def test_a_re_init_of_the_same_window_keeps_the_choice(remote):
    win = remote
    press(win, RIGHT_KEY)
    win.onInit()                                                   # Kodi activated the window again
    assert win.props["calendar_view"] == "week"


def test_a_changed_saved_view_drops_the_choice_on_hot_reload(remote):
    win = remote
    press(win, RIGHT_KEY)                                          # week, over a saved "day"
    win.state["cfg"] = calendar_config(view="month")               # the web UI saved "month"
    win.reload_view()
    assert win.props["calendar_view"] == "month" and not win._view_override.active
    win.state["cfg"] = calendar_config(view="day")
    win.reload_view()
    assert win.props["calendar_view"] == "day"


def test_other_config_changes_keep_the_choice(remote):
    win = remote
    press(win, RIGHT_KEY)
    win.state["cfg"] = calendar_config(show_seconds=False, time_format="12h", first_day="sun", week_numbers=True)
    win.state["cfg"]["aod"]["common"]["dim_level"] = 0.3
    win.state["cfg"]["alarms"] = [{"id": "a1", "enabled": True, "time": "06:30", "days": [1], "one_shot_date": None}]
    win.reload_view()
    assert win.props["calendar_view"] == "week" and win._view_override.active
    win.state["cfg"] = calendar_config(show_seconds=False, view="day")      # saved again with the same view
    win.reload_view()
    assert win.props["calendar_view"] == "week"


def test_the_choice_survives_a_trip_through_another_mode_in_the_same_window(remote):
    win = remote
    press(win, RIGHT_KEY)
    other = copy.deepcopy(config.DEFAULT_CONFIG)
    other["aod"]["mode"] = "analog"
    win.state["cfg"] = other
    win.reload_view()
    assert win._calendar is None and win.props["mode"] == "analog"
    win.state["cfg"] = calendar_config()
    win.reload_view()
    assert win.props["mode"] == "calendar" and win.props["calendar_view"] == "week"


# --- the web preview -----------------------------------------------------------------------------------------------------

def test_a_preview_takes_the_screen_and_the_remote_does_nothing_until_it_ends(previewed):
    win = previewed
    preview = win.preview
    press(win, RIGHT_KEY)                                          # week
    preview.value = {"calendar": {"view": "month"}}                # the web UI previews the month view
    win.reload_view()
    assert win.props["calendar_view"] == "month" and not win._view_override.active
    press(win, RIGHT_KEY, LEFT_KEY)
    assert win.props["calendar_view"] == "month"                   # keys do not fight the preview
    preview.value = None                                           # it lapsed: the tick reloads to the saved config
    win.reload_view()
    assert win.props["calendar_view"] == "day"
    press(win, RIGHT_KEY)
    assert win.props["calendar_view"] == "week"


def test_the_tick_that_ends_a_preview_also_hands_the_remote_back(previewed):
    win = previewed
    preview = win.preview
    preview.value = {"mode": "calendar", "calendar": {"view": "week"}}
    win.reload_view()
    press(win, RIGHT_KEY)
    assert win.props["calendar_view"] == "week"
    preview.value = None
    win._tick_once()                                               # _check_preview_expiry reloads
    assert win.props["calendar_view"] == "day"
    press(win, RIGHT_KEY)
    assert win.props["calendar_view"] == "week"


# --- no flicker loop -------------------------------------------------------------------------------------------------------

def test_one_rebuild_per_switch_and_none_from_the_ticks_that_follow(remote, monkeypatch):
    win = remote

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 14, 18, 30, 5)

    monkeypatch.setattr(window, "datetime", Frozen)
    rebuilds = []
    for name, view in win._calendar._views.items():
        def counting(body, real=view.rebuild, name=name):
            rebuilds.append(name)
            return real(body)

        view.rebuild = counting
    win._tick_once()
    assert rebuilds == ["day"]
    press(win, RIGHT_KEY)
    assert rebuilds == ["day", "week"]
    for _ in range(5):
        win._tick_once()
    assert rebuilds == ["day", "week"]
    press(win, LEFT_KEY)
    for _ in range(3):
        win._tick_once()
    assert rebuilds == ["day", "week", "day"]
