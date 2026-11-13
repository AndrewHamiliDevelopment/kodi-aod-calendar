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
