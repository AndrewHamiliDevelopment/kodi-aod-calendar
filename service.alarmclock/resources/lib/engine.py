"""Alarm lifecycle: idle -> ringing -> snoozed -> ringing ... -> idle (SPEC section 6).

The engine decides when an alarm rings, snoozes, auto-stops or is cancelled, and drives the
playback module and a UiPort accordingly. It never touches Kodi directly and one RLock guards
every public method, because snooze and dismiss arrive from other threads. `dismiss()` ends a ringing alarm and
also cancels a snoozed one (no player call: playback was restored when it snoozed); `snooze()` needs a ringing alarm.
"""
from __future__ import annotations

import dataclasses
import threading
import traceback
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Set, Tuple

try:  # typing.Protocol exists from Python 3.8
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore

from resources.lib import log, scheduler
from resources.lib.config import MAX_GRACE_MINUTES
from resources.lib.playback import Playback, Snapshot, VolumeRamp

IDLE, RINGING, SNOOZED = "idle", "ringing", "snoozed"
NEUTRAL_SNAPSHOT = Snapshot(None, None, 0.0, False, None, None, 0, False)
SAFE_RAMP = VolumeRamp(20, 80, 60)  # used when an alarm's volume settings are unusable
MAX_CATCH_UP = timedelta(days=7)  # how far back a persisted last tick may reach
FIRED_KEEP = timedelta(days=1)  # how long a fired (alarm_id, fire_at) is remembered


class UiPort(Protocol):
    def show_ringing(self, label: str, alarm_id: str) -> None: ...

    def show_snoozed(self, until: datetime) -> None:
        """Clear the ringing state and publish the snooze time."""

    def show_idle(self) -> None: ...

    def wake_screen(self) -> None: ...

    def notify(self, message: str) -> None: ...


class LastTickStore(Protocol):
    def load(self) -> datetime | None: ...

    def save(self, when: datetime) -> None: ...


class AlarmEngine:
    def __init__(self, get_config: Callable[[], dict], playback: Playback, ui: UiPort,
                 resolve_sound: Callable[[dict], str], default_sound_path: str,
                 last_tick_store: LastTickStore, on_one_shot_done: Callable[[str], None],
                 now: Callable[[], datetime] = datetime.now):
        self._get_config = get_config
        self._playback = playback
        self._ui = ui
        self._resolve_sound = resolve_sound
        self._default_sound_path = default_sound_path
        self._store = last_tick_store
        self._on_one_shot_done = on_one_shot_done
        self._now = now
        self._lock = threading.RLock()
        self._fired: Set[Tuple[str, datetime]] = set()
        self._reset_ring()
        current = now()
        stored = last_tick_store.load()
        if stored is None or stored > current:
            self._last_check = current
        else:
            self._last_check = max(stored, current - MAX_CATCH_UP)
        self._last_saved_minute: Optional[datetime] = None

    def _reset_ring(self) -> None:
        self._state = IDLE
        self._alarm_id: Optional[str] = None
        self._reason = "scheduled"
        self._snap: Optional[Snapshot] = None
        self._volume_known = True  # False when the pre-alarm volume/mute could not be read
        self._snoozes_used = 0
        self._ring_started: Optional[datetime] = None
        self._snooze_until: Optional[datetime] = None

    # --- public API -----------------------------------------------------------------

    def tick(self) -> None:
        """Once per second. Never raises, so the service loop survives any bug here."""
        with self._lock:
            try:
                self._tick()
            except Exception:
                log.error("alarm engine tick failed: %s", traceback.format_exc())

    def fire_test(self, alarm_id: str) -> bool:
        with self._lock:
            cfg = self._get_config()
            alarm = _find(cfg, alarm_id)
            if alarm is None or self._state != IDLE:
                return False
            self._begin_ring(cfg, alarm, "test")
            return True

    def snooze(self) -> bool:
        with self._lock:
            if self._state != RINGING:
                return False
            cfg = self._get_config()
            alarm = _find(cfg, self._alarm_id)
            if alarm is None or self._snoozes_used >= alarm["max_snoozes"]:
                self._end_ring(cfg, alarm)
                return True
            try:
                until = self._now() + timedelta(minutes=alarm["snooze_minutes"])
            except (OverflowError, TypeError, ValueError):
                # an absurd snooze length (only a hand-edited or pre-validation config can have one): never leave
                # the alarm ringing in silence half way through a snooze, end it like a dismiss
                log.error("snooze time of %s is unusable (%r), dismissing instead", alarm["id"], alarm["snooze_minutes"])
                self._end_ring(cfg, alarm)
                return True
            reason, flags = self._reason, cfg["playback"]
            self._safe(self._playback.stop_alarm_sound, reason=reason)
            self._safe(self._playback.restore, self._snap, reason=reason, resume_media=False,
                       restore_volume=flags["restore_volume"] and self._volume_known,
                       restore_mute=flags["override_mute"] and self._volume_known)
            self._snoozes_used += 1
            self._state, self._snooze_until = SNOOZED, until
            self._ui_call("show_snoozed", until)
            return True

    def dismiss(self) -> bool:
        """End the active alarm: a ringing one is stopped and the player restored; a snoozed one is cancelled (its sound
        was stopped and the volume restored when it snoozed, so no player call is made). False only when idle."""
        with self._lock:
            if self._state == IDLE:
                return False
            cfg = self._get_config()
            self._end_ring(cfg, _find(cfg, self._alarm_id))
            return True

    def status(self) -> Dict[str, object]:
        with self._lock:
            if self._state == SNOOZED and self._snooze_until is not None:
                next_fire: Optional[datetime] = self._snooze_until
            else:
                upcoming = scheduler.next_alarm(self._get_config()["alarms"], self._now())
                next_fire = upcoming[1] if upcoming else None
            return {"state": self._state, "alarm_id": self._alarm_id,
                    "snoozes_used": self._snoozes_used,
                    "next_fire": next_fire.isoformat() if next_fire else None}

    def next_alarm(self) -> Optional[Tuple[str, datetime]]:
        with self._lock:
            return scheduler.next_alarm(self._get_config()["alarms"], self._now())

    # --- tick -----------------------------------------------------------------------

    def _tick(self) -> None:
        now = self._now()
        cfg = self._get_config()
        # each phase is independent: one failing must not skip the others
        self._safe(self._playback.tick)
        self._safe(self._save_last_tick, now)
        self._safe(self._check_active, cfg, now)
        self._safe(self._check_scheduled, cfg, now)

    def _save_last_tick(self, now: datetime) -> None:
        minute = now.replace(second=0, microsecond=0)
        if minute != self._last_saved_minute:
            self._last_saved_minute = minute
            self._safe(self._store.save, now)

    def _check_active(self, cfg: dict, now: datetime) -> None:
        """End or re-ring the current alarm: deleted/disabled, auto-stop, snooze elapsed."""
        if self._state == IDLE:
            return
        alarm = _find(cfg, self._alarm_id)
        gone = alarm is None or (not alarm["enabled"] and self._reason == "scheduled")
        if gone:
            self._end_ring(cfg, alarm)
        elif self._state == SNOOZED:
            if now >= self._snooze_until:
                self._re_ring(cfg, alarm)
        else:
            try:
                expired = now >= self._ring_started + timedelta(minutes=alarm["auto_stop_minutes"])
            except (OverflowError, TypeError, ValueError):
                log.error("auto-stop time of %s is unusable (%r), ending the alarm", alarm["id"], alarm["auto_stop_minutes"])
                expired = True
            if expired:
                self._end_ring(cfg, alarm)

    def _check_scheduled(self, cfg: dict, now: datetime) -> None:
        grace = cfg["playback"]["grace_minutes"]
        if isinstance(grace, int) and not isinstance(grace, bool):
            grace = min(grace, MAX_GRACE_MINUTES)  # a huge grace would overflow timedelta and silence every alarm
        to_fire, skipped = scheduler.due_fires(cfg["alarms"], self._last_check, now, grace)
        self._last_check = now  # even if the clock stepped back: the fired set dedupes
        to_fire, skipped = self._unfired(to_fire), self._unfired(skipped)
        self._fired = {k for k in self._fired if k[1] >= now - FIRED_KEEP}
        for index, fire in enumerate(to_fire):
            self._safe(self._handle_due, cfg, fire, index == 0)
        for fire in skipped:
            self._fired.add((fire.alarm_id, fire.fire_at))
        if skipped:
            self._safe(self._notify_missed, cfg, skipped)

    def _handle_due(self, cfg: dict, fire: scheduler.Fire, first: bool) -> None:
        key = (fire.alarm_id, fire.fire_at)
        if first and self._state == IDLE:
            try:
                self._begin_ring(cfg, _find(cfg, fire.alarm_id), "scheduled")
            finally:
                if self._state != IDLE:  # only an occurrence that really began counts as fired
                    self._fired.add(key)
        else:
            self._fired.add(key)
            log.info("ignoring alarm %s due at %s: another alarm is active or was first",
                     fire.alarm_id, fire.fire_at.isoformat())

    def _unfired(self, fires: List[scheduler.Fire]) -> List[scheduler.Fire]:
        return [f for f in fires if (f.alarm_id, f.fire_at) not in self._fired]

    def _notify_missed(self, cfg: dict, skipped: List[scheduler.Fire]) -> None:
        if len(skipped) == 1:
            alarm = _find(cfg, skipped[0].alarm_id)
            label = alarm["label"] if alarm else skipped[0].alarm_id
            message = "Missed alarm: %s %s" % (label, skipped[0].fire_at.strftime("%H:%M"))
        else:
            message = "Missed %d alarms" % len(skipped)
        log.info(message)
        self._ui_call("notify", message)

    # --- ring lifecycle -------------------------------------------------------------

    def _begin_ring(self, cfg: dict, alarm: dict, reason: str) -> None:
        try:
            snap, known = self._playback.snapshot(), True
        except Exception:
            # an alarm clock rings even if it cannot read the player; the old volume is unknown
            log.error("snapshot failed, ringing anyway: %s", traceback.format_exc())
            snap, known = NEUTRAL_SNAPSHOT, False
        self._reset_ring()
        self._state, self._alarm_id, self._reason, self._snap = RINGING, alarm["id"], reason, snap
        self._volume_known = known
        self._start_sound(cfg, alarm)

    def _re_ring(self, cfg: dict, alarm: dict) -> None:
        try:
            fresh: Optional[Snapshot] = self._playback.snapshot()
        except Exception:
            log.error("re-ring snapshot failed, keeping the previous one: %s",
                      traceback.format_exc())
            fresh = None
        if fresh is not None and fresh.has_media:
            self._snap = fresh
        elif fresh is not None:  # keep the media to resume at dismiss, track the volume now
            self._snap = dataclasses.replace(self._snap, volume=fresh.volume, muted=fresh.muted)
        self._state, self._snooze_until = RINGING, None
        self._start_sound(cfg, alarm)

    def _start_sound(self, cfg: dict, alarm: dict) -> None:
        self._ring_started = self._now()
        self._ui_call("show_ringing", alarm["label"], alarm["id"])
        self._ui_call("wake_screen")
        try:
            sound = alarm.get("sound")
            sound_path = self._resolve_sound(sound) if sound is not None else self._default_sound_path
        except Exception:
            log.error("cannot resolve the sound of %s, using the default: %s", alarm["id"],
                      traceback.format_exc())
            sound_path = self._default_sound_path
        try:
            volume = alarm["volume"]
            ramp = VolumeRamp(volume["start"], volume["end"], volume["ramp_seconds"])
        except Exception:
            log.error("unusable volume settings for %s, using a default ramp: %s", alarm["id"],
                      traceback.format_exc())
            ramp = SAFE_RAMP
        try:
            started = self._playback.take_over(
                reason=self._reason, sound_path=sound_path,
                fallback_path=self._default_sound_path, ramp=ramp,
                override_mute=cfg["playback"]["override_mute"])
        except Exception:
            log.error("take_over failed: %s", traceback.format_exc())
            started = False
        if not started:
            log.error("alarm sound failed to start for %s", alarm["id"])
            self._ui_call("notify", "Alarm sound failed to start")

    def _end_ring(self, cfg: dict, alarm: Optional[dict]) -> None:
        """Dismiss, auto-stop or cancel: stop the sound, restore, go idle.

        A snoozed alarm already stopped its sound and restored volume and mute, and the user
        may have started other media since, so cancelling it makes no playback call at all.
        """
        reason, snap, flags = self._reason, self._snap, cfg["playback"]
        scheduled = reason == "scheduled"
        alarm_id, snoozed, known = self._alarm_id, self._state == SNOOZED, self._volume_known
        self._reset_ring()
        if not snoozed:
            self._safe(self._playback.stop_alarm_sound, reason=reason)
            self._safe(self._playback.restore, snap, reason=reason,
                       resume_media=flags["resume_after_alarm"],
                       restore_volume=flags["restore_volume"] and known,
                       restore_mute=flags["override_mute"] and known)
        self._ui_call("show_idle")
        if scheduled and alarm is not None and alarm.get("one_shot_date"):
            self._safe(self._on_one_shot_done, alarm_id)

    # --- helpers --------------------------------------------------------------------

    def _ui_call(self, name: str, *args) -> None:
        self._safe(getattr(self._ui, name), *args)

    @staticmethod
    def _safe(func: Callable, *args, **kwargs) -> None:
        """Call something outside the engine; a failure is logged and never leaves state half-done."""
        try:
            func(*args, **kwargs)
        except Exception:
            log.error("%s failed: %s", getattr(func, "__name__", func), traceback.format_exc())


def _find(cfg: dict, alarm_id: Optional[str]) -> Optional[dict]:
    for alarm in cfg["alarms"]:
        if alarm["id"] == alarm_id:
            return alarm
    return None
