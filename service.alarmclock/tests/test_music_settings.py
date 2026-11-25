"""MusicSettings and its cached reader (Task 24b)."""
from __future__ import annotations

import pytest

from resources.lib.aod import music_settings
from resources.lib.aod.music_settings import MusicSettings, MusicSettingsReader


class Addon:
    created = 0

    def __init__(self, values=None, fail=()):
        Addon.created += 1
        self.values, self.fail, self.reads = values or {}, set(fail), []

    def getSettingBool(self, key):
        self.reads.append(key)
        if key in self.fail:
            raise RuntimeError("no such setting")
        return self.values[key]


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(values=None, fail=(), clock=None):
    Addon.created = 0
    state = {"values": values if values is not None else {}, "fail": fail, "addons": []}

    def factory():
        a = Addon(state["values"], state["fail"])
        state["addons"].append(a)
        return a

    clock = clock or Clock()
    return MusicSettingsReader(addon_factory=factory, clock=clock), state, clock


def test_defaults():
    s = MusicSettings()
    assert (s.aod_during_music, s.music_show_now_playing, s.music_show_cover_art) == (False, True, False)
    assert MusicSettings.KEYS == ("aod_during_music", "music_show_now_playing", "music_show_cover_art")


@pytest.mark.parametrize("on,text,cover,enabled", [
    (False, True, True, False), (True, False, False, False), (True, True, False, True),
    (True, False, True, True), (True, True, True, True)])
def test_band_enabled(on, text, cover, enabled):
    assert MusicSettings(on, text, cover).band_enabled is enabled


def test_reads_the_three_values_through_a_fresh_addon():
    r, state, _ = make({"aod_during_music": True, "music_show_now_playing": False, "music_show_cover_art": True})
    assert r.read() == MusicSettings(True, False, True)
    assert len(state["addons"]) == 1 and state["addons"][0].reads == list(MusicSettings.KEYS)


def test_cached_for_two_seconds_then_a_new_addon_is_made():
    r, state, clock = make({"aod_during_music": True, "music_show_now_playing": True, "music_show_cover_art": False})
    r.read()
    clock.t += 1.9
    state["values"]["aod_during_music"] = False
    assert r.read().aod_during_music is True and len(state["addons"]) == 1
    clock.t += 0.2
    assert r.read().aod_during_music is False and len(state["addons"]) == 2


def test_a_clock_stepping_back_refreshes():
    r, state, clock = make({"aod_during_music": True, "music_show_now_playing": True, "music_show_cover_art": False})
    r.read()
    clock.t -= 50
    r.read()
    assert len(state["addons"]) == 2


def test_a_missing_key_falls_back_to_its_default_individually():
    r, _, _ = make({"aod_during_music": True, "music_show_cover_art": True}, fail=("music_show_now_playing",))
    assert r.read() == MusicSettings(True, True, True)


@pytest.mark.parametrize("bad", [None, "true", 1, object()])
def test_non_bool_values_use_the_default(bad):
    r, _, _ = make({"aod_during_music": bad, "music_show_now_playing": bad, "music_show_cover_art": bad})
    assert r.read() == MusicSettings()


def test_an_addon_that_cannot_be_made_keeps_the_last_values_and_never_raises(monkeypatch):
    errors = []
    monkeypatch.setattr(music_settings.log, "error", lambda *a: errors.append(a))
    clock = Clock()
    values = {"aod_during_music": True, "music_show_now_playing": False, "music_show_cover_art": True}
    ok = {"on": True}

    def factory():
        if not ok["on"]:
            raise OSError("addon store unreadable")      # an unexpected failure: logged with its traceback
        return Addon(values)

    r = MusicSettingsReader(addon_factory=factory, clock=clock)
    first = r.read()
    ok["on"] = False
    for _ in range(3):
        clock.t += 3
        assert r.read() == first
    assert len(errors) == 1                    # logged once until it recovers
    ok["on"] = True
    clock.t += 3
    assert r.read() == first
    ok["on"] = False
    clock.t += 3
    r.read()
    assert len(errors) == 2


def test_an_unknown_addon_id_is_one_warning_line_without_a_traceback(monkeypatch):
    """Kodi raises RuntimeError("Unknown addon id") while the add-on is disabled or replaced (an upgrade)."""
    errors, warnings = [], []
    monkeypatch.setattr(music_settings.log, "error", lambda *a: errors.append(a))
    monkeypatch.setattr(music_settings.log, "warning", lambda msg, *a: warnings.append(msg % a if a else msg))
    clock = Clock()

    def factory():
        raise RuntimeError("Unknown addon id 'service.alarmclock'")

    r = MusicSettingsReader(addon_factory=factory, clock=clock)
    for _ in range(4):
        assert r.read() == MusicSettings()
        clock.t += 3
    assert errors == []                                   # no traceback line
    assert len(warnings) == 1                             # once until it recovers
    assert "Unknown addon id" in warnings[0] and "Traceback" not in warnings[0]


def test_the_default_factory_failing_with_unknown_addon_id_does_not_raise_or_trace(monkeypatch):
    import xbmcaddon
    errors = []
    monkeypatch.setattr(music_settings.log, "error", lambda *a: errors.append(a))
    monkeypatch.setattr(music_settings.log, "warning", lambda *a: None)

    def boom(*a):
        raise RuntimeError("Unknown addon id 'service.alarmclock'")

    monkeypatch.setattr(xbmcaddon, "Addon", boom)
    assert MusicSettingsReader(clock=Clock()).read() == MusicSettings()
    assert errors == []


def test_first_read_failure_gives_the_defaults():
    def factory():
        raise RuntimeError("x")

    assert MusicSettingsReader(addon_factory=factory, clock=Clock()).read() == MusicSettings()


def test_default_factory_is_a_fresh_xbmcaddon_object_per_refresh(monkeypatch):
    import xbmcaddon
    made = []

    class A(Addon):
        def __init__(self):
            super().__init__({k: True for k in MusicSettings.KEYS})
            made.append(self)

    monkeypatch.setattr(xbmcaddon, "Addon", A)
    clock = Clock()
    r = MusicSettingsReader(clock=clock)
    r.read()
    clock.t += 5
    r.read()
    assert len(made) == 2
