from __future__ import annotations

import xbmc
import xbmcgui

from resources.lib.kodi_ui import KodiUi
from tests.helpers import T


def test_show_ringing_posts_a_notification_without_sound(monkeypatch):
    calls = []

    class FakeDialog:
        def notification(self, *args):
            calls.append(args)

    monkeypatch.setattr(xbmcgui, "Dialog", FakeDialog)
    KodiUi().show_ringing("Wake up", "a1")
    assert calls == [("Alarm", "Wake up", xbmcgui.NOTIFICATION_INFO, 5000, False)]


def test_wake_screen_deactivates_the_screensaver(monkeypatch):
    builtins = []
    monkeypatch.setattr(xbmc, "executebuiltin", lambda b, *a, **k: builtins.append(b))
    KodiUi().wake_screen()
    assert builtins == ["deactivatescreensaver"]


def test_notify_shows_a_warning_notification(monkeypatch):
    calls = []

    class FakeDialog:
        def notification(self, *args):
            calls.append(args)

    monkeypatch.setattr(xbmcgui, "Dialog", FakeDialog)
    KodiUi().notify("Missed alarm")
    assert calls == [("Alarm Clock", "Missed alarm", xbmcgui.NOTIFICATION_WARNING, 5000)]


def test_snoozed_and_idle_are_silent_no_ops(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not touch Kodi")

    monkeypatch.setattr(xbmc, "executebuiltin", boom)
    monkeypatch.setattr(xbmcgui, "Dialog", boom)
    ui = KodiUi()
    ui.show_snoozed(T(2026, 11, 16, 6, 9))
    ui.show_idle()
