"""Smoke tests: the Kodi window class is thin; its decisions are tested in test_aod_controller."""
from __future__ import annotations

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

from resources.lib import ipc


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


@pytest.fixture
def win(monkeypatch, published):
    FakeThread.started = []
    monkeypatch.setattr(window.threading, "Thread", FakeThread)
    w = window.AodWindow("aod.xml", "/addon", "Default", "1080i")
    controls = {cid: FakeControl() for cid in (window.ID_ROOT, window.ID_BACKGROUND,
                                               window.ID_PLACEHOLDER, window.ID_DIM)}
    w.getControl = controls.__getitem__
    w.controls = controls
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
