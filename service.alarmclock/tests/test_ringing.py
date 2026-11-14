"""aod/ringing.py: pure action mapping, plus the module stays free of Kodi imports."""
from __future__ import annotations

from pathlib import Path

import pytest

from resources.lib.aod import ringing


def test_resolve_action_defaults():
    assert ringing.resolve_action(7, "snooze", "dismiss") == "snooze"
    assert ringing.resolve_action(10, "snooze", "dismiss") == "dismiss"
    assert ringing.resolve_action(92, "snooze", "dismiss") == "dismiss"
    assert ringing.resolve_action(13, "snooze", "dismiss") == "dismiss"
    assert ringing.resolve_action(999, "snooze", "dismiss") is None


def test_resolve_action_configurable():
    assert ringing.resolve_action(7, "dismiss", "snooze") == "dismiss"
    assert ringing.resolve_action(10, "dismiss", "snooze") == "snooze"
    assert ringing.resolve_action(92, "dismiss", "snooze") == "snooze"


def test_stop_always_maps_to_the_back_action():
    for back in ("snooze", "dismiss"):
        for ok in ("snooze", "dismiss"):
            assert ringing.resolve_action(13, ok, back) == back


@pytest.mark.parametrize("odd", [None, "7", 7.0, -1, 0, 2 ** 40, True, False, [], (7,), object()])
def test_odd_action_ids_map_to_nothing(odd):
    assert ringing.resolve_action(odd, "snooze", "dismiss") is None


@pytest.mark.parametrize("bad", [None, "", "nap", "SNOOZE!", 3, ["snooze"]])
def test_invalid_setting_values_fall_back_to_the_defaults(bad):
    assert ringing.resolve_action(7, bad, "dismiss") == "snooze"
    assert ringing.resolve_action(10, "snooze", bad) == "dismiss"
    assert ringing.resolve_action(13, bad, bad) == "dismiss"


def test_setting_values_are_trimmed_and_case_insensitive():
    assert ringing.normalize_actions(" Dismiss ", "SNOOZE") == ("dismiss", "snooze")


def test_normalize_actions_defaults():
    assert ringing.normalize_actions(None, None) == ("snooze", "dismiss")
    assert ringing.normalize_actions("x", 5) == ("snooze", "dismiss")


def test_the_module_is_pure():
    source = Path(ringing.__file__).read_text(encoding="utf-8")
    for needle in ("import xbmc", "from xbmc", "resources.lib.ipc", "resources.lib import"):
        assert needle not in source
