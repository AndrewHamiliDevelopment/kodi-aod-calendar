"""Task 25 (hardening): CEC wake option, gated debug logging, missing media and missing alarm sounds."""
from __future__ import annotations

import io
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import xbmc
import xbmcaddon

from resources.lib import kodi_ui, log, sounds as sounds_module
from resources.lib.aod import formats
from resources.lib.aod.modes_custom import LayerRenderer, RenderContext, make_resolver
from resources.lib.kodi_ui import KodiUi
from resources.lib.media import Media
from resources.lib.sounds import Sounds
from tests import blobs
from tests.helpers import T, make_alarm
from tests.test_engine import Rig

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "resources" / "settings.xml"
PO = ROOT / "resources" / "language" / "resource.language.en_gb" / "strings.po"


@pytest.fixture
def lines(monkeypatch):
    """Every xbmc.log call as (level, message)."""
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append((level, msg)))
    return seen


@pytest.fixture
def builtins(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "executebuiltin", lambda b, *a, **k: seen.append(b))
    return seen


def setting(sid):
    found = [s for s in ET.parse(SETTINGS).getroot().iter("setting") if s.get("id") == sid]
    assert len(found) == 1
    return found[0]


def po_strings():
    return dict(re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', PO.read_text(encoding="utf-8")))


class FakeAddonFactory:
    """Stands in for xbmcaddon.Addon: counts the instances made and answers getSettingBool from `values`."""

    def __init__(self, values):
        self.values = values
        self.made = 0
        self.fail_make = False
        self.fail_read = False
        self.delay = 0.0               # seconds a made Addon takes, to let threads overlap

    def __call__(self):
        if self.fail_make:
            raise RuntimeError("no addon")
        self.made += 1
        if self.delay:
            time.sleep(self.delay)
        outer = self

        class A:
            def getSettingBool(self, sid):
                if outer.fail_read:
                    raise RuntimeError("unknown setting")
                return outer.values[sid]

        return A()


# --- settings.xml / strings.po ------------------------------------------------------------------------------------

@pytest.mark.parametrize("sid,group", [("cec_wake", "30016"), ("debug_logging", "30027")])
def test_new_settings_are_off_by_default_toggles_with_label_and_help(sid, group):
    s = setting(sid)
    assert s.get("type") == "boolean" and s.findtext("default") == "false" and s.findtext("level") == "0"
    assert s.find("control").get("type") == "toggle"
    strings = po_strings()
    assert s.get("label") in strings and s.get("help") in strings and len(strings[s.get("help")]) > 40
    (parent,) = [g for g in ET.parse(SETTINGS).getroot().iter("group")
                 if sid in [c.get("id") for c in g.findall("setting")]]    # by id: a second parse gives new Elements
    assert parent.get("label") == group


def test_cec_wake_sits_with_the_alarm_screen_settings_and_old_ids_are_not_renumbered():
    strings = po_strings()
    (group,) = [g for g in ET.parse(SETTINGS).getroot().iter("group") if g.get("label") == "30016"]
    assert [s.get("id") for s in group.findall("setting")] == ["ringing_ok_action", "ringing_back_action", "cec_wake"]
    assert strings["30016"] == "Alarm screen" and strings["30024"].startswith("Show the cover image")
    ids = [int(i) for i in strings]
    start = ids.index(30025)
    assert ids[start:start + 5] == [30025, 30026, 30027, 30028, 30029]       # in place, not renumbered
    assert ids[:start] == sorted(ids[:start]) and all(i < 30025 for i in ids[:start])


# --- CEC wake ---------------------------------------------------------------------------------------------------------

def test_cec_wake_only_when_enabled(builtins, lines):
    KodiUi(cec_enabled=lambda: False).wake_screen()
    assert builtins == ["WakeUp"]
    assert [m for _, m in lines if "CEC" in m] == []        # nothing logged when it is off
    del builtins[:]
    KodiUi(cec_enabled=lambda: True).wake_screen()
    assert builtins == ["WakeUp", "CECActivateSource"]      # WakeUp first, then the TV is asked to switch input
    assert [(level, m) for level, m in lines if "CEC" in m] == [
        (xbmc.LOGINFO, "[service.alarmclock] CEC: activate source requested")]     # exactly one INFO line, no debug needed


def test_cec_setting_is_read_at_wake_time_from_a_fresh_addon(monkeypatch, builtins):
    factory = FakeAddonFactory({"cec_wake": False})
    monkeypatch.setattr(xbmcaddon, "Addon", factory)
    ui = KodiUi()
    ui.wake_screen()
    assert builtins == ["WakeUp"] and factory.made == 1
    factory.values["cec_wake"] = True                           # the user flips it while the service runs
    ui.wake_screen()
    assert builtins == ["WakeUp", "WakeUp", "CECActivateSource"] and factory.made == 2


@pytest.mark.parametrize("how", ["no_addon", "read_fails"])
def test_a_failing_cec_setting_read_means_off(monkeypatch, builtins, how):
    factory = FakeAddonFactory({"cec_wake": True})
    factory.fail_make, factory.fail_read = how == "no_addon", how == "read_fails"
    monkeypatch.setattr(xbmcaddon, "Addon", factory)
    KodiUi().wake_screen()
    assert builtins == ["WakeUp"]


def test_a_non_boolean_setting_answer_means_off(monkeypatch, builtins):
    monkeypatch.setattr(xbmcaddon, "Addon", FakeAddonFactory({"cec_wake": "true"}))
    KodiUi().wake_screen()
    assert builtins == ["WakeUp"]


def test_a_failing_reader_is_logged_once_and_does_not_stop_the_wake(builtins, lines):
    def boom():
        raise RuntimeError("settings gone")

    ui = KodiUi(cec_enabled=boom)
    for _ in range(3):
        ui.wake_screen()
    assert builtins == ["WakeUp"] * 3
    errors = [m for level, m in lines if level == xbmc.LOGERROR]
    assert len(errors) == 1 and "CEC" in errors[0]


@pytest.mark.parametrize("failing", ["WakeUp", "CECActivateSource"])
def test_a_failing_builtin_is_logged_and_never_raises_or_blocks_the_other(monkeypatch, lines, failing):
    seen = []

    def run(builtin, *a, **k):
        seen.append(builtin)
        if builtin == failing:
            raise RuntimeError("builtin failed")

    monkeypatch.setattr(xbmc, "executebuiltin", run)
    ui = KodiUi(cec_enabled=lambda: True)
    ui.wake_screen()
    ui.wake_screen()
    assert seen == ["WakeUp", "CECActivateSource"] * 2        # the other step still runs, every time
    errors = [m for level, m in lines if level == xbmc.LOGERROR]
    assert len(errors) == 1 and "Traceback" in errors[0]       # logged once until it recovers


def test_the_default_cec_reader_is_off_when_the_setting_cannot_be_read(monkeypatch):
    monkeypatch.setattr(xbmcaddon, "Addon", FakeAddonFactory({}))     # unknown id raises KeyError inside the read
    assert kodi_ui.read_cec_wake() is False


# --- debug logging ------------------------------------------------------------------------------------------------------

class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def debug_setting(monkeypatch):
    """A fresh-Addon debug_logging setting with a fake clock; returns (factory, clock)."""
    factory = FakeAddonFactory({"debug_logging": False})
    clock = Clock()
    monkeypatch.setattr(log, "_read_debug_setting", lambda: xbmcaddon.Addon().getSettingBool("debug_logging"))
    monkeypatch.setattr(xbmcaddon, "Addon", factory)
    monkeypatch.setattr(log, "_clock", clock)
    log.reset_debug_cache()
    return factory, clock


def test_debug_logging_gated(lines, debug_setting):
    factory, clock = debug_setting
    log.debug("hidden %s", 1)
    log.info("i")
    log.warning("w")
    log.error("e")
    assert lines == [(xbmc.LOGINFO, "[service.alarmclock] i"), (xbmc.LOGWARNING, "[service.alarmclock] w"),
                     (xbmc.LOGERROR, "[service.alarmclock] e")]      # info/warning/error are never gated
    del lines[:]
    factory.values["debug_logging"] = True
    clock.now += log.DEBUG_CACHE_SECONDS
    log.debug("shown %s", 2)
    assert lines == [(xbmc.LOGINFO, "[service.alarmclock] DEBUG shown 2")]   # LOGINFO: Kodi hides LOGDEBUG by default


def test_debug_setting_is_read_at_most_once_per_interval(lines, debug_setting):
    factory, clock = debug_setting
    for _ in range(50):
        log.debug("x")
    assert factory.made == 1 and lines == []
    factory.values["debug_logging"] = True
    clock.now += log.DEBUG_CACHE_SECONDS - 1
    log.debug("still cached")
    assert factory.made == 1 and lines == []
    clock.now += 1
    log.debug("now on")
    assert factory.made == 2 and [m for _, m in lines] == ["[service.alarmclock] DEBUG now on"]
    factory.values["debug_logging"] = False
    clock.now += log.DEBUG_CACHE_SECONDS
    log.debug("off again")
    assert factory.made == 3 and len(lines) == 1


def test_a_clock_that_steps_back_rereads_instead_of_sticking(lines, debug_setting):
    factory, clock = debug_setting
    log.debug("x")
    clock.now -= 500
    log.debug("y")
    assert factory.made == 2


def test_a_failing_debug_setting_read_never_raises_and_keeps_the_last_value(lines, debug_setting):
    factory, clock = debug_setting
    factory.values["debug_logging"] = True
    log.debug("on")
    assert len(lines) == 1
    del lines[:]
    factory.fail_make = True
    for _ in range(3):
        clock.now += log.DEBUG_CACHE_SECONDS
        log.debug("still on while the read fails")
    assert [m for level, m in lines if "DEBUG" in m] == ["[service.alarmclock] DEBUG still on while the read fails"] * 3
    warnings = [m for level, m in lines if level == xbmc.LOGWARNING]
    assert len(warnings) == 1                                       # reported once, not per attempt


def test_debug_is_off_when_the_first_read_fails_or_is_not_a_boolean(lines, debug_setting):
    factory, clock = debug_setting
    factory.fail_read = True
    log.debug("x")
    assert [m for level, m in lines if level != xbmc.LOGWARNING] == []
    factory.fail_read = False
    factory.values["debug_logging"] = "true"
    clock.now += log.DEBUG_CACHE_SECONDS
    log.debug("y")
    assert [m for level, m in lines if level != xbmc.LOGWARNING] == []


def test_debug_never_raises_even_if_xbmc_log_does(monkeypatch, debug_setting):
    factory, _ = debug_setting
    factory.values["debug_logging"] = True

    def boom(*a, **k):
        raise RuntimeError("log failed")

    monkeypatch.setattr(xbmc, "log", boom)
    log.debug("x %s", 1)
    log.debug("bad format %s %s", 1)


def test_debug_is_safe_from_many_threads(lines, debug_setting):
    """Workers push the clock past the refresh interval while they log, so refreshes really overlap."""
    factory, clock = debug_setting
    factory.values["debug_logging"] = True
    factory.delay = 0.001                                           # a refresh takes a moment: other threads log meanwhile
    log.debug("warm up")                                            # the first read happens before the threads race
    del lines[:]
    errors = []
    workers, per_worker, bump_every = 4, 200, 50

    def worker():
        try:
            for i in range(per_worker):
                if i % bump_every == 0:
                    clock.now += log.DEBUG_CACHE_SECONDS + 1        # the cache expires: someone refreshes
                log.debug("t %d", i)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    bumps = workers * (per_worker // bump_every)
    assert errors == [] and len(lines) == workers * per_worker      # the value stays on through every refresh
    assert 2 <= factory.made <= 1 + bumps * workers                 # refreshed, but bounded by expiries times threads


def test_the_default_reader_asks_a_fresh_addon_for_the_setting(monkeypatch):
    factory = FakeAddonFactory({"debug_logging": True})
    monkeypatch.undo()                                             # the autouse fixture's fake reader is not wanted here
    monkeypatch.setattr(xbmcaddon, "Addon", factory)
    assert log._read_debug_setting() is True
    assert log._read_debug_setting() is True
    assert factory.made == 2


# --- missing media (renderer) ---------------------------------------------------------------------------------------------

def _layer(ltype, lid, **extra):
    base = {"id": lid, "type": ltype, "x": 0, "y": 0, "w": 600, "h": 200, "opacity": 1.0}
    base.update(extra)
    return base


class _Control:
    def __init__(self, spec, dx, dy):
        self.spec = spec

    def setImage(self, path):
        pass

    def setLabel(self, *a, **k):
        pass

    def setColorDiffuse(self, color):
        pass

    def setPosition(self, x, y):
        pass


class _Window:
    def __init__(self):
        self.controls = []

    def addControl(self, control):
        self.controls.append(control)

    def removeControl(self, control):
        self.controls.remove(control)


def test_renderer_skips_missing_media_and_logs(tmp_path, lines):
    media = Media(str(tmp_path))
    data = blobs.png()
    pic = media.save("a.png", io.BytesIO(data), len(data))
    art = media.save("b.png", io.BytesIO(data), len(data))
    pic_path, art_path = media.path_for(pic.id), media.path_for(art.id)
    layers = [
        _layer("time", "t", format="24h", show_seconds=False, size=150, color="#FFFFFF", align="left", style="regular"),
        _layer("image", "i", src=pic.id, fit="fit"),
        _layer("ascii", "a", src=art.id, text=""),
        _layer("text", "x", text="hello", size=45, color="#FFFFFF", align="left"),
    ]
    window = _Window()
    resolver = make_resolver(str(ROOT), check_exists=True, stored=media.path_for)
    renderer = LayerRenderer(window, resolver, control_factory=_Control)
    renderer.apply(layers)
    ctx = RenderContext(formats.ENGLISH, None, None)

    renderer.tick(T(2026, 11, 16, 6, 30), ctx)
    textures = [c.spec.texture for c in window.controls]
    assert pic_path in textures and art_path in textures
    full = len(window.controls)

    os.remove(pic_path)                                              # deleted after the config references them
    os.remove(art_path)
    for second in range(5):
        renderer.tick(T(2026, 11, 16, 6, 30, second), ctx)           # no exception, every tick
    textures = [c.spec.texture for c in window.controls]
    assert pic_path not in textures and art_path not in textures
    assert len(window.controls) == full - 2
    kinds = [c.spec.kind for c in window.controls]
    assert kinds.count("image") >= 4 and "label" in kinds            # the clock digits and the text still draw
    warnings = [m for level, m in lines if level == xbmc.LOGWARNING]
    assert len(warnings) == 2                                        # one line per missing id, not one per tick
    assert any(pic.id in m for m in warnings) and any(art.id in m for m in warnings)
    assert not [m for level, m in lines if level == xbmc.LOGERROR]

    Path(pic_path).write_bytes(data)                                 # it comes back: drawn again, no new line
    renderer.tick(T(2026, 11, 16, 6, 31), ctx)
    assert pic_path in [c.spec.texture for c in window.controls]
    assert len([m for level, m in lines if level == xbmc.LOGWARNING]) == 2
    os.remove(pic_path)                                              # and vanishes again: reported again
    renderer.tick(T(2026, 11, 16, 6, 32), ctx)
    assert len([m for level, m in lines if level == xbmc.LOGWARNING]) == 3


def test_a_missing_builtin_image_is_reported_once_and_skipped(tmp_path, lines):
    resolver = make_resolver(str(tmp_path), check_exists=True)
    assert resolver("builtin:nothing") is None
    assert resolver("builtin:nothing") is None
    assert len([m for level, m in lines if level == xbmc.LOGWARNING]) == 1


def test_a_failing_media_store_is_reported_once_per_outage(tmp_path, lines):
    state = {"fail": True}

    def stored(media_id):
        if state["fail"]:
            raise OSError("disk gone")
        return None

    resolver = make_resolver(str(tmp_path), stored=stored)
    for _ in range(5):
        assert resolver("a" * 32) is None
    assert len([m for level, m in lines if level == xbmc.LOGWARNING]) == 1


# --- alarm sound deleted between save and fire ------------------------------------------------------------------------------

DEFAULT_SOUND = "/s/default.wav"          # what the Rig's engine passes as the default path


@pytest.fixture
def sound_rig(tmp_path):
    sounds = Sounds(str(tmp_path / "data"), DEFAULT_SOUND)
    data = blobs.wav()
    blob = sounds.save("mine.wav", io.BytesIO(data), len(data))
    alarm = make_alarm(sound={"type": "custom", "id": blob["id"]})
    rig = Rig(alarms=[alarm])
    rig.engine = rig.new_engine(resolve_sound=sounds.resolve)
    return rig, sounds, blob["id"]


def _break(how, sounds, sound_id, monkeypatch):
    path = sounds.file_path(sound_id)
    if how == "file_missing":                        # the index still lists it
        os.remove(path)
    elif how == "index_missing":                     # the file is still there
        index = sounds._store._index_path()
        with open(index, "w") as handle:
            handle.write('{"blobs": []}')
        sounds._store._blobs = None                  # the owner's cached index is dropped, as at a service restart
        assert os.path.isfile(path)
    elif how == "zero_byte":
        open(path, "wb").close()
    elif how == "unreadable":                        # (root can read anything, so make the read fail)
        real_open = open

        def deny(file, *a, **k):
            if str(file) == path:
                raise PermissionError(13, "Permission denied")
            return real_open(file, *a, **k)

        monkeypatch.setattr(sounds_module, "open", deny, raising=False)
    else:
        raise AssertionError(how)


@pytest.mark.parametrize("how", ["file_missing", "index_missing", "unreadable", "zero_byte"])
def test_alarm_sound_file_deleted_between_save_and_fire(sound_rig, lines, monkeypatch, how):
    rig, sounds, sound_id = sound_rig
    _break(how, sounds, sound_id, monkeypatch)
    rig.ring()                                                      # the alarm still rings
    assert rig.state == "ringing"
    played = [c[1] for c in rig.k.calls if c[0] == "play_file"]
    assert played == [DEFAULT_SOUND]                                # the default, never the broken custom file
    warnings = [m for level, m in lines if level == xbmc.LOGWARNING]
    assert len(warnings) == 1 and sound_id in warnings[0] and "default" in warnings[0]
    assert not [m for level, m in lines if level == xbmc.LOGERROR]
    assert rig.ui.notifies == []                                    # not an error the user must be told about
    rig.snooze_and_refire()                                         # each re-ring asks again: still one warning
    assert rig.state == "ringing"
    assert len([m for level, m in lines if level == xbmc.LOGWARNING]) == 1
    assert [c[1] for c in rig.k.calls if c[0] == "play_file"] == [DEFAULT_SOUND] * 2


def test_a_healthy_custom_sound_is_played_without_a_warning(sound_rig, lines):
    rig, sounds, sound_id = sound_rig
    rig.ring()
    assert [c[1] for c in rig.k.calls if c[0] == "play_file"] == [sounds.file_path(sound_id)]
    assert not [m for level, m in lines if level == xbmc.LOGWARNING]


def test_a_sound_that_comes_back_is_used_again_and_a_new_loss_is_reported_again(tmp_path, lines):
    sounds = Sounds(str(tmp_path / "data"), DEFAULT_SOUND)
    data = blobs.wav()
    sound_id = sounds.save("mine.wav", io.BytesIO(data), len(data))["id"]
    path = sounds.file_path(sound_id)
    sound = {"type": "custom", "id": sound_id}
    os.remove(path)
    assert sounds.resolve(sound) == DEFAULT_SOUND and sounds.resolve(sound) == DEFAULT_SOUND
    Path(path).write_bytes(data)
    assert sounds.resolve(sound) == path
    os.remove(path)
    assert sounds.resolve(sound) == DEFAULT_SOUND
    assert len([m for level, m in lines if level == xbmc.LOGWARNING]) == 2


def test_a_resolver_that_raises_still_rings_with_the_default(lines):
    def boom(sound):
        raise RuntimeError("resolver broke")

    rig = Rig(alarms=[make_alarm(sound={"type": "custom", "id": "x" * 32})])
    rig.engine = rig.new_engine(resolve_sound=boom)
    rig.ring()
    assert [c[1] for c in rig.k.calls if c[0] == "play_file"] == [DEFAULT_SOUND]


def test_the_default_and_the_bundled_sound_never_warn(tmp_path, lines):
    sounds = Sounds(str(tmp_path / "data"), DEFAULT_SOUND)
    assert sounds.resolve({"type": "default"}) == DEFAULT_SOUND
    assert sounds.resolve(None) == DEFAULT_SOUND
    assert not [m for level, m in lines if level == xbmc.LOGWARNING]
