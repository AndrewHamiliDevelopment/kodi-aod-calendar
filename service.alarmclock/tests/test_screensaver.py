"""screensaver.py: the thin xbmc.ui.screensaver entry that shows the AOD window as Kodi's screensaver."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import screensaver
from resources.lib import ipc, log

SOURCE = Path(screensaver.__file__).read_text(encoding="utf-8")


@pytest.fixture
def runs(monkeypatch):
    from resources.lib.aod import window
    calls = []
    monkeypatch.setattr(window, "run_aod", lambda auto_opened=False, screensaver=False:
                        calls.append({"auto_opened": auto_opened, "screensaver": screensaver}))
    return calls


@pytest.fixture
def logged(monkeypatch):
    lines = []
    monkeypatch.setattr(log, "info", lambda msg, *a: lines.append(("info", msg % a if a else msg)))
    monkeypatch.setattr(log, "error", lambda msg, *a: lines.append(("error", msg % a if a else msg)))
    return lines


def test_main_does_not_open_a_second_window_when_the_aod_is_open(monkeypatch, runs, logged):
    monkeypatch.setattr(ipc, "is_aod_open", lambda: True)
    screensaver.main()
    assert runs == []
    assert [kind for kind, _ in logged] == ["info", "info"]


def test_main_opens_the_window_as_the_screensaver_when_it_is_closed(monkeypatch, runs, logged):
    monkeypatch.setattr(ipc, "is_aod_open", lambda: False)
    screensaver.main()
    assert runs == [{"auto_opened": True, "screensaver": True}]
    assert logged[0][0] == "info" and "screensaver" in logged[0][1]


def test_main_logs_one_info_line_first(monkeypatch, runs, logged):
    monkeypatch.setattr(ipc, "is_aod_open", lambda: False)
    screensaver.main()
    assert logged[0] == ("info", "screensaver script started")


def test_main_logs_and_swallows_a_failing_window(monkeypatch, logged):
    from resources.lib.aod import window
    monkeypatch.setattr(ipc, "is_aod_open", lambda: False)

    def boom(**kw):
        raise RuntimeError("window exploded")

    monkeypatch.setattr(window, "run_aod", boom)
    screensaver.main()                                   # does not raise
    errors = [text for kind, text in logged if kind == "error"]
    assert len(errors) == 1 and "window exploded" in errors[0] and "Traceback" in errors[0]


def test_main_swallows_a_failing_flag_read(monkeypatch, runs, logged):
    def boom():
        raise RuntimeError("no home window")

    monkeypatch.setattr(ipc, "is_aod_open", boom)
    screensaver.main()
    assert runs == [] and any(kind == "error" for kind, _ in logged)


def test_importing_the_entry_stays_cheap_the_window_module_is_imported_lazily():
    tree = ast.parse(SOURCE)
    top_level = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    names = {a.name for n in top_level for a in n.names}
    modules = {n.module for n in top_level if isinstance(n, ast.ImportFrom)}
    assert "window" not in names and not any(m and m.endswith("aod") for m in modules)
    assert "xbmc" not in names and "xbmcgui" not in names
