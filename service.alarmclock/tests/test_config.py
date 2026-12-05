from __future__ import annotations

import copy
import json
import os
import re
from threading import Thread

import pytest

from resources.lib import config as config_mod
from resources.lib.config import (
    DEFAULT_CONFIG,
    TEMPLATE_NAMES,
    ConfigError,
    ConfigStore,
    atomic_write_json,
    migrate,
    new_alarm,
    read_config,
    validate,
    validate_layers,
)
from tests.helpers import make_alarm


# --- helpers ---------------------------------------------------------------------------

def cfg_with_alarm(**patch):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["alarms"] = [make_alarm(**patch)]
    return cfg


def cfg_with_layers(layers):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["aod"]["custom"]["layers"] = layers
    return cfg


def set_path(cfg, dotted, value):
    keys = dotted.split(".")
    node = cfg
    for key in keys[:-1]:
        node = node[key]
    node[keys[-1]] = value
    return cfg


def layer(**overrides):
    base = {"id": "l1", "type": "text", "x": 0, "y": 0, "w": 100, "h": 50}
    base.update(overrides)
    return base


def add_alarm(cfg):
    cfg["alarms"].append(new_alarm())


def loaded_store(tmp_path, name="config.json"):
    store = ConfigStore(str(tmp_path / name))
    store.load()
    return store


def bump_mtime(path, seconds=10):
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + seconds * 10**9))


def write_cfg(path, cfg):
    path.write_text(json.dumps(cfg), encoding="utf-8")
    bump_mtime(path)


# --- defaults / new_alarm --------------------------------------------------------------

def test_defaults_match_spec():
    c = DEFAULT_CONFIG
    assert c["version"] == config_mod.CURRENT_VERSION and c["alarms"] == [] and c["aod"]["mode"] == "digital"
    assert c["playback"] == {"resume_after_alarm": True, "restore_volume": True, "override_mute": True,
                             "yield_aod_to_playback": True, "grace_minutes": 5}
    assert validate(c) == c


def test_template_names_constant():
    assert TEMPLATE_NAMES == ("clock", "clock_date", "image_clock", "ascii_clock", "split", "corner")


def test_new_alarm_defaults():
    a = new_alarm(time="06:30", days=[1, 2, 3, 4, 5])
    assert (a["snooze_minutes"], a["max_snoozes"], a["auto_stop_minutes"]) == (9, 3, 30)
    assert a["volume"] == {"start": 20, "end": 80, "ramp_seconds": 60} and a["sound"] == {"type": "default"} and a["id"]
    assert a["time"] == "06:30" and a["days"] == [1, 2, 3, 4, 5]
    assert a["label"] == "Alarm" and a["enabled"] is True and a["one_shot_date"] is None


def test_new_alarm_unique_ids_and_independent_copies():
    a, b = new_alarm(), new_alarm()
    assert a["id"] != b["id"]
    assert a["days"] == [1, 2, 3, 4, 5, 6, 7] and a["time"] == "07:00"
    a["volume"]["start"] = 99
    a["days"].append(9)
    assert new_alarm()["volume"]["start"] == 20 and new_alarm()["days"] == [1, 2, 3, 4, 5, 6, 7]


def test_default_config_is_never_mutated_by_validate():
    snapshot = copy.deepcopy(DEFAULT_CONFIG)
    out = validate({})
    out["aod"]["custom"]["layers"].append(layer())
    out["alarms"].append({})
    out["playback"]["grace_minutes"] = 99
    assert DEFAULT_CONFIG == snapshot


# --- alarm validation ------------------------------------------------------------------

@pytest.mark.parametrize("patch,path", [
    ({"time": "25:00"}, "alarms[0].time"), ({"time": "6:30"}, "alarms[0].time"),
    ({"time": "12:60"}, "alarms[0].time"), ({"time": 630}, "alarms[0].time"),
    ({"days": [0]}, "alarms[0].days"), ({"days": [8]}, "alarms[0].days"), ({"days": []}, "alarms[0]"),
    ({"days": [1, 1]}, "alarms[0].days"), ({"days": [True]}, "alarms[0].days"), ({"days": "mon"}, "alarms[0].days"),
    ({"volume": {"start": 101, "end": 80, "ramp_seconds": 0}}, "alarms[0].volume"),
    ({"volume": {"start": 20, "end": -1, "ramp_seconds": 0}}, "alarms[0].volume"),
    ({"volume": {"start": 20, "end": 80, "ramp_seconds": -1}}, "alarms[0].volume"),
    ({"sound": {"type": "tape"}}, "alarms[0].sound"),
    ({"sound": {"type": "custom"}}, "alarms[0].sound"),
    ({"sound": {"type": "custom", "id": ""}}, "alarms[0].sound"),
    ({"snooze_minutes": 0}, "alarms[0].snooze_minutes"),
    ({"max_snoozes": -1}, "alarms[0].max_snoozes"),
    ({"auto_stop_minutes": 0}, "alarms[0].auto_stop_minutes"),
    ({"id": ""}, "alarms[0].id"), ({"id": 5}, "alarms[0].id"),
    ({"label": "x" * 101}, "alarms[0].label"), ({"label": 5}, "alarms[0].label"),
    ({"enabled": "yes"}, "alarms[0].enabled"),
    ({"one_shot_date": "2025-02-30"}, "alarms[0].one_shot_date"),
    ({"one_shot_date": "tomorrow"}, "alarms[0].one_shot_date"),
    ({"one_shot_date": 20250101}, "alarms[0].one_shot_date"),
])
def test_invalid_alarm_names_the_field(patch, path):
    with pytest.raises(ConfigError, match=re.escape(path)):
        validate(cfg_with_alarm(**patch))


def test_error_message_starts_with_path():
    with pytest.raises(ConfigError) as exc:
        validate(cfg_with_alarm(time="25:00"))
    assert str(exc.value).startswith("alarms[0].time")


@pytest.mark.parametrize("field,bad", [
    ("snooze_minutes", True), ("snooze_minutes", 9.0), ("max_snoozes", 3.5), ("auto_stop_minutes", False),
    ("volume", {"start": True, "end": 80, "ramp_seconds": 60}),
    ("volume", {"start": 20.0, "end": 80, "ramp_seconds": 60}),
    ("volume", {"start": 20, "end": 80, "ramp_seconds": 60.5}),
])
def test_bool_and_float_rejected_for_int_fields(field, bad):
    with pytest.raises(ConfigError, match=re.escape("alarms[0].%s" % field)):
        validate(cfg_with_alarm(**{field: bad}))


def test_playback_int_and_bool_rules():
    for patch in ({"grace_minutes": -1}, {"grace_minutes": True}, {"grace_minutes": 2.5}, {"restore_volume": 1},
                  {"override_mute": "yes"}):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["playback"].update(patch)
        with pytest.raises(ConfigError, match=r"^playback\."):
            validate(cfg)


def test_duplicate_alarm_ids_rejected():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["alarms"] = [make_alarm(id="x"), make_alarm(id="x")]
    with pytest.raises(ConfigError, match=re.escape("alarms[1].id")):
        validate(cfg)


def test_one_shot_only_alarm_accepted():
    out = validate(cfg_with_alarm(days=[], one_shot_date="2030-06-01"))
    assert out["alarms"][0]["days"] == [] and out["alarms"][0]["one_shot_date"] == "2030-06-01"


def test_days_are_sorted():
    assert validate(cfg_with_alarm(days=[5, 1, 3]))["alarms"][0]["days"] == [1, 3, 5]


def test_alarm_must_be_an_object():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["alarms"] = ["nope"]
    with pytest.raises(ConfigError, match=re.escape("alarms[0]")):
        validate(cfg)
    cfg["alarms"] = {"a": 1}
    with pytest.raises(ConfigError, match=r"^alarms"):
        validate(cfg)


def test_missing_required_alarm_fields():
    for key in ("id", "time"):
        alarm = make_alarm()
        del alarm[key]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["alarms"] = [alarm]
        with pytest.raises(ConfigError, match=re.escape("alarms[0].%s" % key)):
            validate(cfg)


def test_missing_optional_alarm_fields_are_filled():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["alarms"] = [{"id": "z", "time": "05:00", "days": [2]}]
    a = validate(cfg)["alarms"][0]
    assert a == {"id": "z", "label": "Alarm", "enabled": True, "time": "05:00", "days": [2], "one_shot_date": None,
                 "sound": {"type": "default"}, "volume": {"start": 20, "end": 80, "ramp_seconds": 60},
                 "snooze_minutes": 9, "max_snoozes": 3, "auto_stop_minutes": 30}


def test_partial_config_is_filled_from_defaults():
    assert validate({"version": 1}) == DEFAULT_CONFIG
    assert validate({}) == DEFAULT_CONFIG


def test_unknown_keys_dropped_everywhere():
    cfg = cfg_with_alarm(bogus=1, sound={"type": "custom", "id": "snd1", "extra": 1}, volume={"start": 1, "end": 2, "ramp_seconds": 3, "x": 4})
    cfg["top_level"] = 1
    cfg["playback"]["pb"] = 1
    cfg["aod"]["a"] = 1
    cfg["aod"]["common"]["c"] = 1
    cfg["aod"]["common"]["background"]["bg"] = 1
    cfg["aod"]["digital"]["d"] = 1
    cfg["aod"]["analog"]["an"] = 1
    cfg["aod"]["calendar"]["ca"] = 1
    cfg["aod"]["custom"]["cu"] = 1
    out = validate(cfg)
    expected = copy.deepcopy(DEFAULT_CONFIG)
    expected["alarms"] = [make_alarm(sound={"type": "custom", "id": "snd1"}, volume={"start": 1, "end": 2, "ramp_seconds": 3})]
    assert out == expected


def test_sound_default_drops_other_keys():
    out = validate(cfg_with_alarm(sound={"type": "default", "id": "leftover"}))
    assert out["alarms"][0]["sound"] == {"type": "default"}


def test_validate_does_not_mutate_input():
    cfg = cfg_with_alarm(days=[3, 1])
    cfg["aod"]["digital"]["color"] = "#abcdef"
    cfg["aod"]["custom"]["layers"] = [layer()]
    cfg["junk"] = 1
    snapshot = copy.deepcopy(cfg)
    out = validate(cfg)
    assert cfg == snapshot
    assert out is not cfg and out["alarms"][0] is not cfg["alarms"][0]
    assert out["aod"]["digital"]["color"] == "#ABCDEF"


# --- AOD validation --------------------------------------------------------------------

@pytest.mark.parametrize("path,value", [
    ("aod.mode", "neon"),
    ("aod.common.dim_level", 1.5), ("aod.common.dim_level", -0.1), ("aod.common.dim_level", True),
    ("aod.common.dim_level", "0.5"),
    ("aod.common.burn_in_shift", "yes"), ("aod.common.show_next_alarm", 1),
    ("aod.common.background", {"type": "solid", "value": "red"}),
    ("aod.common.background", {"type": "image", "value": ""}),
    ("aod.digital.color", "red"), ("aod.digital.color", "#FFF"), ("aod.analog.hand_color", "FFFFFF"),
    ("aod.digital.style", "neon"), ("aod.digital.size", "huge"), ("aod.digital.time_format", "36h"),
    ("aod.digital.date_format", ""), ("aod.digital.show_seconds", "no"), ("aod.digital.show_date", 0),
    ("aod.calendar.first_day", "tue"), ("aod.calendar.time_format", "5h"), ("aod.calendar.week_numbers", 1),
    ("aod.calendar.mark_alarm_days", "x"),
    ("aod.analog.face", "gold"), ("aod.analog.show_seconds", 1), ("aod.analog.smooth_seconds", "x"),
    ("aod.analog.show_date", None),
    ("aod.common.background.type", "video"),
    ("aod.custom.template", "nope"),
    ("aod.custom.params", [1]),
    ("aod.custom.layers", "x"),
])
def test_aod_values_enforced(path, value):
    cfg = set_path(copy.deepcopy(DEFAULT_CONFIG), path, value)
    with pytest.raises(ConfigError) as exc:
        validate(cfg)
    assert str(exc.value).startswith(path)


@pytest.mark.parametrize("path,value", [
    ("aod.digital.style", "neon"), ("aod.digital.size", "huge"), ("aod.digital.time_format", "36h"),
    ("aod.calendar.first_day", "tue"), ("aod.analog.face", "gold"), ("aod.common.background.type", "video"),
])
def test_aod_enumerations_enforced(path, value):
    cfg = set_path(copy.deepcopy(DEFAULT_CONFIG), path, value)
    with pytest.raises(ConfigError) as exc:
        validate(cfg)
    assert str(exc.value).startswith(path)


def test_aod_valid_variants_accepted():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "custom"
    cfg["aod"]["common"]["dim_level"] = 1
    cfg["aod"]["common"]["background"] = {"type": "image", "value": "media-id-1"}
    cfg["aod"]["digital"].update(time_format="12h", style="bold", size="s", color="#a1b2c3")
    cfg["aod"]["analog"].update(face="minimal", hand_color="#00ff00")
    cfg["aod"]["calendar"].update(first_day="sat", time_format="12h")
    cfg["aod"]["custom"]["template"] = "freeform"
    out = validate(cfg)
    assert out["aod"]["digital"]["color"] == "#A1B2C3" and out["aod"]["analog"]["hand_color"] == "#00FF00"
    assert out["aod"]["common"]["background"] == {"type": "image", "value": "media-id-1"}
    for name in TEMPLATE_NAMES + ("freeform",):
        cfg["aod"]["custom"]["template"] = name
        assert validate(cfg)["aod"]["custom"]["template"] == name


def test_solid_background_color_normalized():
    cfg = set_path(copy.deepcopy(DEFAULT_CONFIG), "aod.common.background", {"type": "solid", "value": "#0a0b0c"})
    assert validate(cfg)["aod"]["common"]["background"] == {"type": "solid", "value": "#0A0B0C"}


def test_top_level_shape_errors():
    with pytest.raises(ConfigError):
        validate([])
    for key in ("playback", "aod"):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg[key] = 5
        with pytest.raises(ConfigError, match=r"^%s" % key):
            validate(cfg)


# --- layers ----------------------------------------------------------------------------

LAYER_DEFAULTS = {
    "image": {"src": "builtin:logo", "fit": "fit"},
    "ascii": {"src": "builtin:cat", "text": ""},
    "time": {"format": "24h", "show_seconds": False, "size": 200, "color": "#FFFFFF", "align": "left", "style": "regular"},
    "date": {"format": "dddd, d MMMM", "size": 45, "color": "#FFFFFF", "align": "left"},
    "text": {"text": "", "size": 45, "color": "#FFFFFF", "align": "left"},
    "next_alarm": {"size": 37, "color": "#FFFFFF", "align": "left"},
}


@pytest.mark.parametrize("ltype", sorted(LAYER_DEFAULTS))
def test_layer_defaults_filled_per_type(ltype):
    base = {"id": "L", "type": ltype, "x": 10, "y": 20, "w": 300, "h": 200}
    if ltype in ("image", "ascii"):
        base["src"] = "builtin:logo" if ltype == "image" else "builtin:cat"
    out = validate_layers([base])[0]
    expected = {"id": "L", "type": ltype, "x": 10, "y": 20, "w": 300, "h": 200, "opacity": 1.0}
    expected.update(LAYER_DEFAULTS[ltype])
    if ltype == "ascii":
        expected["src"] = "builtin:cat"
    assert out == expected


@pytest.mark.parametrize("ltype", sorted(LAYER_DEFAULTS))
def test_fully_populated_layer_returned_unchanged(ltype):
    full = {"id": "L", "type": ltype, "x": 10, "y": 20, "w": 300, "h": 200, "opacity": 0.5}
    full.update(LAYER_DEFAULTS[ltype])
    full.update({k: v for k, v in (("align", "center"), ("color", "#112233"), ("size", 99)) if k in full})
    layers = [full]
    assert validate_layers(layers) == layers


def test_layer_unknown_keys_dropped_and_color_normalized():
    out = validate_layers([layer(extra=1, color="#abcdef", opacity=1)])[0]
    assert "extra" not in out and out["color"] == "#ABCDEF"


def test_layers_inside_validate_use_aod_prefix_and_round_trip():
    cfg = cfg_with_layers([layer(id="a"), layer(id="b", type="time", style="bold", format="12h", x=1820, w=100)])
    out = validate(cfg)
    assert out["aod"]["custom"]["layers"][1]["style"] == "bold"
    assert validate(out) == out
    cfg = cfg_with_layers([layer(id="a"), layer(id="b"), layer(id="c"), layer(id="d", x=-1)])
    with pytest.raises(ConfigError) as exc:
        validate(cfg)
    assert str(exc.value).startswith("aod.custom.layers[3].x")


@pytest.mark.parametrize("patch,field", [
    ({"x": -1}, "x"), ({"y": -5}, "y"), ({"w": 0}, "w"), ({"h": 0}, "h"), ({"w": -3}, "w"),
    ({"x": 1900, "w": 100}, "w"), ({"y": 1000, "h": 100}, "h"), ({"w": 1921}, "w"), ({"h": 1081}, "h"),
    ({"x": 1.5}, "x"), ({"w": True}, "w"), ({"x": "0"}, "x"),
    ({"opacity": 1.5}, "opacity"), ({"opacity": -0.1}, "opacity"), ({"opacity": True}, "opacity"),
    ({"size": 0}, "size"), ({"size": 1081}, "size"), ({"size": 12.5}, "size"),
    ({"type": "video"}, "type"), ({"type": 5}, "type"),
    ({"id": ""}, "id"), ({"id": 3}, "id"),
    ({"align": "justify"}, "align"), ({"color": "red"}, "color"),
])
def test_layer_violations(patch, field):
    with pytest.raises(ConfigError) as exc:
        validate_layers([layer(**patch)])
    assert str(exc.value).startswith("layers[0].%s" % field)


@pytest.mark.parametrize("layer_fields,field", [
    ({"type": "image", "src": ""}, "src"), ({"type": "image"}, "src"), ({"type": "image", "src": "a", "fit": "stretch"}, "fit"),
    ({"type": "ascii", "src": 5}, "src"), ({"type": "ascii", "src": "a", "text": 5}, "text"),
    ({"type": "time", "format": "36h"}, "format"), ({"type": "time", "style": "neon"}, "style"),
    ({"type": "time", "show_seconds": "no"}, "show_seconds"),
    ({"type": "date", "format": ""}, "format"), ({"type": "text", "text": 5}, "text"),
])
def test_layer_per_type_violations(layer_fields, field):
    with pytest.raises(ConfigError) as exc:
        validate_layers([layer(**layer_fields)])
    assert str(exc.value).startswith("layers[0].%s" % field)


def test_layer_bounds_edge_accepted():
    out = validate_layers([layer(x=1820, y=1030, w=100, h=50)])
    assert out[0]["x"] == 1820 and out[0]["y"] == 1030


def test_duplicate_layer_ids_rejected():
    with pytest.raises(ConfigError) as exc:
        validate_layers([layer(id="a"), layer(id="a")])
    assert str(exc.value).startswith("layers[1].id")


def test_too_many_layers():
    twenty = [layer(id="l%d" % i) for i in range(20)]
    assert len(validate_layers(twenty)) == 20
    with pytest.raises(ConfigError, match="layers"):
        validate_layers(twenty + [layer(id="l20")])
    with pytest.raises(ConfigError, match=re.escape("aod.custom.layers")):
        validate(cfg_with_layers(twenty + [layer(id="l20")]))


def test_validate_layers_rejects_non_list_and_non_dict():
    with pytest.raises(ConfigError, match=r"^layers"):
        validate_layers("x")
    with pytest.raises(ConfigError, match=re.escape("layers[0]")):
        validate_layers(["x"])


def test_validate_layers_does_not_mutate_input():
    layers = [layer(color="#abcdef", junk=1)]
    snapshot = copy.deepcopy(layers)
    validate_layers(layers)
    assert layers == snapshot


# --- migrate ---------------------------------------------------------------------------

def test_migrate_missing_version_and_future_version():
    assert migrate({"alarms": []})["version"] == config_mod.CURRENT_VERSION
    with pytest.raises(ConfigError, match="newer version"):
        validate({**DEFAULT_CONFIG, "version": config_mod.CURRENT_VERSION + 1})


def test_migrate_returns_new_dict_and_keeps_content():
    src = {"alarms": [{"id": "x"}], "extra": 1}
    out = migrate(src)
    assert out is not src and "version" not in src
    assert out == {"version": config_mod.CURRENT_VERSION, "alarms": [{"id": "x"}], "extra": 1,
                   "claude_bridge": DEFAULT_CONFIG["claude_bridge"]}          # the v3 step adds only its own default
    assert migrate(DEFAULT_CONFIG) == DEFAULT_CONFIG and migrate(DEFAULT_CONFIG) is not DEFAULT_CONFIG


@pytest.mark.parametrize("bad", ["1", 1.0, True, None])
def test_migrate_version_must_be_int(bad):
    with pytest.raises(ConfigError, match=r"^version"):
        migrate({"version": bad})


def test_newer_version_checked_before_anything_else():
    with pytest.raises(ConfigError, match="newer version"):
        validate({"version": 99, "aod": "garbage"})


def test_migrate_non_dict_rejected():
    with pytest.raises(ConfigError):
        migrate([])


# --- atomic_write_json -----------------------------------------------------------------

def test_atomic_write_json_creates_parent_and_writes_utf8(tmp_path):
    target = tmp_path / "sub" / "dir" / "f.json"
    atomic_write_json(str(target), {"label": "Réveil ☀", "n": [1, 2]})
    text = target.read_text(encoding="utf-8")
    assert "Réveil ☀" in text and json.loads(text) == {"label": "Réveil ☀", "n": [1, 2]}
    assert "\n  " in text  # indent=2
    assert [p.name for p in target.parent.iterdir()] == ["f.json"]


def test_atomic_write_json_failure_cleans_temp(tmp_path, monkeypatch):
    target = tmp_path / "f.json"
    atomic_write_json(str(target), {"a": 1})

    def boom(*a, **k):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write_json(str(target), {"a": 2})
    assert json.loads(target.read_text()) == {"a": 1} and not list(tmp_path.glob("*.tmp"))


def test_atomic_write_json_unserializable_cleans_temp(tmp_path):
    target = tmp_path / "f.json"
    with pytest.raises(TypeError):
        atomic_write_json(str(target), {"a": object()})
    assert not target.exists() and not list(tmp_path.glob("*.tmp"))


# --- ConfigStore -----------------------------------------------------------------------

def test_missing_file_creates_defaults(tmp_path):
    s = ConfigStore(str(tmp_path / "config.json"))
    got = s.load()
    assert got == DEFAULT_CONFIG and got is not DEFAULT_CONFIG and (tmp_path / "config.json").exists()
    assert json.loads((tmp_path / "config.json").read_text()) == DEFAULT_CONFIG
    assert s.last_error is None and s.revision >= 1


def test_load_missing_file_into_missing_directory(tmp_path):
    s = ConfigStore(str(tmp_path / "newdir" / "config.json"))
    assert s.load() == DEFAULT_CONFIG and (tmp_path / "newdir" / "config.json").exists()


def test_load_writes_an_older_file_back_once_migrated(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"alarms": [make_alarm()]}))  # v0: no version, partial
    s = ConfigStore(str(path))
    got = s.load()
    assert got["version"] == config_mod.CURRENT_VERSION and len(got["alarms"]) == 1 and got["aod"] == DEFAULT_CONFIG["aod"]
    assert json.loads(path.read_text()) == got               # the file on disk is the migrated config
    assert read_last_good(tmp_path) == got                   # and last_good follows the usual convention
    assert not list(tmp_path.glob("*.tmp")) and s.last_error is None and not s.using_last_good
    assert s.reload_if_changed() is False                    # our own write is not seen as a hand edit


def test_load_writes_a_v1_file_back_as_the_current_version(tmp_path):
    path = tmp_path / "config.json"
    v1 = copy.deepcopy(DEFAULT_CONFIG)
    v1["version"] = 1
    del v1["aod"]["calendar"]["view"], v1["aod"]["calendar"]["feeds"], v1["claude_bridge"]
    path.write_text(json.dumps(v1))
    ConfigStore(str(path)).load()
    on_disk = json.loads(path.read_text())
    assert on_disk["version"] == config_mod.CURRENT_VERSION == 3
    assert on_disk["aod"]["calendar"]["view"] == "day" and on_disk["aod"]["calendar"]["feeds"] == []
    assert on_disk["claude_bridge"] == DEFAULT_CONFIG["claude_bridge"]


def test_load_does_not_rewrite_a_current_version_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    text = json.dumps(cfg_with_alarm(), indent=4)            # not our own formatting: any write would change it
    path.write_text(text)
    ConfigStore(str(path)).load()                            # first load: last_good appears
    st_before = os.stat(path)
    writes = []
    real = config_mod.atomic_write_json
    monkeypatch.setattr(config_mod, "atomic_write_json", lambda p, d: writes.append(p) or real(p, d))
    ConfigStore(str(path)).load()
    assert path.read_text() == text and os.stat(path).st_mtime_ns == st_before.st_mtime_ns and writes == []


@pytest.mark.parametrize("text", ["{not json", json.dumps({"version": 7, "alarms": []}),
                                  json.dumps({"version": 1, "alarms": [{"time": "25:99"}]})])
def test_a_failed_or_invalid_load_never_writes_the_config(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text)
    s = ConfigStore(str(path))
    s.load()
    assert s.last_error and path.read_text() == text
    assert not list(tmp_path.glob("*.tmp")) and not (tmp_path / "config.json.corrupt").exists()


def test_an_older_file_is_not_rewritten_when_the_load_dropped_stored_params(tmp_path):
    path = tmp_path / "config.json"
    text = json.dumps({"version": 1, "alarms": [], "aod": {"custom": {"params": {"ok": 1, "bad": {"a": {"b": 1}}}}}})
    path.write_text(text)
    store = ConfigStore(str(path))
    assert store.load()["aod"]["custom"]["params"] == {"ok": 1}
    assert path.read_text() == text                          # what the user wrote is kept as it was


def test_a_failing_migration_write_is_logged_and_the_service_keeps_the_migrated_config(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    text = json.dumps({"alarms": [make_alarm()]})
    path.write_text(text)
    real = config_mod.atomic_write_json

    def failing(p, data, *a):
        if p == str(path):
            raise OSError("read-only")
        real(p, data, *a)

    warned = []
    monkeypatch.setattr(config_mod, "atomic_write_json", failing)
    monkeypatch.setattr(config_mod.log, "warning", lambda msg, *a: warned.append(msg % a if a else msg))
    s = ConfigStore(str(path))
    got = s.load()                                           # does not raise
    assert got["version"] == config_mod.CURRENT_VERSION and s.last_error is None
    assert path.read_text() == text and any("migrated config" in w for w in warned)
    assert not list(tmp_path.glob("*.tmp"))


def test_load_bumps_revision(tmp_path):
    s = ConfigStore(str(tmp_path / "config.json"))
    assert s.revision == 0
    s.load()
    r = s.revision
    s.load()
    assert s.revision == r + 1


def test_corrupt_first_load_keeps_file_and_uses_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    s = ConfigStore(str(path))
    assert s.load() == DEFAULT_CONFIG
    assert path.read_text() == "{not json" and s.last_error
    assert not list(tmp_path.glob("*.tmp")) and not (tmp_path / "config.json.corrupt").exists()


def test_invalid_values_on_first_load_keep_file(tmp_path):
    path = tmp_path / "config.json"
    cfg = cfg_with_alarm(time="25:99")
    path.write_text(json.dumps(cfg))
    s = ConfigStore(str(path))
    assert s.load() == DEFAULT_CONFIG
    assert json.loads(path.read_text()) == cfg and "alarms[0].time" in s.last_error


def test_newer_version_on_load_keeps_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"version": 7, "alarms": []}))
    s = ConfigStore(str(path))
    assert s.load() == DEFAULT_CONFIG and "newer version" in s.last_error
    assert json.loads(path.read_text())["version"] == 7


def test_update_after_failed_load_backs_up_corrupt_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    (tmp_path / "config.json.corrupt").write_text("older backup")
    s = ConfigStore(str(path))
    s.load()
    out = s.update(add_alarm)
    assert len(out["alarms"]) == 1
    assert (tmp_path / "config.json.corrupt").read_text() == "{not json"
    assert len(json.loads(path.read_text())["alarms"]) == 1
    assert s.last_error is None


def test_update_after_failed_load_with_missing_file_works(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{bad")
    s = ConfigStore(str(path))
    s.load()
    path.unlink()
    s.update(add_alarm)
    assert len(json.loads(path.read_text())["alarms"]) == 1 and not (tmp_path / "config.json.corrupt").exists()


def test_update_increments_revision_and_returns_copy(tmp_path):
    s = loaded_store(tmp_path)
    r = s.revision
    out = s.update(add_alarm)
    assert s.revision == r + 1 and len(out["alarms"]) == 1
    out["alarms"].clear()
    assert len(s.get()["alarms"]) == 1


def test_get_returns_deep_copy(tmp_path):
    s = loaded_store(tmp_path)
    s.get()["aod"]["mode"] = "analog"
    assert s.get()["aod"]["mode"] == "digital"


def test_atomic_save_keeps_old_file_on_failure(tmp_path, monkeypatch):
    s = loaded_store(tmp_path)
    path = tmp_path / "config.json"
    before = json.loads(path.read_text())
    rev = s.revision

    def boom(*a, **k):
        raise OSError("nope")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        s.update(add_alarm)
    assert json.loads(path.read_text()) == before and not list(tmp_path.glob("*.tmp"))
    assert s.get()["alarms"] == [] and s.revision == rev


def test_update_rejects_invalid_mutation_and_keeps_state(tmp_path):
    s = loaded_store(tmp_path)
    path = tmp_path / "config.json"
    before = path.read_text()
    with pytest.raises(ConfigError):
        s.update(lambda c: c["alarms"].append({"time": "99:99"}))
    assert s.get()["alarms"] == [] and path.read_text() == before


def test_update_mutator_exception_propagates_and_keeps_state(tmp_path):
    s = loaded_store(tmp_path)
    rev = s.revision

    def bad(cfg):
        add_alarm(cfg)
        raise RuntimeError("mutator broke")

    with pytest.raises(RuntimeError):
        s.update(bad)
    assert s.get()["alarms"] == [] and s.revision == rev


def test_update_is_serialized(tmp_path):
    s = loaded_store(tmp_path)
    threads = [Thread(target=lambda: s.update(add_alarm)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(s.get()["alarms"]) == 8
    assert len(json.loads((tmp_path / "config.json").read_text())["alarms"]) == 8
    assert len({a["id"] for a in s.get()["alarms"]}) == 8
    assert not list(tmp_path.glob("*.tmp"))


def test_corrupt_hand_edit_keeps_last_good(tmp_path):
    s = loaded_store(tmp_path)
    s.update(add_alarm)
    path = tmp_path / "config.json"
    r = s.revision

    path.write_text("{not json")
    bump_mtime(path, 10)
    assert s.reload_if_changed() is False
    assert len(s.get()["alarms"]) == 1 and s.last_error

    bad = json.loads(json.dumps(s.get()))
    bad["alarms"][0]["time"] = "25:99"
    write_cfg(path, bad)
    bump_mtime(path, 20)
    assert s.reload_if_changed() is False and len(s.get()["alarms"]) == 1
    assert "alarms[0].time" in s.last_error

    good = s.get()
    good["alarms"].append(new_alarm())
    write_cfg(path, good)
    bump_mtime(path, 30)
    assert s.reload_if_changed() is True and len(s.get()["alarms"]) == 2 and s.revision > r
    assert s.last_error is None


def test_same_bad_file_is_logged_once(tmp_path, monkeypatch):
    s = loaded_store(tmp_path)
    path = tmp_path / "config.json"
    warnings = []
    monkeypatch.setattr(config_mod.log, "warning", lambda msg, *a: warnings.append(msg))
    path.write_text("{not json")
    bump_mtime(path)
    for _ in range(5):
        assert s.reload_if_changed() is False
    assert len(warnings) == 1


def test_own_write_does_not_trigger_reload(tmp_path):
    s = loaded_store(tmp_path)
    s.update(add_alarm)
    rev = s.revision
    assert s.reload_if_changed() is False and s.revision == rev


def test_unchanged_file_returns_false(tmp_path):
    s = loaded_store(tmp_path)
    assert s.reload_if_changed() is False
    assert s.reload_if_changed() is False


def test_identical_content_touch_returns_false(tmp_path):
    s = loaded_store(tmp_path)
    s.update(add_alarm)
    path = tmp_path / "config.json"
    rev = s.revision
    bump_mtime(path, 50)
    assert s.reload_if_changed() is False and s.revision == rev and s.last_error is None


def test_external_edit_is_picked_up(tmp_path):
    s = loaded_store(tmp_path)
    path = tmp_path / "config.json"
    cfg = s.get()
    cfg["aod"]["mode"] = "analog"
    write_cfg(path, cfg)
    r = s.revision
    assert s.reload_if_changed() is True and s.get()["aod"]["mode"] == "analog" and s.revision == r + 1


def test_deleted_file_returns_false_and_keeps_config(tmp_path):
    s = loaded_store(tmp_path)
    s.update(add_alarm)
    (tmp_path / "config.json").unlink()
    assert s.reload_if_changed() is False
    assert len(s.get()["alarms"]) == 1


def test_reload_recovers_after_failed_first_load(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{bad")
    s = ConfigStore(str(path))
    s.load()
    assert s.last_error
    cfg = cfg_with_alarm()
    write_cfg(path, cfg)
    assert s.reload_if_changed() is True
    assert len(s.get()["alarms"]) == 1 and s.last_error is None


# --- read_config -----------------------------------------------------------------------

def test_read_config_falls_back_to_defaults(tmp_path):
    got = read_config(str(tmp_path / "missing.json"))
    assert got == DEFAULT_CONFIG and got is not DEFAULT_CONFIG
    got["aod"]["mode"] = "x"
    assert DEFAULT_CONFIG["aod"]["mode"] == "digital"


def test_read_config_reads_valid_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg_with_alarm()))
    assert len(read_config(str(path))["alarms"]) == 1


@pytest.mark.parametrize("text", ["{not json", json.dumps({"version": 5}), json.dumps({"aod": {"mode": "neon"}}), "[]", ""])
def test_read_config_defaults_on_any_error_and_never_writes(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text)
    before = sorted((p.name, p.read_text()) for p in tmp_path.iterdir())
    assert read_config(str(path)) == DEFAULT_CONFIG
    assert sorted((p.name, p.read_text()) for p in tmp_path.iterdir()) == before


def test_read_config_missing_file_writes_nothing(tmp_path):
    read_config(str(tmp_path / "missing.json"))
    assert list(tmp_path.iterdir()) == []


def test_read_config_directory_path_is_a_read_error(tmp_path):
    assert read_config(str(tmp_path)) == DEFAULT_CONFIG


# --- last-good copy and fallback (Task 11b) ----------------------------------------------

def last_good_path(tmp_path):
    return tmp_path / "config.json.last_good"


def read_last_good(tmp_path):
    return json.loads(last_good_path(tmp_path).read_text())


def test_last_good_written_after_loading_an_existing_valid_file(tmp_path):
    path = tmp_path / "config.json"
    cfg = cfg_with_alarm()
    path.write_text(json.dumps(cfg))
    s = ConfigStore(str(path))
    got = s.load()
    assert read_last_good(tmp_path) == got and not s.using_last_good


def test_last_good_written_after_update(tmp_path):
    s = loaded_store(tmp_path)
    out = s.update(add_alarm)
    assert read_last_good(tmp_path) == out


def test_last_good_written_after_a_changed_reload(tmp_path):
    s = loaded_store(tmp_path)
    cfg = s.get()
    cfg["aod"]["mode"] = "analog"
    write_cfg(tmp_path / "config.json", cfg)
    assert s.reload_if_changed() is True
    assert read_last_good(tmp_path)["aod"]["mode"] == "analog"


def test_last_good_not_rewritten_when_unchanged(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg_with_alarm()))
    ConfigStore(str(path)).load()
    st = os.stat(last_good_path(tmp_path))
    writes = []
    real = config_mod.atomic_write_json
    monkeypatch.setattr(config_mod, "atomic_write_json", lambda p, d: writes.append(p) or real(p, d))
    ConfigStore(str(path)).load()  # a normal reboot on the same file
    assert writes == [] and os.stat(last_good_path(tmp_path)).st_mtime_ns == st.st_mtime_ns


def test_last_good_write_failure_does_not_raise(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg_with_alarm()))
    real = config_mod.atomic_write_json

    def failing(p, data):
        if p.endswith(".last_good"):
            raise OSError("read-only")
        real(p, data)

    monkeypatch.setattr(config_mod, "atomic_write_json", failing)
    warnings = []
    monkeypatch.setattr(config_mod.log, "warning", lambda msg, *a: warnings.append(msg % a))
    s = ConfigStore(str(path))
    assert len(s.load()["alarms"]) == 1
    assert len(s.update(add_alarm)["alarms"]) == 2
    assert warnings and "read-only" in warnings[0]


def test_invalid_main_with_valid_last_good_adopts_the_copy(tmp_path):
    path = tmp_path / "config.json"
    good = validate(cfg_with_alarm())
    last_good_path(tmp_path).write_text(json.dumps(good))
    path.write_text("{not json")
    s = ConfigStore(str(path))
    assert s.revision == 0
    got = s.load()
    assert got == good and s.get() == good and s.using_last_good is True
    assert s.last_error and s.revision == 1
    assert path.read_text() == "{not json" and not (tmp_path / "config.json.corrupt").exists()


@pytest.mark.parametrize("last_good_text", [None, "{also broken", json.dumps({"version": 9})])
def test_invalid_main_without_usable_last_good_gives_defaults(tmp_path, last_good_text):
    path = tmp_path / "config.json"
    path.write_text("{not json")
    if last_good_text is not None:
        last_good_path(tmp_path).write_text(last_good_text)
    s = ConfigStore(str(path))
    assert s.load() == DEFAULT_CONFIG
    assert s.using_last_good is False and s.last_error
    assert path.read_text() == "{not json"
    if last_good_text is not None:
        assert last_good_path(tmp_path).read_text() == last_good_text


def test_update_after_last_good_boot_backs_up_broken_text_and_clears_flag(tmp_path):
    path = tmp_path / "config.json"
    last_good_path(tmp_path).write_text(json.dumps(validate(cfg_with_alarm())))
    path.write_text("{not json")
    s = ConfigStore(str(path))
    s.load()
    out = s.update(add_alarm)
    assert len(out["alarms"]) == 2
    assert (tmp_path / "config.json.corrupt").read_text() == "{not json"
    assert len(json.loads(path.read_text())["alarms"]) == 2
    assert s.using_last_good is False and s.last_error is None
    assert len(read_last_good(tmp_path)["alarms"]) == 2


def test_good_reload_after_last_good_boot_clears_flag(tmp_path):
    path = tmp_path / "config.json"
    last_good_path(tmp_path).write_text(json.dumps(validate(cfg_with_alarm())))
    path.write_text("{not json")
    s = ConfigStore(str(path))
    s.load()
    fixed = s.get()
    fixed["aod"]["mode"] = "analog"
    write_cfg(path, fixed)
    assert s.reload_if_changed() is True
    assert s.using_last_good is False and s.last_error is None


def test_reload_to_content_identical_to_last_good_still_clears_flag(tmp_path):
    path = tmp_path / "config.json"
    good = validate(cfg_with_alarm())
    last_good_path(tmp_path).write_text(json.dumps(good))
    path.write_text("{not json")
    s = ConfigStore(str(path))
    s.load()
    write_cfg(path, good)
    assert s.reload_if_changed() is False
    assert s.using_last_good is False and s.last_error is None


def test_bad_file_while_running_keeps_config_and_last_good(tmp_path):
    s = loaded_store(tmp_path)
    s.update(add_alarm)
    before = last_good_path(tmp_path).read_text()
    path = tmp_path / "config.json"
    path.write_text("{not json")
    bump_mtime(path)
    assert s.reload_if_changed() is False
    assert len(s.get()["alarms"]) == 1 and s.using_last_good is False and s.last_error
    assert last_good_path(tmp_path).read_text() == before


def test_using_last_good_is_false_by_default(tmp_path):
    assert ConfigStore(str(tmp_path / "config.json")).using_last_good is False
    assert loaded_store(tmp_path).using_last_good is False


# --- numeric upper bounds (datetime arithmetic must never overflow) -------------------------

ALARM_BOUNDS = [
    ("snooze_minutes", 180, "alarms[0].snooze_minutes"),
    ("max_snoozes", 20, "alarms[0].max_snoozes"),
    ("auto_stop_minutes", 720, "alarms[0].auto_stop_minutes"),
]


@pytest.mark.parametrize("field,top,path", ALARM_BOUNDS)
def test_alarm_number_upper_bounds(field, top, path):
    assert validate(cfg_with_alarm(**{field: top}))["alarms"][0][field] == top
    for bad in (top + 1, 10 ** 10, 10 ** 30):
        with pytest.raises(ConfigError, match=re.escape(path)):
            validate(cfg_with_alarm(**{field: bad}))


def test_ramp_seconds_upper_bound():
    ok = validate(cfg_with_alarm(volume={"start": 1, "end": 2, "ramp_seconds": 3600}))
    assert ok["alarms"][0]["volume"]["ramp_seconds"] == 3600
    with pytest.raises(ConfigError, match=re.escape("alarms[0].volume.ramp_seconds")):
        validate(cfg_with_alarm(volume={"start": 1, "end": 2, "ramp_seconds": 3601}))


def test_grace_minutes_upper_bound():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["playback"]["grace_minutes"] = 1440
    assert validate(cfg)["playback"]["grace_minutes"] == 1440
    cfg["playback"]["grace_minutes"] = 1441
    with pytest.raises(ConfigError, match=re.escape("playback.grace_minutes")):
        validate(cfg)
    cfg["playback"]["grace_minutes"] = 10 ** 13
    with pytest.raises(ConfigError, match=re.escape("playback.grace_minutes")):
        validate(cfg)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), True, 1.5, -0.1])
def test_unit_numbers_reject_nan_inf_bool_and_out_of_range(bad):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["aod"]["common"]["dim_level"] = bad
    with pytest.raises(ConfigError, match=re.escape("aod.common.dim_level")):
        validate(cfg)
    cfg = cfg_with_layers([layer(opacity=bad)])
    with pytest.raises(ConfigError, match=re.escape("opacity")):
        validate(cfg)


@pytest.mark.parametrize("field,bad", [
    ("volume", {"start": 101, "end": 80, "ramp_seconds": 0}), ("volume", {"start": 20, "end": 80, "ramp_seconds": float("inf")}),
    ("snooze_minutes", float("inf")), ("snooze_minutes", float("nan")),
])
def test_alarm_numbers_reject_inf_and_nan(field, bad):
    with pytest.raises(ConfigError, match=re.escape("alarms[0].%s" % field)):
        validate(cfg_with_alarm(**{field: bad}))


def test_out_of_range_hand_edit_is_invalid_and_keeps_last_good(tmp_path):
    s = loaded_store(tmp_path)
    s.update(add_alarm)
    path = tmp_path / "config.json"
    bad = s.get()
    bad["alarms"][0]["snooze_minutes"] = 10 ** 10
    write_cfg(path, bad)
    bump_mtime(path, 10)
    assert s.reload_if_changed() is False
    assert "alarms[0].snooze_minutes" in s.last_error and len(s.get()["alarms"]) == 1
    assert s.get()["alarms"][0]["snooze_minutes"] == 9
    fresh = ConfigStore(str(path))  # a restart with the same bad file falls back to the last good copy
    assert fresh.load()["alarms"][0]["snooze_minutes"] == 9 and fresh.using_last_good


def test_store_update_refuses_out_of_range_values(tmp_path):
    s = loaded_store(tmp_path)
    with pytest.raises(ConfigError):
        s.update(lambda c: c["playback"].__setitem__("grace_minutes", 10 ** 13))
    assert s.get()["playback"]["grace_minutes"] == 5


# --- aod.custom.params: a flat map of scalars (final review R2) -------------------------------------------

def cfg_with_params(params):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["aod"]["custom"]["params"] = params
    return cfg


def nested(depth):
    root = {}
    cursor = root
    for _ in range(depth):
        cursor["a"] = {}
        cursor = cursor["a"]
    return root


def test_params_accept_a_flat_map_of_scalars_up_to_the_limits():
    params = {"s": "x" * 200, "i": 3, "f": 0.5, "b": True, "empty": "", "neg": -4}
    assert validate(cfg_with_params(params))["aod"]["custom"]["params"] == params
    thirty_two = {"k%d" % n: n for n in range(32)}
    assert validate(cfg_with_params(thirty_two))["aod"]["custom"]["params"] == thirty_two


def test_params_are_copied_not_aliased():
    params = {"a": 1}
    out = validate(cfg_with_params(params))
    out["aod"]["custom"]["params"]["a"] = 2
    assert params == {"a": 1}


@pytest.mark.parametrize("value", [{"x": 1}, [1], [], {}, None, (1,), {"a": {"b": {"c": 1}}}])
def test_params_refuse_non_scalar_values_with_the_field_path(value):
    with pytest.raises(ConfigError) as caught:
        validate(cfg_with_params({"size": value}))
    assert str(caught.value).startswith("aod.custom.params.size: ") and "nested" in str(caught.value)


def test_params_refuse_more_than_32_keys():
    with pytest.raises(ConfigError, match=r"^aod\.custom\.params: must have at most 32 entries"):
        validate(cfg_with_params({"k%d" % n: n for n in range(33)}))


def test_params_refuse_a_string_over_200_characters():
    with pytest.raises(ConfigError, match=r"^aod\.custom\.params\.text: must be at most 200 characters"):
        validate(cfg_with_params({"text": "x" * 201}))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_params_refuse_non_finite_numbers(value):
    with pytest.raises(ConfigError, match=r"params\.n: must be a finite number"):
        validate(cfg_with_params({"n": value}))


def test_params_must_still_be_an_object():
    with pytest.raises(ConfigError, match=r"^aod\.custom\.params: must be an object"):
        validate(cfg_with_params([1, 2]))


def test_a_long_key_is_clipped_in_the_error_path():
    with pytest.raises(ConfigError) as caught:
        validate(cfg_with_params({"k" * 500: []}))
    assert len(str(caught.value)) < 200


def test_a_450_deep_params_value_is_a_clean_validation_error_not_a_recursion_error():
    with pytest.raises(ConfigError, match=r"^aod\.custom\.params\.a: "):
        validate(cfg_with_params(nested(450)))
    with pytest.raises(ConfigError, match=r"^aod\.custom\.params\.a: "):
        validate({"aod": {"custom": {"params": nested(450)}}})      # the shape the web API validates


def stored_config(tmp_path, params, alarms=True):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if alarms:
        cfg["alarms"] = [make_alarm()]
    cfg["aod"]["custom"]["params"] = params
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return path


@pytest.fixture
def warnings(monkeypatch):
    config_mod._warned_params.clear()
    lines = []
    monkeypatch.setattr(config_mod.log, "warning", lambda msg, *args: lines.append(msg % args if args else msg))
    return lines


def test_a_hostile_nested_params_value_in_a_stored_file_is_dropped_and_the_rest_is_kept(tmp_path, warnings):
    path = tmp_path / "config.json"
    text = ('{"version": 1, "alarms": [], "aod": {"mode": "analog", "custom": {"params": {"ok": 3, "a": '
            + '{"a": ' * 450 + "{}" + "}" * 450 + "}}}}")
    path.write_text(text)
    store = ConfigStore(str(path))
    store.load()                                                    # does not raise
    assert store.last_error is None and not store.using_last_good
    cfg = store.get()
    assert cfg["aod"]["custom"]["params"] == {"ok": 3} and cfg["aod"]["mode"] == "analog"
    assert path.read_text() == text                                 # the user's file is left as it was
    assert len(warnings) == 1 and "dropping 1 invalid entry" in warnings[0]


def test_alarms_survive_invalid_custom_params_in_a_stored_file(tmp_path, warnings):
    params = {"deep": {"x": {"y": 1}}, "long": "x" * 500, "nan": float("nan"), "list": [1], "good": "ok", "n": 4}
    path = stored_config(tmp_path, {"good": "ok", "n": 4})
    raw = json.loads(path.read_text())
    raw["aod"]["custom"]["params"] = params
    path.write_text(json.dumps(raw))
    store = ConfigStore(str(path))
    cfg = store.load()
    assert store.last_error is None
    assert [a["id"] for a in cfg["alarms"]] == [make_alarm()["id"]]
    assert cfg["aod"]["custom"]["params"] == {"good": "ok", "n": 4}
    assert len(warnings) == 1 and "dropping 4 invalid entries" in warnings[0]


def test_too_many_params_keep_the_first_32(tmp_path, warnings):
    many = {"k%d" % n: n for n in range(40)}
    path = stored_config(tmp_path, many)
    cfg = ConfigStore(str(path)).load()
    assert cfg["aod"]["custom"]["params"] == {"k%d" % n: n for n in range(32)}
    assert len(warnings) == 1 and "dropping 8 invalid entries" in warnings[0]


def test_params_that_are_not_an_object_in_a_stored_file_become_empty(tmp_path, warnings):
    path = stored_config(tmp_path, [1, 2])
    store = ConfigStore(str(path))
    cfg = store.load()
    assert store.last_error is None and cfg["aod"]["custom"]["params"] == {} and len(cfg["alarms"]) == 1


def test_a_valid_stored_config_logs_no_warning(tmp_path, warnings):
    path = stored_config(tmp_path, {"s": "x" * 200, "i": 3, "f": 0.5, "b": True})
    cfg = ConfigStore(str(path)).load()
    assert cfg["aod"]["custom"]["params"] == {"s": "x" * 200, "i": 3, "f": 0.5, "b": True} and warnings == []


def test_the_warning_is_logged_once_however_often_the_file_is_read(tmp_path, warnings):
    path = stored_config(tmp_path, {"bad": [1]})
    for _ in range(5):
        assert read_config(str(path))["aod"]["custom"]["params"] == {}
    assert len(warnings) == 1


def test_reload_if_changed_also_drops_bad_params(tmp_path, warnings):
    path = stored_config(tmp_path, {})
    store = ConfigStore(str(path))
    store.load()
    raw = json.loads(path.read_text())
    raw["aod"]["custom"]["params"] = {"bad": {"x": 1}, "size": 3}
    raw["alarms"][0]["label"] = "Changed"
    path.write_text(json.dumps(raw, indent=1))                    # a different size: the signature changes
    assert store.reload_if_changed() is True
    cfg = store.get()
    assert cfg["alarms"][0]["label"] == "Changed" and cfg["aod"]["custom"]["params"] == {"size": 3}
    assert store.last_error is None


def test_the_api_path_still_rejects_bad_params_and_update_refuses_them(tmp_path):
    with pytest.raises(ConfigError, match=r"^aod\.custom\.params\.a: "):
        validate({"aod": {"custom": {"params": nested(450)}}})
    store = ConfigStore(str(tmp_path / "config.json"))
    store.load()
    with pytest.raises(ConfigError):
        store.update(lambda c: c["aod"]["custom"].__setitem__("params", {"x": {"y": 1}}))
    assert store.get()["aod"]["custom"]["params"] == {}


def test_the_templates_params_check_is_still_the_stricter_one():
    from resources.lib.aod import templates
    cfg = cfg_with_params({"position": "br"})
    cfg["aod"]["custom"]["template"] = "clock"
    assert validate(cfg)["aod"]["custom"]["params"] == {"position": "br"}      # config accepts it ...
    with pytest.raises(ValueError):
        templates.expand("clock", {"nonsense": 1})                            # ... the template check rejects strangers
