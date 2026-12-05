"""Task 11: service.build wires ConfigStore, Sounds, AlarmEngine and Playback; poll() hot-reloads."""
from __future__ import annotations

import io
import json
import os
import types
from datetime import datetime

import pytest
import xbmc
import xbmcaddon
import xbmcvfs

import service
from tests import blobs
from resources.lib import config
from tests.fakes import FakeKodi
from tests.helpers import T, make_alarm, make_cfg

WAV = blobs.wav()
EVERY_DAY = [1, 2, 3, 4, 5, 6, 7]


class Clock:
    """A mutable clock; 2026-11-16 is a Monday."""

    def __init__(self, value: datetime = T(2026, 11, 16, 6, 0, 0)):
        self.value = value

    def __call__(self) -> datetime:
        return self.value

    def set(self, h: int, m: int, s: int = 0) -> None:
        self.value = self.value.replace(hour=h, minute=m, second=s)


def clock_at(h: int, m: int, s: int = 0) -> Clock:
    return Clock(T(2026, 11, 16, h, m, s))


class FakeUi:
    def __init__(self):
        self.calls = []

    def show_ringing(self, label, alarm_id):
        self.calls.append(("show_ringing", label, alarm_id))

    def show_snoozed(self, until):
        self.calls.append(("show_snoozed", until))

    def show_idle(self):
        self.calls.append(("show_idle",))

    def wake_screen(self):
        self.calls.append(("wake_screen",))

    def notify(self, message):
        self.calls.append(("notify", message))


def write_config(directory, alarms=None) -> None:
    """Write a valid config.json and bump its mtime so a reload always sees the change."""
    path = os.path.join(str(directory), "config.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(make_cfg(alarms), fh)
    stat = os.stat(path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


def build_with_alarm(tmp_path, now=None, kodi=None, ui=None, **alarm):
    """A built service whose config holds one alarm 'a1' (default 06:30, every day)."""
    alarm.setdefault("days", EVERY_DAY)
    write_config(tmp_path, [make_alarm(**alarm)])
    return service.build(str(tmp_path), kodi or FakeKodi(), now=now or clock_at(6, 0, 0),
                         ui=ui or FakeUi())


def ring(svc, clock, h=6, m=30):
    clock.set(h, m, 0)
    svc.poll()
    assert svc.engine.status()["state"] == "ringing"


@pytest.fixture
def logged(monkeypatch):
    lines = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: lines.append((level, msg)))
    return lines


# --- the brief's tests ------------------------------------------------------------------

def test_hand_edited_config_changes_next_alarm(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = service.build(str(tmp_path), FakeKodi(), now=clock, ui=FakeUi())
    assert svc.engine.next_alarm() is None
    write_config(tmp_path, alarms=[make_alarm(time="06:30")])
    svc.poll()
    assert svc.engine.next_alarm()[0] == "a1"


def test_corrupt_edit_keeps_old_alarm_firing(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock)
    (tmp_path / "config.json").write_text("{oops")
    clock.set(6, 30, 0)
    svc.poll()
    assert svc.engine.status()["state"] == "ringing"


def test_custom_sound_missing_at_fire_time_uses_default(tmp_path):
    clock, kodi = clock_at(6, 0, 0), FakeKodi()
    svc = build_with_alarm(tmp_path, now=clock, kodi=kodi, sound={"type": "custom", "id": "gone"})
    ring(svc, clock)
    assert kodi.now_playing["file"].endswith("default_alarm.wav")


def test_one_shot_is_disabled_in_config_after_dismiss(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock, one_shot_date="2026-11-16")
    ring(svc, clock)
    assert svc.engine.dismiss() is True
    assert svc.store.get()["alarms"][0]["enabled"] is False
    with open(tmp_path / "config.json") as fh:
        assert json.load(fh)["alarms"][0]["enabled"] is False


def test_last_tick_survives_service_restart(tmp_path):
    svc = build_with_alarm(tmp_path, now=clock_at(6, 0, 0))
    svc.poll()
    svc2 = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 32, 0), ui=FakeUi())
    svc2.poll()
    assert svc2.engine.status()["state"] == "ringing"


# --- build wiring -----------------------------------------------------------------------

def test_build_returns_services_with_all_parts(tmp_path):
    svc = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi())
    assert isinstance(svc.store, config.ConfigStore)
    assert svc.sounds.file_path("default") == service.DEFAULT_SOUND_PATH
    assert svc.engine.status()["state"] == "idle"
    assert svc.playback is not None


def test_build_writes_config_but_state_json_only_after_first_tick(tmp_path):
    svc = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi())
    assert (tmp_path / "config.json").exists()
    assert not (tmp_path / "state.json").exists()
    svc.poll()
    with open(tmp_path / "state.json") as fh:
        assert json.load(fh) == {"last_tick": "2026-11-16T06:00:00"}


def test_build_creates_a_missing_data_dir(tmp_path):
    target = tmp_path / "addon_data" / "service.alarmclock"
    service.build(str(target), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi())
    assert (target / "config.json").exists()


def test_build_passes_the_ui_to_the_engine(tmp_path):
    clock, ui = clock_at(6, 0, 0), FakeUi()
    svc = build_with_alarm(tmp_path, now=clock, ui=ui)
    ring(svc, clock)
    assert ("show_ringing", "Weekday wake-up", "a1") in ui.calls
    assert ("wake_screen",) in ui.calls


def test_build_defaults_to_kodi_ui(tmp_path):
    from resources.lib.kodi_ui import KodiUi
    svc = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0))
    assert isinstance(svc.engine._ui, KodiUi)


# --- hot reload -------------------------------------------------------------------------

def test_disabling_the_alarm_in_the_config_stops_the_ringing(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock)
    ring(svc, clock)
    write_config(tmp_path, [make_alarm(enabled=False)])
    svc.poll()
    assert svc.engine.status()["state"] == "idle"


def test_reload_is_logged(tmp_path, logged):
    svc = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi())
    write_config(tmp_path, [make_alarm()])
    svc.poll()
    assert (xbmc.LOGINFO, "[service.alarmclock] config reloaded: 1 alarms") in logged


def test_poll_keeps_ticking_when_reload_raises(tmp_path, monkeypatch, logged):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock)

    def boom():
        raise RuntimeError("reload exploded")

    monkeypatch.setattr(svc.store, "reload_if_changed", boom)
    ring(svc, clock)
    errors = [m for level, m in logged if level == xbmc.LOGERROR]
    assert any("reload exploded" in m for m in errors)


def test_poll_keeps_reloading_when_engine_tick_raises(tmp_path, monkeypatch, logged):
    svc = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi())

    def boom():
        raise RuntimeError("tick exploded")

    monkeypatch.setattr(svc.engine, "tick", boom)
    write_config(tmp_path, [make_alarm()])
    svc.poll()
    assert len(svc.store.get()["alarms"]) == 1
    errors = [m for level, m in logged if level == xbmc.LOGERROR]
    assert any("tick exploded" in m for m in errors)


# --- custom sounds ----------------------------------------------------------------------

def test_custom_sound_rings_the_stored_file_then_falls_back_after_delete(tmp_path):
    clock, kodi = clock_at(6, 0, 0), FakeKodi()
    svc = service.build(str(tmp_path), kodi, now=clock, ui=FakeUi())
    sound_id = svc.sounds.save("chime.wav", io.BytesIO(WAV), len(WAV))["id"]
    write_config(tmp_path, [make_alarm(days=EVERY_DAY, sound={"type": "custom", "id": sound_id})])
    svc.poll()
    ring(svc, clock)
    stored = svc.sounds.file_path(sound_id)
    assert stored is not None and kodi.now_playing["file"] == stored
    svc.engine.dismiss()
    svc.sounds.delete(sound_id)
    assert svc.engine.fire_test("a1") is True
    assert kodi.now_playing["file"].endswith("default_alarm.wav")


# --- one-shot persistence ---------------------------------------------------------------

def test_one_shot_disable_persists_across_a_new_build(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock, one_shot_date="2026-11-16")
    ring(svc, clock)
    svc.engine.dismiss()
    svc2 = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 40, 0), ui=FakeUi())
    assert svc2.store.get()["alarms"][0]["enabled"] is False
    assert svc2.engine.next_alarm() is None


def test_one_shot_done_failure_is_logged_not_raised(tmp_path, monkeypatch, logged):
    svc = build_with_alarm(tmp_path)

    def boom(mutator):
        raise OSError("disk full")

    monkeypatch.setattr(svc.store, "update", boom)
    svc.engine._on_one_shot_done("a1")  # the wired callback itself must swallow the failure
    errors = [m for level, m in logged if level == xbmc.LOGERROR]
    assert any("disk full" in m for m in errors)


# --- FileTickStore ----------------------------------------------------------------------

def test_tick_store_load_missing_file_is_none(tmp_path):
    assert service.FileTickStore(str(tmp_path / "state.json")).load() is None


@pytest.mark.parametrize("text", [
    "{not json", "", "[]", "null", "{}", '{"last_tick": 5}', '{"last_tick": null}',
    '{"last_tick": "yesterday"}', '{"last_tick": "2026-11-16T06:00:00+01:00"}',
])
def test_tick_store_load_bad_content_is_none(tmp_path, text):
    path = tmp_path / "state.json"
    path.write_text(text)
    assert service.FileTickStore(str(path)).load() is None


def test_tick_store_round_trips_a_naive_datetime(tmp_path):
    store = service.FileTickStore(str(tmp_path / "state.json"))
    when = T(2026, 11, 16, 6, 30, 15)
    store.save(when)
    loaded = store.load()
    assert loaded == when and loaded.tzinfo is None


def test_tick_store_save_failure_warns_and_does_not_raise(tmp_path, logged):
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    service.FileTickStore(str(blocker / "state.json")).save(T(2026, 11, 16, 6, 0))
    assert any(level == xbmc.LOGWARNING for level, _ in logged)


# --- run() ------------------------------------------------------------------------------

def patch_profile(monkeypatch, profile):
    class FakeAddon:
        def getAddonInfo(self, key):
            assert key == "profile"
            return "special://profile/addon_data/service.alarmclock/"

    monkeypatch.setattr(xbmcaddon, "Addon", FakeAddon)
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(profile))


def test_run_polls_every_wait_and_logs_stop(monkeypatch, tmp_path, logged):
    profile = tmp_path / "profile"
    patch_profile(monkeypatch, profile)
    polls = []
    spy = types.SimpleNamespace(engine=object(), poll=lambda: polls.append(1),
                                store=types.SimpleNamespace(get=lambda: {"alarms": [1, 2]}))
    built = []
    monkeypatch.setattr(service, "build", lambda data_dir, *a, **k: built.append(data_dir) or spy)
    waits = []
    monkeypatch.setattr(service.AlarmMonitor, "waitForAbort",
                        lambda self, timeout=0: waits.append(timeout) or len(waits) > 2,
                        raising=False)
    service.run()
    assert built == [str(profile)] and profile.is_dir()
    assert waits == [1, 1, 1]
    assert len(polls) == 2
    messages = [m for _, m in logged]
    assert "[service.alarmclock] service started with 2 alarms" in messages
    assert "[service.alarmclock] service stopped" in messages


def test_run_logs_startup_failure_and_reraises(monkeypatch, tmp_path, logged):
    patch_profile(monkeypatch, tmp_path / "profile")

    def boom(data_dir, *a, **k):
        raise RuntimeError("cannot start")

    monkeypatch.setattr(service, "build", boom)
    with pytest.raises(RuntimeError):
        service.run()
    assert any(level == xbmc.LOGERROR and "cannot start" in m for level, m in logged)
    assert (xbmc.LOGINFO, "[service.alarmclock] service stopped") in logged


# --- invalid config.json notices and last-good fallback (Task 11b) -----------------------------

STARTUP_LAST_GOOD = "config.json is invalid: using the last saved copy"
STARTUP_NO_ALARMS = "config.json is invalid: no alarms are active"
CHANGED_INVALID = "config.json changed but is invalid: keeping the last good settings"


def notices(ui):
    return [c[1] for c in ui.calls if c[0] == "notify"]


def write_text_config(directory, text) -> None:
    path = os.path.join(str(directory), "config.json")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    stat = os.stat(path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


def test_corrupt_boot_with_last_good_notifies_once_and_rings_the_saved_alarm(tmp_path):
    (tmp_path / "config.json.last_good").write_text(
        json.dumps(make_cfg([make_alarm(days=EVERY_DAY)])))
    (tmp_path / "config.json").write_text("{oops")
    clock, ui, kodi = clock_at(6, 0, 0), FakeUi(), FakeKodi()
    svc = service.build(str(tmp_path), kodi, now=clock, ui=ui)
    assert notices(ui) == [STARTUP_LAST_GOOD]
    ring(svc, clock)
    svc.poll()
    assert notices(ui) == [STARTUP_LAST_GOOD]
    assert kodi.now_playing["file"].endswith("default_alarm.wav")


def test_corrupt_boot_without_last_good_notifies_and_rings_nothing(tmp_path):
    (tmp_path / "config.json").write_text("{oops")
    clock, ui = clock_at(6, 0, 0), FakeUi()
    svc = service.build(str(tmp_path), FakeKodi(), now=clock, ui=ui)
    assert notices(ui) == [STARTUP_NO_ALARMS]
    clock.set(6, 30, 0)
    svc.poll()
    assert svc.engine.status()["state"] == "idle" and notices(ui) == [STARTUP_NO_ALARMS]


def test_valid_boot_does_not_notify(tmp_path):
    ui = FakeUi()
    build_with_alarm(tmp_path, ui=ui)
    assert notices(ui) == []


def test_typo_while_running_notifies_once_and_a_distinct_typo_notifies_again(tmp_path):
    ui = FakeUi()
    svc = build_with_alarm(tmp_path, ui=ui)
    write_text_config(tmp_path, "{oops")
    for _ in range(3):
        svc.poll()
    assert notices(ui) == [CHANGED_INVALID]
    write_text_config(tmp_path, "[]")
    for _ in range(3):
        svc.poll()
    assert notices(ui) == [CHANGED_INVALID, CHANGED_INVALID]


def test_fixing_the_file_resets_the_notice_memory(tmp_path):
    ui = FakeUi()
    svc = build_with_alarm(tmp_path, ui=ui)
    write_text_config(tmp_path, "{oops")
    svc.poll()
    write_config(tmp_path, [make_alarm(days=EVERY_DAY, time="07:00")])
    svc.poll()
    assert svc.store.last_error is None
    write_text_config(tmp_path, "{oops")
    svc.poll()
    assert notices(ui) == [CHANGED_INVALID, CHANGED_INVALID]


def test_the_same_error_as_at_startup_is_not_notified_again_by_poll(tmp_path):
    (tmp_path / "config.json").write_text("{oops")
    ui = FakeUi()
    svc = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=ui)
    svc.poll()
    svc.poll()
    assert notices(ui) == [STARTUP_NO_ALARMS]


def test_failing_notify_never_raises_out_of_build_or_poll(tmp_path):
    class BrokenUi(FakeUi):
        def notify(self, message):
            raise RuntimeError("ui gone")

    (tmp_path / "config.json").write_text("{oops")
    clock, ui = clock_at(6, 0, 0), BrokenUi()
    svc = service.build(str(tmp_path), FakeKodi(), now=clock, ui=ui)
    write_text_config(tmp_path, "[]")
    svc.poll()
    svc.poll()
    assert svc.engine.status()["state"] == "idle"


# --- the ring record in state.json (engine shutdown / recovery, final review R1 I1) -------------------------

RING_RECORD = {"state": "ringing", "alarm_id": "a1", "reason": "scheduled", "snooze_until": None,
               "snoozes_used": 0, "volume": 35, "muted": True}


def read_state(tmp_path):
    with open(tmp_path / "state.json") as fh:
        return json.load(fh)


def test_tick_store_keeps_the_ring_record_across_a_tick_write(tmp_path):
    store = service.FileTickStore(str(tmp_path / "state.json"))
    store.save(T(2026, 11, 16, 6, 0))
    store.save_ring(RING_RECORD)
    store.save(T(2026, 11, 16, 6, 1))
    assert read_state(tmp_path) == {"last_tick": "2026-11-16T06:01:00", "ring": RING_RECORD}
    assert store.load() == T(2026, 11, 16, 6, 1) and store.load_ring() == RING_RECORD
    store.save_ring(None)
    assert read_state(tmp_path) == {"last_tick": "2026-11-16T06:01:00"} and store.load_ring() is None


def test_tick_store_first_write_keeps_what_the_file_already_holds(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"last_tick": "2026-11-16T05:00:00", "ring": RING_RECORD}))
    store = service.FileTickStore(str(path))
    store.save(T(2026, 11, 16, 6, 0))
    assert read_state(tmp_path)["ring"] == RING_RECORD
    other = service.FileTickStore(str(path))
    other.save_ring(None)
    assert read_state(tmp_path) == {"last_tick": "2026-11-16T06:00:00"}


def test_tick_store_ring_only_state_loads_without_a_last_tick(tmp_path):
    store = service.FileTickStore(str(tmp_path / "state.json"))
    store.save_ring(RING_RECORD)
    assert store.load() is None and store.load_ring() == RING_RECORD


@pytest.mark.parametrize("text", ["{not json", "", "[]", "{}", '{"ring": 5}', '{"ring": null}', '{"ring": []}'])
def test_tick_store_load_ring_is_tolerant(tmp_path, text):
    path = tmp_path / "state.json"
    path.write_text(text)
    assert service.FileTickStore(str(path)).load_ring() is None


def test_tick_store_save_ring_failure_warns_and_does_not_raise(tmp_path, logged):
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    service.FileTickStore(str(blocker / "state.json")).save_ring(RING_RECORD)
    assert any(level == xbmc.LOGWARNING for level, _ in logged)


def test_a_ring_is_persisted_and_the_minute_tick_write_keeps_it(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock)
    ring(svc, clock)
    assert read_state(tmp_path)["ring"]["state"] == "ringing"
    clock.set(6, 31, 5)
    svc.poll()
    state = read_state(tmp_path)
    assert state["last_tick"] == "2026-11-16T06:31:05" and state["ring"]["alarm_id"] == "a1"
    svc.engine.dismiss()
    assert "ring" not in read_state(tmp_path)


def test_a_crash_mid_alarm_is_undone_at_the_next_start(tmp_path):
    clock, kodi = clock_at(6, 0, 0), FakeKodi(volume=35, muted=True)
    svc = build_with_alarm(tmp_path, now=clock, kodi=kodi)
    ring(svc, clock)
    assert kodi.volume != 35                         # the alarm is loud ... and then the service dies
    kodi2 = FakeKodi(volume=kodi.volume, muted=kodi.muted)
    kodi2.start_playing(dict(type="audio", file=service.DEFAULT_SOUND_PATH, position_s=2.0, paused=False,
                             playlist_id=None, playlist_position=None))
    clock.set(6, 31, 0)
    svc2 = service.build(str(tmp_path), kodi2, now=clock, ui=FakeUi())
    svc2.engine.recover()
    assert kodi2.volume == 35 and kodi2.muted is True and kodi2.now_playing is None
    assert svc2.engine.status()["state"] == "idle"
    assert "ring" not in read_state(tmp_path)


def test_a_snooze_survives_a_restart_and_rings_on_time(tmp_path):
    clock = clock_at(6, 0, 0)
    svc = build_with_alarm(tmp_path, now=clock)
    ring(svc, clock)
    assert svc.engine.snooze()
    clock.set(6, 33, 0)
    ui2 = FakeUi()
    svc2 = service.build(str(tmp_path), FakeKodi(), now=clock, ui=ui2)
    svc2.engine.recover()
    assert svc2.engine.status()["state"] == "snoozed"
    assert ("show_snoozed", T(2026, 11, 16, 6, 39, 0)) in ui2.calls
    clock.set(6, 39, 0)
    svc2.poll()
    assert svc2.engine.status()["state"] == "ringing"


def test_build_gives_the_engine_the_steady_clock_unless_the_wall_clock_is_injected(tmp_path):
    import time
    real = service.build(str(tmp_path), FakeKodi(), ui=FakeUi())
    assert real.engine._mono is time.monotonic
    injected = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi())
    assert injected.engine._mono is None
    steady = lambda: 5.0  # noqa: E731
    explicit = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0, 0), ui=FakeUi(), mono=steady)
    assert explicit.engine._mono is steady


# --- the migrated config is written at start -----------------------------------------------------------------

def test_build_writes_a_version_1_config_back_as_the_current_version(tmp_path):
    path = tmp_path / "config.json"
    cfg = make_cfg([make_alarm(time="06:01", days=[1, 2, 3, 4, 5, 6, 7])])
    cfg["version"] = 1
    path.write_text(json.dumps(cfg))
    services = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0), ui=FakeUi())
    assert services.store.get()["version"] == config.CURRENT_VERSION
    assert json.loads(path.read_text())["version"] == config.CURRENT_VERSION                  # on disk too, before any save
    assert json.loads((tmp_path / "config.json.last_good").read_text())["version"] == config.CURRENT_VERSION
    assert len(json.loads(path.read_text())["alarms"]) == 1


def test_build_leaves_an_invalid_config_file_untouched(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"version": 1, "alarms": [{"time": "25:99"}]}')
    service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 0), ui=FakeUi())
    assert path.read_text() == '{"version": 1, "alarms": [{"time": "25:99"}]}'
