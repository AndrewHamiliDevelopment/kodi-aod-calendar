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
from resources.lib.config import MAX_GRACE_MINUTES, MAX_SNOOZE_MINUTES
from resources.lib.playback import RECOVERY_REASON, Playback, Snapshot, VolumeRamp

IDLE, RINGING, SNOOZED = "idle", "ringing", "snoozed"
NEUTRAL_SNAPSHOT = Snapshot(None, None, 0.0, False, None, None, 0, False)
SAFE_RAMP = VolumeRamp(20, 80, 60)  # used when an alarm's volume settings are unusable
MAX_CATCH_UP = timedelta(days=7)  # how far back a persisted last tick may reach
FIRED_KEEP = timedelta(days=1)  # how long a fired (alarm_id, fire_at) is remembered
_EPOCH = datetime(2000, 1, 1)  # origin of the wall-derived stand-in for a monotonic clock
_FLAG_KEYS = ("restore_volume", "override_mute", "resume_after_alarm")
_CURRENT = object()  # `_save_ring` default: persist the current ring state
SHUTDOWN_LOCK_SECONDS = 3.0  # longest `shutdown()` waits for the engine lock before it gives up


class UiPort(Protocol):
    def show_ringing(self, label: str, alarm_id: str) -> None: ...

    def show_snoozed(self, until: datetime) -> None:
        """Clear the ringing state and publish the snooze time."""

    def show_idle(self) -> None: ...

    def wake_screen(self) -> None: ...

    def notify(self, message: str) -> None: ...


class LastTickStore(Protocol):
    """The last-tick time, and optionally the persisted ring state.

    A store that has no `load_ring` / `save_ring` simply does not persist the ring state (the engine checks for them).
    `save_ring(record)` takes the dict described at `AlarmEngine._ring_record`, or None to clear it; `load_ring()`
    returns whatever was stored (the engine validates it).
    """

    def load(self) -> datetime | None: ...

    def save(self, when: datetime) -> None: ...


class AlarmEngine:
    """The alarm lifecycle. Deadlines are kept on two clocks: the wall clock (what the user sees) and a steady clock
    (`mono`).

    A SNOOZE is due when EITHER says so: a wall clock stepped back (DST fall-back, an NTP correction) cannot stretch
    it, because the steady clock still fires on time; a steady clock that stood still (the device was suspended:
    `time.monotonic` does not count that time on Linux) or a wall clock stepped forward cannot make it late, because the
    wall deadline fires at once. Ringing early is the safe direction.

    AUTO-STOP is decided on the steady clock ONLY: silencing an alarm early is the unsafe direction, so a wall clock
    that steps forward (NTP +40 minutes, DST spring-forward) must not end a ring. A suspend leaves the stop late (the
    alarm stays audible). Without an injected steady clock the steady clock is derived from the wall clock (tests)."""

    def __init__(self, get_config: Callable[[], dict], playback: Playback, ui: UiPort,
                 resolve_sound: Callable[[dict], str], default_sound_path: str,
                 last_tick_store: LastTickStore, on_one_shot_done: Callable[[str], None],
                 now: Callable[[], datetime] = datetime.now,
                 mono: Optional[Callable[[], float]] = None):
        self._get_config = get_config
        self._playback = playback
        self._ui = ui
        self._resolve_sound = resolve_sound
        self._default_sound_path = default_sound_path
        self._store = last_tick_store
        self._on_one_shot_done = on_one_shot_done
        self._now = now
        self._mono = mono  # seconds, steady: snooze and auto-stop run on it; None derives it from `now` (tests)
        self._lock = threading.RLock()
        self._fired: Set[Tuple[str, datetime]] = set()
        self._pending: List[scheduler.Fire] = []  # due while another alarm was active, to ring when it ends
        self._closed = False  # set when `shutdown()` starts: no new ring, test ring or tick after that
        self._idle_since: datetime = now()  # when the engine last returned to idle: pending grace counts from here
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
        self._ring_started: Optional[datetime] = None  # wall time the sound took over
        self._ring_started_mono: Optional[float] = None
        self._snooze_until: Optional[datetime] = None  # wall time, as shown to the user
        self._snooze_due_mono: Optional[float] = None  # the same moment on the steady clock: what actually decides
        self._flags: Optional[dict] = None  # restore flags as they were when the sound took over

    def _mono_now(self) -> float:
        if self._mono is not None:
            return self._mono()
        return (self._now() - _EPOCH).total_seconds()

    # --- public API -----------------------------------------------------------------

    def tick(self) -> None:
        """Once per second. Never raises, so the service loop survives any bug here."""
        with self._lock:
            if self._closed:
                return
            try:
                self._tick()
            except Exception:
                log.error("alarm engine tick failed: %s", traceback.format_exc())

    def fire_test(self, alarm_id: str) -> bool:
        with self._lock:
            if self._closed:
                return False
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
                span = timedelta(minutes=alarm["snooze_minutes"])
                until = self._now() + span
            except (OverflowError, TypeError, ValueError):
                # an absurd snooze length (only a hand-edited or pre-validation config can have one): never leave
                # the alarm ringing in silence half way through a snooze, end it like a dismiss
                log.error("snooze time of %s is unusable (%r), dismissing instead", alarm["id"], alarm["snooze_minutes"])
                self._end_ring(cfg, alarm)
                return True
            reason, flags = self._reason, self._restore_flags(cfg)
            self._safe(self._playback.stop_alarm_sound, reason=reason)
            self._safe(self._playback.restore, self._snap, reason=reason, resume_media=False,
                       restore_volume=flags["restore_volume"] and self._volume_known,
                       restore_mute=flags["override_mute"] and self._volume_known)
            self._snoozes_used += 1
            self._state, self._snooze_until = SNOOZED, until
            self._snooze_due_mono = self._mono_now() + span.total_seconds()
            self._save_ring()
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

    def shutdown(self, lock_timeout: float = SHUTDOWN_LOCK_SECONDS) -> None:
        """The service is stopping (Kodi quits, the add-on is disabled): do not leave the alarm sound playing or the
        volume at the alarm's level. A ringing alarm is stopped and volume and mute restored (the media is not
        resumed), then the UI goes idle; a snoozed one only goes idle and keeps its persisted record, so the next start
        re-arms it. Alarms still queued behind the active one are named in one missed-alarm notification. From the
        first line on the engine refuses new rings, test rings and ticks (the web server stays up for a moment longer).
        Never raises, and waits at most `lock_timeout` for the engine lock so it cannot hang the stop."""
        self._closed = True
        try:
            if not self._lock.acquire(timeout=lock_timeout):
                log.warning("alarm engine shutdown skipped: the engine is busy")
                return
            try:
                self._shutdown()
            finally:
                self._lock.release()
        except Exception:
            log.error("alarm engine shutdown failed: %s", traceback.format_exc())

    def _shutdown(self) -> None:
        pending, self._pending = self._pending, []
        if pending:
            try:
                cfg = self._get_config()
                waiting = [f for f in pending if (_find(cfg, f.alarm_id) or {}).get("enabled")]
                if waiting:
                    self._safe(self._notify_missed, cfg, sorted(waiting, key=lambda f: (f.fire_at, f.alarm_id)))
            except Exception:
                log.error("cannot report the pending alarms at shutdown: %s", traceback.format_exc())
        if self._state == IDLE:
            return
        ringing = self._state == RINGING
        reason, snap, known = self._reason, self._snap, self._volume_known
        flags = self._flags
        if flags is None:
            try:
                flags = _capture_flags(self._get_config())
            except Exception:
                flags = {"restore_volume": True, "override_mute": True}
        log.info("service stopping while an alarm is %s", self._state)
        self._reset_ring()
        if ringing:
            self._safe(self._playback.stop_alarm_sound, reason=reason)
            self._safe(self._playback.restore, snap, reason=reason, resume_media=False,
                       restore_volume=bool(flags.get("restore_volume")) and known,
                       restore_mute=bool(flags.get("override_mute")) and known)
            self._save_ring()  # cleared only now: a Kodi kill in the middle of the restore is still recovered at the next start
        self._ui_call("show_idle")

    def recover(self) -> None:
        """At service start: undo what a previous run left behind (read from the persisted ring record).

        A record in state "ringing" means the service died mid-alarm: the leftover alarm sound is stopped, but only
        if the active player plays the add-on's own alarm sound, and the volume and mute from before the alarm are put
        back (reason "recovery", which the playback module accepts for restore and stop only). A "snoozed" record
        whose deadline is still within the grace window re-arms the snooze; a later one is dropped with the usual
        missed-alarm notification. A missing or garbage record does nothing. Never raises."""
        with self._lock:
            try:
                self._recover()
            except Exception:
                log.error("alarm recovery failed: %s", traceback.format_exc())

    def _recover(self) -> None:
        load = getattr(self._store, "load_ring", None)
        if self._state != IDLE or load is None:
            return
        try:
            raw = load()
        except Exception:
            log.warning("cannot read the persisted alarm state: %s", traceback.format_exc())
            return
        if raw is None:
            return
        record = _parse_ring(raw)
        self._save_ring(None)  # consumed (or garbage): a re-armed snooze writes its own record again
        if record is None:
            log.warning("ignoring an unusable persisted alarm state")
            return
        cfg = self._get_config()
        now = self._now()
        alarm = _find(cfg, record["alarm_id"])
        if record["state"] == RINGING:
            self._recover_ringing(cfg, record, alarm)
            return
        until = record["snooze_until"]
        if alarm is None or until is None:
            log.info("dropping the persisted snooze of %s: the alarm is gone", record["alarm_id"])
        elif now - until > timedelta(minutes=_grace_minutes(cfg)):
            log.info("dropping the persisted snooze of %s: its time %s is past the grace period",
                     record["alarm_id"], until.isoformat())
            self._safe(self._notify_missed, cfg, [scheduler.Fire(record["alarm_id"], until)])
        elif until - now > timedelta(minutes=MAX_SNOOZE_MINUTES + 1):
            log.warning("dropping the persisted snooze of %s: its time %s is implausibly far ahead",
                        record["alarm_id"], until.isoformat())
        else:
            self._reset_ring()
            self._state, self._alarm_id, self._reason = SNOOZED, record["alarm_id"], record["reason"]
            self._snoozes_used, self._snooze_until = record["snoozes_used"], until
            self._snooze_due_mono = self._mono_now() + max(0.0, (until - now).total_seconds())
            self._volume_known = record["volume"] is not None
            self._snap = _recorded_snapshot(record)
            self._save_ring()
            log.info("re-armed the snooze of %s until %s", record["alarm_id"], until.isoformat())
            self._ui_call("show_snoozed", until)

    def _recover_ringing(self, cfg: dict, record: dict, alarm: Optional[dict]) -> None:
        log.warning("the service stopped while alarm %s was ringing: restoring the volume and stopping its sound",
                    record["alarm_id"])
        paths = [self._default_sound_path]
        if alarm is not None and alarm.get("sound") is not None:
            try:
                paths.append(self._resolve_sound(alarm["sound"]))
            except Exception:
                log.warning("cannot resolve the sound of %s during recovery", record["alarm_id"])
        self._safe(self._playback.stop_if_playing, paths, reason=RECOVERY_REASON)
        if record["volume"] is None or record["muted"] is None:
            return  # the old volume was never known: nothing to put back
        flags = cfg["playback"]
        self._safe(self._playback.restore, _recorded_snapshot(record), reason=RECOVERY_REASON, resume_media=False,
                   restore_volume=bool(flags["restore_volume"]), restore_mute=bool(flags["override_mute"]))

    def _save_ring(self, record: object = _CURRENT) -> None:
        """Persist the ring state (default: the current one; None clears it). A store without the feature: no-op."""
        save = getattr(self._store, "save_ring", None)
        if save is None:
            return
        self._safe(save, self._ring_record() if record is _CURRENT else record)

    def _ring_record(self) -> Optional[dict]:
        """The persisted form of the current ring: None when idle, else
        {"state", "alarm_id", "reason", "snooze_until" (ISO local time or None), "snoozes_used",
        "volume", "muted" (the values from before the alarm; None when they could not be read)}."""
        if self._state == IDLE or self._snap is None:
            return None
        known = self._volume_known
        return {"state": self._state, "alarm_id": self._alarm_id, "reason": self._reason,
                "snooze_until": self._snooze_until.isoformat() if self._snooze_until else None,
                "snoozes_used": self._snoozes_used,
                "volume": self._snap.volume if known else None,
                "muted": self._snap.muted if known else None}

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
            # due when EITHER clock says so (see the class docstring)
            if now >= self._snooze_until or self._mono_now() >= self._snooze_due_mono:
                self._re_ring(cfg, alarm)
        else:
            try:
                span = timedelta(minutes=alarm["auto_stop_minutes"])
                expired = self._mono_now() - self._ring_started_mono >= span.total_seconds()   # steady clock only
            except (OverflowError, TypeError, ValueError):
                log.error("auto-stop time of %s is unusable (%r), ending the alarm", alarm["id"], alarm["auto_stop_minutes"])
                expired = True
            if expired:
                self._end_ring(cfg, alarm)

    def _check_scheduled(self, cfg: dict, now: datetime) -> None:
        grace = _grace_minutes(cfg)
        # a clock that jumped far forward (or a stale last tick) must not make this loop over years of occurrences
        start = max(self._last_check, now - MAX_CATCH_UP)
        to_fire, skipped = scheduler.due_fires(cfg["alarms"], start, now, grace)
        self._last_check = now  # even if the clock stepped back: the fired set dedupes
        to_fire, skipped = self._unfired(to_fire), self._unfired(skipped)
        self._fired = {k for k in self._fired if k[1] >= now - FIRED_KEEP}
        skipped = skipped + self._expire_pending(cfg, now, grace)
        fresh = {(f.alarm_id, f.fire_at) for f in to_fire}
        queue = sorted(self._pending + to_fire, key=lambda f: (f.fire_at, f.alarm_id))
        self._pending = []
        for fire in queue:
            self._safe(self._handle_due, cfg, fire, (fire.alarm_id, fire.fire_at) in fresh)
        for fire in skipped:
            self._fired.add((fire.alarm_id, fire.fire_at))
        if skipped:
            self._safe(self._notify_missed, cfg, sorted(skipped, key=lambda f: (f.fire_at, f.alarm_id)))

    def _expire_pending(self, cfg: dict, now: datetime, grace: int) -> List[scheduler.Fire]:
        """Drop the pending occurrences whose alarm was deleted or disabled meanwhile (not returned) and, once the
        engine is idle again, those still past the grace period (returned: they count as missed). The grace window of a
        pending occurrence counts from when the engine returned to idle (or its due time, if later): an alarm that
        waited behind another one that snoozed or rang for a long time still rings when that one ends."""
        keep, missed = [], []
        idle = self._state == IDLE
        for fire in self._pending:
            alarm = _find(cfg, fire.alarm_id)
            if alarm is None or not alarm["enabled"]:
                log.info("dropping alarm %s due at %s: it was deleted or disabled", fire.alarm_id,
                         fire.fire_at.isoformat())
            elif idle and now - max(fire.fire_at, self._idle_since) > timedelta(minutes=grace):
                log.info("alarm %s due at %s waited too long behind another alarm", fire.alarm_id,
                         fire.fire_at.isoformat())
                missed.append(fire)
            else:
                keep.append(fire)
        self._pending = keep
        return missed

    def _handle_due(self, cfg: dict, fire: scheduler.Fire, fresh: bool) -> None:
        """Ring an occurrence if the engine is idle; otherwise keep it pending (it rings when the active alarm ends,
        if it is still within the grace period then)."""
        key = (fire.alarm_id, fire.fire_at)
        if self._state == IDLE:
            alarm = _find(cfg, fire.alarm_id)
            if alarm is None:
                self._fired.add(key)
                return
            try:
                self._begin_ring(cfg, alarm, "scheduled")
            finally:
                if self._state != IDLE:  # only an occurrence that really began counts as fired
                    self._fired.add(key)
            if not fresh:
                log.info("alarm %s due at %s rings now: the alarm before it has ended", fire.alarm_id,
                         fire.fire_at.isoformat())
        else:
            self._fired.add(key)
            self._pending.append(fire)
            if fresh:
                log.info("alarm %s due at %s is kept pending: another alarm is active", fire.alarm_id,
                         fire.fire_at.isoformat())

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
        if self._closed:
            return
        try:
            snap, known = self._playback.snapshot(), True
        except Exception:
            # an alarm clock rings even if it cannot read the player; the old volume is unknown
            log.error("snapshot failed, ringing anyway: %s", traceback.format_exc())
            snap, known = NEUTRAL_SNAPSHOT, False
        self._reset_ring()
        self._state, self._alarm_id, self._reason, self._snap = RINGING, alarm["id"], reason, snap
        self._volume_known = known
        self._save_ring()  # before take_over changes the volume: a crash from here on can be undone at the next start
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
        self._state, self._snooze_until, self._snooze_due_mono = RINGING, None, None
        self._save_ring()
        self._start_sound(cfg, alarm)

    def _start_sound(self, cfg: dict, alarm: dict) -> None:
        self._ring_started = self._now()
        self._ring_started_mono = self._mono_now()
        self._flags = _capture_flags(cfg)  # what restore will use, whatever the settings say by then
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
        reason, snap, flags = self._reason, self._snap, self._restore_flags(cfg)
        scheduled = reason == "scheduled"
        alarm_id, snoozed, known = self._alarm_id, self._state == SNOOZED, self._volume_known
        self._reset_ring()
        self._idle_since = self._now()
        self._save_ring()  # the ring is over: nothing left to recover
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

    def _restore_flags(self, cfg: dict) -> dict:
        """The restore settings captured when the sound took over; the current ones if nothing took over yet."""
        return self._flags if self._flags is not None else _capture_flags(cfg)

    def _ui_call(self, name: str, *args) -> None:
        self._safe(getattr(self._ui, name), *args)

    @staticmethod
    def _safe(func: Callable, *args, **kwargs) -> None:
        """Call something outside the engine; a failure is logged and never leaves state half-done."""
        try:
            func(*args, **kwargs)
        except Exception:
            log.error("%s failed: %s", getattr(func, "__name__", func), traceback.format_exc())


def _capture_flags(cfg: dict) -> dict:
    playback = cfg["playback"]
    return {key: playback[key] for key in _FLAG_KEYS}


def _grace_minutes(cfg: dict) -> int:
    grace = cfg["playback"]["grace_minutes"]
    if isinstance(grace, int) and not isinstance(grace, bool):
        return min(grace, MAX_GRACE_MINUTES)  # a huge grace would overflow timedelta and silence every alarm
    return grace


def _parse_ring(raw: object) -> Optional[dict]:
    """A persisted ring record checked field by field; None for anything that is not one."""
    if not isinstance(raw, dict) or raw.get("state") not in (RINGING, SNOOZED):
        return None
    alarm_id, reason = raw.get("alarm_id"), raw.get("reason")
    if not isinstance(alarm_id, str) or not alarm_id or reason not in ("scheduled", "test"):
        return None  # a record can only come from a scheduled or a test ring ("recovery" never starts a sound)
    used = raw.get("snoozes_used")
    volume, muted = raw.get("volume"), raw.get("muted")
    if isinstance(used, bool) or not isinstance(used, int) or not 0 <= used <= 1000:
        return None
    if volume is not None and (isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100):
        return None
    if muted is not None and not isinstance(muted, bool):
        return None
    until = None
    if raw["state"] == SNOOZED:
        try:
            until = datetime.fromisoformat(raw.get("snooze_until"))
        except (TypeError, ValueError):
            return None
        if until.tzinfo is not None:
            return None  # the engine runs on naive local time
    return {"state": raw["state"], "alarm_id": alarm_id, "reason": reason, "snooze_until": until,
            "snoozes_used": used, "volume": volume, "muted": muted}


def _recorded_snapshot(record: dict) -> Snapshot:
    """The pre-alarm volume and mute of a persisted record, as a snapshot without media."""
    volume = record["volume"] if record["volume"] is not None else NEUTRAL_SNAPSHOT.volume
    muted = record["muted"] if record["muted"] is not None else NEUTRAL_SNAPSHOT.muted
    return Snapshot(None, None, 0.0, False, None, None, volume, muted)


def _find(cfg: dict, alarm_id: Optional[str]) -> Optional[dict]:
    for alarm in cfg["alarms"]:
        if alarm["id"] == alarm_id:
            return alarm
    return None
