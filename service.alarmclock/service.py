"""Background service entry point: builds the alarm engine and runs the one-second loop."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Callable, Optional

import xbmc
import xbmcaddon
import xbmcvfs

from resources.lib import ipc, log
from resources.lib.engine import AlarmEngine
from resources.lib.kodi_ui import KodiUi
from resources.lib.playback import Playback

DEFAULT_SOUND_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "resources", "sounds", "default_alarm.wav")


class MemoryTickStore:
    """In-memory LastTickStore; persistence arrives with the config store (Task 11)."""

    def __init__(self):
        self._value: Optional[datetime] = None

    def load(self) -> Optional[datetime]:
        return self._value

    def save(self, when: datetime) -> None:
        self._value = when


def _bootstrap_config(now: datetime, with_alarm: bool) -> dict:
    """TEMPORARY until the real config store (Task 11).

    The alarm fires one minute after startup with a deliberately quiet ramp for device testing.
    """
    alarms = []
    if with_alarm:
        alarms.append({
            "id": "bootstrap", "label": "Bootstrap alarm", "enabled": True,
            "time": (now + timedelta(minutes=1)).strftime("%H:%M"),
            "days": [1, 2, 3, 4, 5, 6, 7], "one_shot_date": None,
            "sound": {"type": "default"},
            "volume": {"start": 5, "end": 25, "ramp_seconds": 20},
            "snooze_minutes": 9, "max_snoozes": 3, "auto_stop_minutes": 30,
        })
    return {
        "playback": {"resume_after_alarm": True, "restore_volume": True, "override_mute": True,
                     "yield_aod_to_playback": True, "grace_minutes": 5},
        "alarms": alarms,
    }


def build(kodi_port=None, now: Callable[[], datetime] = datetime.now,
          bootstrap_alarm: bool = True) -> AlarmEngine:
    config = _bootstrap_config(now(), bootstrap_alarm)
    return AlarmEngine(
        get_config=lambda: config,
        playback=Playback(kodi_port),
        ui=KodiUi(),
        resolve_sound=lambda sound: DEFAULT_SOUND_PATH,  # custom sounds arrive in Tasks 10-11
        default_sound_path=DEFAULT_SOUND_PATH,
        last_tick_store=MemoryTickStore(),
        on_one_shot_done=lambda alarm_id: None,
        now=now,
    )


def bootstrap_flag_path() -> str:
    """TEMPORARY (delete in Task 11): the bootstrap alarm is armed only if this file exists."""
    profile = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("profile"))
    return os.path.join(profile, "bootstrap_alarm")


def handle_notification(engine, sender: str, method: str, data) -> None:
    """Map an ipc command notification to the engine; never raises."""
    try:
        parsed = ipc.parse_notification(sender, method, data)
        if parsed is None:
            return
        kind, payload = parsed
        cmd = payload.get("cmd") if kind == "command" else None
        if cmd == "snooze":
            engine.snooze()
        elif cmd == "dismiss":
            engine.dismiss()
        else:
            log.debug("ignoring notification %s %s", kind, payload)
    except Exception as exc:
        log.error("notification handler failed: %r", exc)


class AlarmMonitor(xbmc.Monitor):
    def __init__(self, engine):
        super().__init__()
        self._engine = engine

    def onNotification(self, sender, method, data):
        handle_notification(self._engine, sender, method, data)


def run() -> None:
    armed = os.path.exists(bootstrap_flag_path())
    engine = build(bootstrap_alarm=armed)
    monitor = AlarmMonitor(engine)
    log.info("service started (bootstrap alarm %s)", "ARMED" if armed else "not armed")
    while not monitor.waitForAbort(1):
        engine.tick()
    log.info("service stopped")


if __name__ == "__main__":
    run()
