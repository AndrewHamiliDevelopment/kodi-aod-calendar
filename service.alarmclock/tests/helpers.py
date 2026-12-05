"""Shared test helpers: datetime shorthand and SPEC section 4 config builders."""
from __future__ import annotations

import copy
from datetime import datetime


def T(y, m, d, h=0, mi=0, s=0) -> datetime:
    return datetime(y, m, d, h, mi, s)


_ALARM = {
    "id": "a1",
    "label": "Weekday wake-up",
    "enabled": True,
    "time": "06:30",
    "days": [1, 2, 3, 4, 5],
    "one_shot_date": None,
    "sound": {"type": "default"},
    "volume": {"start": 20, "end": 80, "ramp_seconds": 60},
    "snooze_minutes": 9,
    "max_snoozes": 3,
    "auto_stop_minutes": 30,
}

_PLAYBACK = {
    "resume_after_alarm": True,
    "restore_volume": True,
    "override_mute": True,
    "yield_aod_to_playback": True,
    "grace_minutes": 5,
}


def make_alarm(**overrides) -> dict:
    alarm = copy.deepcopy(_ALARM)
    alarm.update(overrides)
    return alarm


def make_cfg(alarms=None, **playback_overrides) -> dict:
    playback = dict(_PLAYBACK)
    playback.update(playback_overrides)
    return {
        "version": 3,
        "claude_bridge": {"enabled": False, "url": "", "token": "", "poll_seconds": 5, "stale_after_seconds": 30},
        "playback": playback,
        "alarms": list(alarms) if alarms is not None else [],
        "aod": {
            "mode": "digital",
            "common": {
                "background": {"type": "solid", "value": "#000000"},
                "dim_level": 0.6,
                "burn_in_shift": True,
                "show_next_alarm": True,
            },
            "digital": {"time_format": "24h", "show_seconds": True, "show_date": True,
                        "date_format": "dddd, d MMMM", "style": "thin", "size": "xl",
                        "color": "#FFFFFF"},
            "analog": {"face": "classic", "show_seconds": True, "smooth_seconds": False,
                       "hand_color": "#FFFFFF", "show_date": True},
            "calendar": {"first_day": "mon", "week_numbers": False,
                         "mark_alarm_days": True, "time_format": "24h",
                         "show_seconds": True,
                         "view": "day", "feeds": []},
            "custom": {"template": "split", "params": {}, "layers": []},
        },
    }
