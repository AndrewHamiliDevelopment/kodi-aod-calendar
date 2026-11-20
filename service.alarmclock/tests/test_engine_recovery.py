"""Engine shutdown and the persisted ring state (final review R1 I1)."""
from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest

from resources.lib import log
from resources.lib.playback import PlaybackReasonError
from tests.helpers import make_alarm
from tests.test_engine import D, OTHER, VIDEO, MemoryStore, Rig, mock_playback


class RingStore(MemoryStore):
    """A tick store that also persists the ring record, like service.FileTickStore."""

    def __init__(self, value=None, ring=None):
        super().__init__(value)
        self.ring = ring
        self.ring_saves = []
        self.fail_load = False

    def load_ring(self):
        if self.fail_load:
            raise OSError("state.json is unreadable")
        return self.ring

    def save_ring(self, record):
        self.ring = record
        self.ring_saves.append(record)


RINGING_RECORD = {"state": "ringing", "alarm_id": "a1", "reason": "scheduled", "snooze_until": None,
                  "snoozes_used": 0, "volume": 50, "muted": False}


def snoozed_record(until="2026-11-16T06:39:00", **extra):
    record = dict(RINGING_RECORD, state="snoozed", snooze_until=until, snoozes_used=1)
    record.update(extra)
    return record


@pytest.fixture
def warnings(monkeypatch):
    lines = []
    monkeypatch.setattr(log, "warning", lambda msg, *args: lines.append(msg % args if args else msg))
    return lines


def alarm_sound_playing(k, path="/s/default.wav"):
    k.start_playing(dict(type="audio", file=path, position_s=0.0, paused=False, playlist_id=None,
                         playlist_position=None))


# --- shutdown ---------------------------------------------------------------------------

def test_shutdown_while_ringing_stops_the_sound_and_restores_volume_and_mute():
    r = Rig(store=RingStore(), volume=50, muted=True)
    r.ring()
    assert r.k.volume != 50 and r.k.muted is False  # the alarm overrode both
    r.engine.shutdown()
    assert r.state == "idle"
    assert r.k.volume == 50 and r.k.muted is True
    assert r.k.now_playing is None                  # the alarm sound is stopped and the media is not resumed
    assert r.ui.events[-1] == ("show_idle",)
    assert r.store.ring is None                     # a clean shutdown leaves nothing to recover
    assert r.done == []                             # an interrupted one-shot is not marked as done


def test_shutdown_ringing_uses_the_ring_s_reason_and_never_resumes_media():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.ring()
    r.engine.shutdown()
    assert pb.stop_alarm_sound.call_args.kwargs["reason"] == "scheduled"
    kwargs = pb.restore.call_args.kwargs
    assert kwargs["resume_media"] is False and kwargs["restore_volume"] and kwargs["restore_mute"]


def test_shutdown_while_snoozed_makes_no_player_call_and_keeps_the_record():
    r = Rig(store=RingStore())
    r.ring()
    assert r.engine.snooze()
    saved = dict(r.store.ring)
    calls = len(r.k.calls)
    r.engine.shutdown()
    assert r.state == "idle"
    assert len(r.k.calls) == calls
    assert r.ui.events[-1] == ("show_idle",)
    assert r.store.ring == saved and saved["state"] == "snoozed"  # the next start re-arms it


def test_shutdown_when_idle_does_nothing():
    r = Rig(store=RingStore())
    r.engine.shutdown()
    assert r.k.mutating_calls == [] and r.ui.events == [] and r.store.ring_saves == []


def test_shutdown_never_raises_when_the_playback_and_the_ui_fail():
    pb = mock_playback()
    pb.stop_alarm_sound.side_effect = RuntimeError("kodi gone")
    pb.restore.side_effect = RuntimeError("kodi gone")
    r = Rig(playback=pb)
    r.ui.fail.add("show_idle")
    r.ring()
    r.engine.shutdown()
    assert r.state == "idle"


def test_shutdown_survives_a_failing_config_read():
    r = Rig(store=RingStore())
    r.ring()
    real = r.engine._get_config
    r.engine._get_config = MagicMock(side_effect=RuntimeError("config gone"))
    r.engine.shutdown()
    r.engine._get_config = real            # status() reads the config too
    assert r.state == "idle" and r.k.volume == 50


def test_shutdown_does_not_hang_when_the_engine_lock_is_held_elsewhere(warnings):
    r = Rig(store=RingStore())
    r.ring()
    held, release = threading.Event(), threading.Event()

    def hold():
        with r.engine._lock:
            held.set()
            release.wait(5)

    worker = threading.Thread(target=hold, daemon=True)
    worker.start()
    assert held.wait(5)
    try:
        r.engine.shutdown(lock_timeout=0.01)
    finally:
        release.set()
        worker.join(5)
    assert r.state == "ringing"                     # it gave up instead of blocking
    assert any("busy" in line for line in warnings)


# --- the persisted record -----------------------------------------------------------------

def test_a_ring_persists_its_state_before_the_volume_is_touched():
    pb = mock_playback()
    seen = []
    store = RingStore()
    pb.take_over.side_effect = lambda **kw: seen.append(store.ring) or True
    r = Rig(playback=pb, store=store)        # the mock playback reads the neutral snapshot: volume 50, not muted
    r.ring()
    assert seen == [{"state": "ringing", "alarm_id": "a1", "reason": "scheduled", "snooze_until": None,
                     "snoozes_used": 0, "volume": 50, "muted": False}]


def test_the_record_follows_ring_snooze_re_ring_and_dismiss():
    r = Rig(store=RingStore(), volume=44, muted=True)
    r.ring()
    assert r.store.ring == {"state": "ringing", "alarm_id": "a1", "reason": "scheduled", "snooze_until": None,
                            "snoozes_used": 0, "volume": 44, "muted": True}
    assert r.engine.snooze()
    assert r.store.ring == {"state": "snoozed", "alarm_id": "a1", "reason": "scheduled",
                            "snooze_until": "2026-11-16T06:39:00", "snoozes_used": 1, "volume": 44, "muted": True}
    r.refire()
    assert r.store.ring["state"] == "ringing" and r.store.ring["snooze_until"] is None
    assert r.store.ring["snoozes_used"] == 1 and r.store.ring["volume"] == 44
    r.engine.dismiss()
    assert r.store.ring is None


def test_auto_stop_and_a_test_ring_clear_the_record_too():
    r = Rig(store=RingStore())
    r.ring()
    r.tick_at(7, 0, 1)                              # auto-stop after 30 minutes
    assert r.state == "idle" and r.store.ring is None
    assert r.engine.fire_test("a1")
    assert r.store.ring["reason"] == "test"
    r.engine.dismiss()
    assert r.store.ring is None


def test_an_unknown_pre_alarm_volume_is_recorded_as_null():
    pb = mock_playback()
    pb.snapshot.side_effect = RuntimeError("no player")
    r = Rig(playback=pb, store=RingStore())
    r.ring()
    assert r.store.ring["volume"] is None and r.store.ring["muted"] is None


def test_a_failing_save_never_breaks_the_ring():
    r = Rig(store=RingStore())
    r.store.save_ring = MagicMock(side_effect=OSError("disk full"))
    r.ring()
    assert r.state == "ringing"


def test_a_store_without_ring_support_still_works():
    r = Rig(store=MemoryStore())
    r.ring()
    r.engine.snooze()
    r.engine.shutdown()
    r.engine.recover()
    assert r.state == "idle"


# --- recovery of a ring that was interrupted ------------------------------------------------

def test_recovery_after_a_crash_mid_alarm_restores_volume_and_mute(warnings):
    r = Rig(store=RingStore(ring=dict(RINGING_RECORD, volume=35, muted=True)), volume=80, muted=False)
    alarm_sound_playing(r.k)
    r.engine.recover()
    assert r.k.volume == 35 and r.k.muted is True
    assert r.k.now_playing is None                  # the add-on's own alarm sound was stopped
    assert r.state == "idle" and r.store.ring is None
    assert len([w for w in warnings if "ringing" in w]) == 1


def test_recovery_leaves_foreign_playback_alone():
    r = Rig(store=RingStore(ring=dict(RINGING_RECORD, volume=35)), volume=80, muted=False)  # VIDEO plays
    r.engine.recover()
    assert r.k.now_playing["file"] == VIDEO["file"]
    assert not any(c[0] == "Player.Stop" for c in r.k.calls)
    assert r.k.volume == 35


def test_recovery_stops_the_custom_sound_of_the_alarm_too():
    store = RingStore(ring=dict(RINGING_RECORD))
    r = Rig(store=store, alarms=[make_alarm(sound={"type": "custom", "id": "x"})])
    alarm_sound_playing(r.k, "/s/custom.wav")
    r.engine.recover()
    assert r.k.now_playing is None


def test_recovery_uses_the_recovery_reason_and_never_take_over():
    pb = mock_playback()
    r = Rig(playback=pb, store=RingStore(ring=dict(RINGING_RECORD)))
    r.engine.recover()
    assert pb.stop_if_playing.call_args.kwargs["reason"] == "recovery"
    kwargs = pb.restore.call_args.kwargs
    assert kwargs["reason"] == "recovery" and kwargs["resume_media"] is False
    assert pb.take_over.call_count == 0


def test_recovery_respects_the_restore_settings():
    r = Rig(store=RingStore(ring=dict(RINGING_RECORD, volume=35, muted=True)), volume=80, muted=False,
            restore_volume=False, override_mute=False)
    r.engine.recover()
    assert r.k.volume == 80 and r.k.muted is False


def test_recovery_without_a_known_volume_changes_nothing():
    r = Rig(store=RingStore(ring=dict(RINGING_RECORD, volume=None, muted=None)), volume=80, muted=True)
    alarm_sound_playing(r.k)
    r.engine.recover()
    assert r.k.volume == 80 and r.k.muted is True and r.k.now_playing is None


def test_recovery_also_works_when_the_alarm_was_deleted():
    r = Rig(store=RingStore(ring=dict(RINGING_RECORD, alarm_id="gone", volume=35)), volume=80)
    alarm_sound_playing(r.k)
    r.engine.recover()
    assert r.k.volume == 35 and r.k.now_playing is None


def test_recovery_does_nothing_without_a_record():
    r = Rig(store=RingStore())
    r.engine.recover()
    assert r.k.mutating_calls == [] and r.store.ring_saves == []


def test_recovery_does_nothing_while_an_alarm_rings():
    r = Rig(store=RingStore())
    r.ring()
    r.store.ring = dict(RINGING_RECORD, volume=5)
    r.engine.recover()
    assert r.state == "ringing" and r.k.volume != 5


GARBAGE = [
    "ringing", 5, [], {}, {"state": "idle", "alarm_id": "a1", "reason": "scheduled", "snoozes_used": 0},
    dict(RINGING_RECORD, alarm_id=None), dict(RINGING_RECORD, alarm_id=""), dict(RINGING_RECORD, reason=3),
    dict(RINGING_RECORD, snoozes_used="1"), dict(RINGING_RECORD, snoozes_used=True),
    dict(RINGING_RECORD, snoozes_used=-1), dict(RINGING_RECORD, volume="loud"),
    dict(RINGING_RECORD, volume=101), dict(RINGING_RECORD, volume=-1), dict(RINGING_RECORD, volume=True),
    dict(RINGING_RECORD, muted="no"), snoozed_record(until=None), snoozed_record(until="tomorrow"),
    snoozed_record(until=5), snoozed_record(until="2026-11-16T06:39:00+02:00"),
    dict(RINGING_RECORD, reason="recovery"), dict(RINGING_RECORD, reason="manual"), dict(RINGING_RECORD, reason=""),
    snoozed_record(reason="recovery"),
]


@pytest.mark.parametrize("garbage", GARBAGE)
def test_a_garbage_record_is_ignored_and_cleared(garbage, warnings):
    r = Rig(store=RingStore(ring=garbage), volume=80, muted=True)
    r.engine.recover()
    assert r.state == "idle"
    assert r.k.mutating_calls == []                 # nothing is touched on the strength of a bad record
    assert r.store.ring is None
    assert r.ui.events == []


def test_an_unreadable_record_store_is_ignored(warnings):
    store = RingStore()
    store.fail_load = True
    r = Rig(store=store)
    r.engine.recover()
    assert r.state == "idle" and r.k.mutating_calls == []


# --- a snooze that survives the restart ----------------------------------------------------

def test_a_snoozed_record_re_arms_the_snooze_and_re_rings_on_time():
    r = Rig(store=RingStore(ring=snoozed_record()), start=D(6, 35), volume=40)
    r.engine.recover()
    assert r.state == "snoozed"
    assert r.engine.status()["next_fire"] == "2026-11-16T06:39:00"
    assert r.engine.status()["snoozes_used"] == 1 and r.engine.status()["alarm_id"] == "a1"
    assert r.ui.events == [("show_snoozed", D(6, 39))]   # the property is published, nothing rings
    assert r.k.mutating_calls == []
    assert r.store.ring["state"] == "snoozed"            # and survives another restart
    r.tick_at(6, 38, 59)
    assert r.state == "snoozed"
    r.tick_at(6, 39, 0)
    assert r.state == "ringing"
    assert any(c[0] == "play_file" for c in r.k.calls)
    assert r.store.ring["state"] == "ringing"


def test_a_recovered_snooze_keeps_its_counters_and_then_can_be_cancelled():
    r = Rig(store=RingStore(ring=snoozed_record(snoozes_used=2)), start=D(6, 35))
    r.engine.recover()
    assert r.engine.dismiss() is True
    assert r.state == "idle" and r.store.ring is None and r.k.mutating_calls == []


def test_a_recovered_snooze_that_is_a_little_late_still_rings_within_grace():
    r = Rig(store=RingStore(ring=snoozed_record()), start=D(6, 42))      # 3 minutes late, grace is 5
    r.engine.recover()
    assert r.state == "snoozed"
    r.tick_at(6, 42, 1)
    assert r.state == "ringing"


def test_a_recovered_snooze_past_grace_is_dropped_with_the_missed_alarm_notice():
    r = Rig(store=RingStore(ring=snoozed_record()), start=D(6, 50))
    r.engine.recover()
    assert r.state == "idle" and r.store.ring is None
    assert r.ui.notifies == ["Missed alarm: Weekday wake-up 06:39"]
    r.tick_at(6, 50, 1)
    assert r.state == "idle"


def test_a_recovered_snooze_of_a_deleted_alarm_is_dropped():
    r = Rig(store=RingStore(ring=snoozed_record(alarm_id="gone")), start=D(6, 35))
    r.engine.recover()
    assert r.state == "idle" and r.store.ring is None and r.ui.events == []


def test_a_recovered_snooze_implausibly_far_ahead_is_dropped(warnings):
    r = Rig(store=RingStore(ring=snoozed_record(until="2026-11-20T06:39:00")), start=D(6, 35))
    r.engine.recover()
    assert r.state == "idle" and r.store.ring is None


def test_a_recovered_snooze_ends_when_its_alarm_is_disabled_meanwhile():
    r = Rig(store=RingStore(ring=snoozed_record()), start=D(6, 35))
    r.engine.recover()
    r.cfg["alarms"][0]["enabled"] = False
    r.tick_at(6, 36, 0)
    assert r.state == "idle" and r.k.mutating_calls == []


# --- the playback gate -----------------------------------------------------------------------

def test_take_over_with_reason_recovery_is_refused():
    from resources.lib.playback import Playback, VolumeRamp
    from tests.fakes import FakeKodi
    k = FakeKodi(VIDEO)
    p = Playback(k)
    with pytest.raises(PlaybackReasonError):
        p.take_over(reason="recovery", sound_path="s.wav", fallback_path="d.wav",
                    ramp=VolumeRamp(20, 80, 60), override_mute=False)
    assert k.calls == []


def test_a_record_with_the_test_reason_is_accepted(warnings):
    r = Rig(store=RingStore(ring=dict(RINGING_RECORD, reason="test", volume=35, muted=True)), volume=80)
    alarm_sound_playing(r.k)
    r.engine.recover()
    assert r.k.volume == 35 and r.state == "idle"


# --- shutdown ordering, closing, pending alarms (final re-review M2 to M4) ----------------------------------

def test_shutdown_clears_the_ring_record_only_after_the_stop_and_the_restore():
    seen = []
    pb = mock_playback()
    r = Rig(playback=pb, store=RingStore())
    pb.stop_alarm_sound.side_effect = lambda **kw: seen.append(("stop", r.store.ring is not None))
    pb.restore.side_effect = lambda *a, **kw: seen.append(("restore", r.store.ring is not None))
    r.ring()
    assert r.store.ring is not None
    r.engine.shutdown()
    assert seen == [("stop", True), ("restore", True)]      # a kill in the middle still leaves the record for recovery
    assert r.store.ring is None


def test_fire_test_after_shutdown_refuses_without_playing():
    r = Rig(store=RingStore())
    r.engine.shutdown()
    calls = len(r.k.calls)
    assert r.engine.fire_test("a1") is False
    assert r.state == "idle" and len(r.k.calls) == calls and r.store.ring is None
    assert not r.ui.events_contain("show_ringing")


def test_ticks_after_shutdown_ring_nothing():
    r = Rig(store=RingStore())
    r.engine.shutdown()
    r.tick_at(6, 30, 0)                             # an alarm is due, but the engine is closed
    assert r.state == "idle" and r.k.mutating_calls == []
    assert not r.ui.events_contain("show_ringing")


def test_shutdown_while_ringing_does_not_let_a_following_tick_ring_again():
    r = Rig(alarms=[make_alarm(), make_alarm(id="b", label="Backup", time="06:35")], store=RingStore())
    r.ring()
    r.engine.shutdown()
    r.tick_at(6, 35, 0)
    assert r.state == "idle" and r.engine.fire_test("b") is False


def test_pending_alarms_are_named_in_one_notification_at_shutdown():
    r = Rig(alarms=[make_alarm(), make_alarm(id="b", label="Backup", time="06:35")], store=RingStore())
    r.ring()
    r.tick_at(6, 35, 0)                             # B is due behind the ringing A
    assert r.ui.notifies == []
    r.engine.shutdown()
    assert r.ui.notifies == ["Missed alarm: Backup 06:35"]


def test_several_pending_alarms_make_one_summary_and_a_deleted_one_is_left_out():
    alarms = [make_alarm(), make_alarm(id="b", label="B", time="06:31"), make_alarm(id="c", label="C", time="06:32"),
              make_alarm(id="d", label="D", time="06:33")]
    r = Rig(alarms=alarms, store=RingStore())
    r.ring()
    for minute in (31, 32, 33):
        r.tick_at(6, minute, 0)
    r.cfg["alarms"] = [a for a in r.cfg["alarms"] if a["id"] != "d"]
    r.engine.shutdown()
    assert r.ui.notifies == ["Missed 2 alarms"]


def test_shutdown_without_pending_alarms_sends_no_notification():
    r = Rig(store=RingStore())
    r.ring()
    r.engine.shutdown()
    assert r.ui.notifies == []
