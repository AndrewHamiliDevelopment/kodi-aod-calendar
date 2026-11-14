"""Pure mapping of remote/keyboard actions to alarm commands while an alarm rings (no Kodi imports).

OK maps to the `ringing_ok_action` setting, Back and Stop to `ringing_back_action`. Everything else
(unknown ids, odd types) maps to nothing, so a stray key never snoozes or dismisses by accident.
"""
from __future__ import annotations

from typing import Optional, Tuple

ACTION_SELECT_ITEM = 7
ACTION_PREVIOUS_MENU = 10
ACTION_STOP = 13
ACTION_NAV_BACK = 92

SNOOZE, DISMISS = "snooze", "dismiss"
VALID_ACTIONS = (SNOOZE, DISMISS)
DEFAULT_OK_ACTION = SNOOZE
DEFAULT_BACK_ACTION = DISMISS

_OK_IDS = (ACTION_SELECT_ITEM,)
_BACK_IDS = (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK, ACTION_STOP)


def normalize_action(value, default: str) -> str:
    """A setting value as "snooze"/"dismiss"; anything else (None, other text, other types) -> default."""
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in VALID_ACTIONS:
            return cleaned
    return default


def normalize_actions(ok_value, back_value) -> Tuple[str, str]:
    """(ok_action, back_action) from raw setting values, each falling back to its own default."""
    return normalize_action(ok_value, DEFAULT_OK_ACTION), normalize_action(back_value, DEFAULT_BACK_ACTION)


def resolve_action(action_id: int, ok_action: str, back_action: str) -> Optional[str]:
    """"snooze", "dismiss" or None for a Kodi action id while ringing."""
    if isinstance(action_id, bool) or not isinstance(action_id, int):
        return None
    ok, back = normalize_actions(ok_action, back_action)
    if action_id in _OK_IDS:
        return ok
    if action_id in _BACK_IDS:
        return back
    return None
