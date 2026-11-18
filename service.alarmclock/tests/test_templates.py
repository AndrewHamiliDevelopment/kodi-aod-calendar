"""Custom-mode templates: pure expansion of template + params into validated layers."""
from __future__ import annotations

import copy
import itertools

import pytest

from resources.lib import config
from resources.lib.aod import digits
from resources.lib.aod.templates import (SAFE_X, SAFE_Y, SIZE_PX, describe, digital_layers, effective_layers,
                                         expand)

TEXT_TYPES = ("time", "date", "text", "next_alarm")


def assert_valid(layers):
    assert 1 <= len(layers) <= config.MAX_LAYERS
    assert config.validate_layers(layers) == layers
    assert len({l["id"] for l in layers}) == len(layers)
    for l in layers:
        if l["type"] in TEXT_TYPES:
            assert l["x"] >= SAFE_X and l["y"] >= SAFE_Y
            assert l["x"] + l["w"] <= 1920 - SAFE_X and l["y"] + l["h"] <= 1080 - SAFE_Y
    for t in (l for l in layers if l["type"] == "time"):
        assert digits.row_width("88:88", t["size"]) <= t["w"] and t["h"] == t["size"]


@pytest.mark.parametrize("name", config.TEMPLATE_NAMES)
def test_every_template_expands_valid_layers_within_safe_area(name):
    assert_valid(expand(name, {}))
    keys = {p["key"] for d in describe() if d["name"] == name for p in d["params"]}
    assert_valid(expand(name, {k: "m1" for k in keys & {"image", "media", "art"}}))


def _values(p):
    if p["type"] == "select":
        return p["options"]
    if p["type"] == "color":
        return [p["default"], "#00ff00"]
    if p["type"] == "media":
        return ["", "m1"]
    return [p["min"], (p["min"] + p["max"]) / 2, p["max"]]


@pytest.mark.parametrize("entry", describe(), ids=lambda d: d["name"])
def test_every_param_combination_is_valid_and_inside_the_safe_area(entry):
    keys = [p["key"] for p in entry["params"]]
    n = 0
    for combo in itertools.product(*(_values(p) for p in entry["params"])):
        assert_valid(expand(entry["name"], dict(zip(keys, combo))))
        n += 1
    assert n > 1


@pytest.mark.parametrize("entry", describe(), ids=lambda d: d["name"])
def test_describe_defaults_equal_the_defaults_expand_uses(entry):
    defaults = {p["key"]: p["default"] for p in entry["params"]}
    assert expand(entry["name"], {}) == expand(entry["name"], defaults)
    assert expand(entry["name"], {}) == expand(entry["name"], dict(defaults))


def test_describe_covers_every_template():
    assert [d["name"] for d in describe()] == list(config.TEMPLATE_NAMES)


def test_describe_params_are_well_formed():
    for d in describe():
        assert d["label"] and d["params"]
        keys = [p["key"] for p in d["params"]]
        assert len(set(keys)) == len(keys) and "style" in keys
        for p in d["params"]:
            assert p["type"] in ("select", "color", "media", "number") and p["label"] and "default" in p
            if p["type"] == "select":
                assert p["default"] in p["options"]
            if p["type"] == "number":
                assert p["min"] <= p["default"] <= p["max"]


def test_clock_positions_map_to_grid_cells():
    tl, br = expand("clock", {"position": "tl"})[0], expand("clock", {"position": "br"})[0]
    assert tl["x"] < br["x"] and tl["y"] < br["y"] and tl["type"] == "time"
    cells = {p: expand("clock", {"position": p, "size": "s"})[0] for p in
             ("tl", "tc", "tr", "ml", "mc", "mr", "bl", "bc", "br")}
    assert cells["tl"]["x"] == cells["ml"]["x"] == cells["bl"]["x"] == SAFE_X
    assert cells["tl"]["y"] == cells["tc"]["y"] == cells["tr"]["y"] == SAFE_Y
    assert cells["tl"]["x"] < cells["tc"]["x"] < cells["tr"]["x"]
    assert cells["tl"]["y"] < cells["ml"]["y"] < cells["bl"]["y"]
    assert cells["tr"]["x"] + cells["tr"]["w"] == 1920 - SAFE_X and cells["tr"]["align"] == "right"
    assert cells["bc"]["align"] == "center" and cells["bl"]["align"] == "left"


def test_clock_uses_color_style_and_size_params():
    t = expand("clock", {"size": "m", "color": "#a1b2c3", "style": "bold"})[0]
    assert (t["size"], t["color"], t["style"]) == (SIZE_PX["m"], "#A1B2C3", "bold")


def test_clock_date_layouts():
    st = expand("clock_date", {"layout": "stacked"})
    il = expand("clock_date", {"layout": "inline"})
    assert [l["type"] for l in st] == [l["type"] for l in il] == ["time", "date"]
    assert st[1]["y"] >= st[0]["y"] + st[0]["h"]                      # date below the time
    assert il[1]["x"] >= il[0]["x"] + il[0]["w"] and il[1]["y"] < il[0]["y"] + il[0]["h"]   # date beside it


def test_image_clock_overlay_uses_builtin_black_with_opacity():
    layers = expand("image_clock", {"image": "m1", "overlay": 0.5})
    assert layers[0]["src"] == "m1" and layers[1]["src"] == "builtin:black" and layers[1]["opacity"] == 0.5
    assert layers[0]["type"] == layers[1]["type"] == "image" and layers[-1]["type"] == "time"


def test_image_clock_zero_overlay_has_no_overlay_layer():
    assert [l["type"] for l in expand("image_clock", {"image": "m1", "overlay": 0})] == ["image", "time"]


def test_split_puts_clock_on_other_side():
    left = expand("split", {"media": "m1", "kind": "image", "side": "left"})
    art = next(l for l in left if l["type"] == "image")
    t = next(l for l in left if l["type"] == "time")
    assert art["x"] + art["w"] <= 960 and t["x"] >= 960
    right = expand("split", {"media": "m1", "kind": "ascii", "side": "right"})
    art = next(l for l in right if l["type"] == "ascii")
    t = next(l for l in right if l["type"] == "time")
    assert art["x"] >= 960 and art["src"] == "m1" and t["x"] + t["w"] <= 960
    assert [l["type"] for l in right].count("date") == 1


def test_ascii_clock_puts_art_on_its_side_and_clock_on_the_other():
    layers = expand("ascii_clock", {"art": "a1", "side": "right", "clock_position": "tl"})
    art = next(l for l in layers if l["type"] == "ascii")
    t = next(l for l in layers if l["type"] == "time")
    assert art["src"] == "a1" and art["x"] >= 960 and t["x"] + t["w"] <= 960 and t["y"] == SAFE_Y


def test_corner_clock_sits_in_the_chosen_corner_over_the_image():
    layers = expand("corner", {"image": "m1", "clock_position": "tr", "clock_size": "s"})
    assert layers[0]["type"] == "image" and layers[0]["src"] == "m1"
    t = layers[-1]
    assert t["size"] == SIZE_PX["s"] and t["y"] == SAFE_Y and t["x"] + t["w"] == 1920 - SAFE_X


@pytest.mark.parametrize("name,key", [("image_clock", "image"), ("corner", "image"), ("split", "media"),
                                       ("ascii_clock", "art")])
def test_empty_media_means_no_media_layer_but_the_clock_stays(name, key):
    layers = expand(name, {key: ""})
    assert_valid(layers)
    assert not [l for l in layers if l["type"] in ("image", "ascii")] and "time" in [l["type"] for l in layers]
    assert expand(name, {}) == layers                                  # empty is the default


def test_unknown_template_and_bad_param_raise():
    with pytest.raises(ValueError):
        expand("nope", {})
    with pytest.raises(ValueError):
        expand("clock", {"position": "zz"})


@pytest.mark.parametrize("name,params", [
    ("clock", {"bogus": 1}), ("clock", {"size": "huge"}), ("clock", {"color": "red"}),
    ("clock", {"color": "#12345"}), ("clock", {"color": 5}), ("clock", {"style": "heavy"}),
    ("clock", {"position": None}), ("clock", None), ("clock", []),
    ("image_clock", {"overlay": 1.5}), ("image_clock", {"overlay": -0.1}), ("image_clock", {"overlay": "0.5"}),
    ("image_clock", {"overlay": True}), ("image_clock", {"image": 3}), ("image_clock", {"fit": "stretch"}),
    ("split", {"kind": "video"}), ("split", {"side": "top"}), ("corner", {"clock_position": "mc"}),
    ("clock_date", {"layout": "diagonal"}),
])
def test_bad_params_raise_value_error(name, params):
    with pytest.raises(ValueError):
        expand(name, params)


def test_expand_does_not_mutate_params():
    params = {"position": "tl"}
    before = copy.deepcopy(params)
    expand("clock", params)
    assert params == before


def test_effective_layers_freeform_returns_stored_layers():
    stored = [{"id": "l1", "type": "text", "x": 100, "y": 100, "w": 400, "h": 60, "opacity": 1.0,
               "text": "hi", "size": 45, "color": "#FFFFFF", "align": "left"}]
    assert effective_layers({"template": "freeform", "layers": stored, "params": {}}) == stored


def test_effective_layers_template_expands_with_params():
    cfg = {"template": "clock", "layers": [], "params": {"position": "br"}}
    assert effective_layers(cfg) == expand("clock", {"position": "br"})


CFG = dict(time_format="12h", show_seconds=True, show_date=True, date_format="dddd, d MMMM", style="bold",
           size="xl", color="#FFFFFF")


def test_digital_layers_follow_config():
    layers = digital_layers(CFG, show_next_alarm=True)
    t = layers[0]
    assert [l["type"] for l in layers] == ["time", "date", "next_alarm"]
    assert (t["style"], t["format"], t["show_seconds"], t["color"]) == ("bold", "12h", True, "#FFFFFF")
    assert layers[1]["format"] == "dddd, d MMMM" and config.validate_layers(layers) == layers


def test_digital_layers_omit_disabled_parts():
    assert [l["type"] for l in digital_layers({**CFG, "show_date": False}, False)] == ["time"]


def test_digital_layers_are_centered_inside_the_safe_area():
    layers = digital_layers(CFG, True)
    assert_valid(layers)
    centers = [l["x"] + l["w"] / 2 for l in layers]
    assert all(abs(c - 960) <= 1 for c in centers) and all(l["align"] == "center" for l in layers)
    top, bottom = layers[0]["y"], layers[-1]["y"] + layers[-1]["h"]
    assert abs((top - SAFE_Y) - (1080 - SAFE_Y - bottom)) <= 1
    assert [l["y"] for l in layers] == sorted(l["y"] for l in layers)


@pytest.mark.parametrize("fmt,seconds,style,size,date,alarm", list(itertools.product(
    ("24h", "12h"), (False, True), ("thin", "regular", "bold"), ("s", "m", "l", "xl"), (False, True),
    (False, True))))
def test_digital_layers_fit_for_every_config(fmt, seconds, style, size, date, alarm):
    layers = digital_layers({**CFG, "time_format": fmt, "show_seconds": seconds, "style": style, "size": size,
                             "show_date": date}, alarm)
    assert_valid(layers)
    assert len(layers) == 1 + date + alarm


def test_digital_color_applies_to_every_layer():
    layers = digital_layers({**CFG, "color": "#a1b2c3"}, True)
    assert {l["color"] for l in layers} == {"#A1B2C3"}


def test_widest_time_text_is_clamped_to_fit_the_safe_area():
    t = digital_layers(CFG, False)[0]
    assert t["size"] < SIZE_PX["xl"] and digits.row_width("88:88:88", t["size"]) <= 1920 - 2 * SAFE_X
    assert t["x"] >= SAFE_X
    assert digital_layers({**CFG, "show_seconds": False}, False)[0]["size"] == SIZE_PX["xl"]


# --- seconds are on by default (Task 24d) -------------------------------------------------------------

def test_the_default_digital_config_shows_seconds_and_fits_the_safe_area():
    from datetime import datetime
    from resources.lib.aod import formats
    cfg = config.DEFAULT_CONFIG
    assert cfg["aod"]["digital"]["show_seconds"] is True
    layers = digital_layers(cfg["aod"]["digital"], cfg["aod"]["common"]["show_next_alarm"])
    assert_valid(layers)
    (time_layer,) = [l for l in layers if l["type"] == "time"]
    assert time_layer["show_seconds"] is True
    assert time_layer["x"] >= SAFE_X and time_layer["x"] + time_layer["w"] <= 1920 - SAFE_X
    assert digits.row_width("88:88:88", time_layer["size"]) <= time_layer["w"]
    assert time_layer["size"] < SIZE_PX["xl"]                       # the wider text shrank to fit
    assert formats.format_time(datetime(2026, 11, 16, 6, 30, 5), time_layer["format"],
                               time_layer["show_seconds"]) == ("06:30:05", "")


def test_a_stored_show_seconds_false_is_kept_and_a_missing_key_gets_the_new_default():
    stored = copy.deepcopy(config.DEFAULT_CONFIG)
    stored["aod"]["digital"]["show_seconds"] = False
    assert config.validate(stored)["aod"]["digital"]["show_seconds"] is False
    missing = copy.deepcopy(config.DEFAULT_CONFIG)
    del missing["aod"]["digital"]["show_seconds"]
    assert config.validate(missing)["aod"]["digital"]["show_seconds"] is True
