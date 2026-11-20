"""AOD layer renderer: pure planning (plan_controls) and the Kodi-facing LayerRenderer."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from datetime import datetime

import pytest

from resources.lib import config, log
from resources.lib.aod import digits, formats, modes_custom, templates
from resources.lib.aod.modes_custom import (ControlSpec, LayerRenderer, RenderContext, make_resolver, plan_controls,
                                            resolve_builtin, select_layers)
from tests.helpers import T

NOW = T(2026, 11, 16, 6, 30)
CTX = RenderContext(formats.ENGLISH, ("a1", T(2026, 11, 16, 6, 30)), None)
NO_ALARM = RenderContext(formats.ENGLISH, None, None)


def resolve(media_id):
    return "/m/" + media_id.replace("builtin:", "")


def layer(ltype, lid="l", **over):
    base = {"id": lid, "type": ltype, "x": 0, "y": 0, "w": 1920, "h": 300, "opacity": 1.0}
    defaults = {
        "time": {"format": "24h", "show_seconds": False, "size": 200, "color": "#FFFFFF", "align": "left",
                 "style": "regular"},
        "date": {"format": "dddd, d MMMM", "size": 45, "color": "#FFFFFF", "align": "left"},
        "text": {"text": "hi", "size": 45, "color": "#FFFFFF", "align": "left"},
        "next_alarm": {"size": 37, "color": "#FFFFFF", "align": "left"},
        "image": {"src": "m1", "fit": "fit"},
        "ascii": {"src": "m2", "text": ""},
    }[ltype]
    base.update(defaults)
    base.update(over)
    return base


# --- plan_controls --------------------------------------------------------------------------------

def test_spec_is_frozen():
    spec = ControlSpec("label", 0, 0, 1, 1, None, "x", "font37", "#FFFFFF", "left", 1.0)
    with pytest.raises(Exception):
        spec.x = 5  # type: ignore[misc]


def test_time_layer_becomes_tinted_aligned_digit_glyphs():
    lay = layer("time", color="#FFAA00", align="center", h=200)
    specs = plan_controls([lay], resolve, NOW, CTX)
    assert [s.texture for s in specs] == [resolve(digits.glyph_texture(c, "regular")) for c in "06:30"]
    assert all(s.kind == "image" and s.color == "#FFAA00" and s.h == 200 for s in specs)
    assert abs(specs[0].x + digits.row_width("06:30", 200) // 2 - 960) <= 1


def test_time_glyphs_are_packed_by_advance_and_stay_in_the_box():
    lay = layer("time", x=100, y=50, w=900, h=200, size=200, align="left")
    specs = plan_controls([lay], resolve, NOW, CTX)
    assert specs[0].x == 100 and all(s.y == 50 for s in specs)
    for a, b in zip(specs, specs[1:]):
        assert b.x == a.x + a.w
    assert specs[-1].x + specs[-1].w <= 100 + 900


def test_right_aligned_24h_time_ends_at_the_box_edge():
    specs = plan_controls([layer("time", x=0, w=1000, h=200, align="right")], resolve, NOW, CTX)
    assert specs[-1].x + specs[-1].w == 1000


def test_seconds_add_glyphs():
    specs = plan_controls([layer("time", show_seconds=True, h=200)], resolve, T(2026, 11, 16, 6, 30, 5), CTX)
    assert [s.texture for s in specs][-2:] == [resolve("digits/regular/0"), resolve("digits/regular/5")]
    assert len(specs) == 8


def test_12h_time_adds_a_small_ampm_label():
    specs = plan_controls([layer("time", format="12h", h=200)], resolve, T(2026, 11, 16, 18, 5), CTX)
    assert [s.kind for s in specs[:-1]] == ["image"] * 4 and specs[-1].kind == "label" and specs[-1].text == "PM"
    assert specs[-1].font == formats.font_for_px(round(200 * modes_custom.AMPM_EM))
    assert specs[-1].color == "#FFFFFF"


def test_12h_label_sits_right_after_the_last_digit():
    lay = layer("time", format="12h", h=200, x=0, w=1000, align="left")
    specs = plan_controls([lay], resolve, T(2026, 11, 16, 18, 5), CTX)
    last_digit, label = specs[-2], specs[-1]
    assert label.x >= last_digit.x + last_digit.w
    assert label.x - (last_digit.x + last_digit.w) <= 0.15 * 200
    assert label.y + label.h <= 200 and label.y >= 0


@pytest.mark.parametrize("align", ["left", "center", "right"])
@pytest.mark.parametrize("when", [T(2026, 11, 16, 0, 5), T(2026, 11, 16, 13, 45), T(2026, 11, 16, 22, 59)])
def test_12h_label_always_stays_inside_the_layer_box(align, when):
    # the box the templates make: widest text plus the " 8" reserve
    w = digits.row_width("88:88 8", 200)
    lay = layer("time", format="12h", h=200, x=300, w=w, align=align)
    specs = plan_controls([lay], resolve, when, CTX)
    label = specs[-1]
    assert label.kind == "label"
    assert 300 <= label.x and label.x + label.w <= 300 + w
    images = [s for s in specs if s.kind == "image"]
    if align == "right":                      # the label gets its own slot: it never covers a digit
        assert all(label.x >= s.x + s.w for s in images)


def test_12h_label_is_clamped_into_a_tight_box():
    w = digits.row_width("88:88", 200)        # no reserve at all
    specs = plan_controls([layer("time", format="12h", h=200, x=0, w=w, align="left")], resolve,
                          T(2026, 11, 16, 22, 59), CTX)
    label = specs[-1]
    assert 0 <= label.x and label.x + label.w <= w
    assert [s.kind for s in specs[:-1]] == ["image"] * 5        # nothing shrank ("10:59")


def test_big_time_layer_uses_the_largest_skin_font_for_the_label():
    specs = plan_controls([layer("time", format="12h", size=480, h=480, w=1700)], resolve, NOW, CTX)
    assert specs[-1].font == "font_clock"


def test_unresolvable_glyph_media_is_dropped():
    specs = plan_controls([layer("time", h=200)], lambda s: None if s.endswith("colon") else resolve(s), NOW, CTX)
    assert len(specs) == 4


def test_date_layer_uses_format_date_with_injected_names():
    lay = layer("date", format="dddd, d MMMM", size=64, align="center", color="#00FF00", x=10, y=20, w=800, h=90,
                opacity=0.5)
    (spec,) = plan_controls([lay], resolve, T(2026, 11, 13, 9), CTX)
    assert (spec.kind, spec.text, spec.font, spec.color, spec.align, spec.opacity) == (
        "label", "Friday, 13 November", "font_clock", "#00FF00", "center", 0.5)
    assert (spec.x, spec.y, spec.w, spec.h) == (10, 20, 800, 90) and spec.texture is None


def test_next_alarm_layer_and_snooze_override():
    assert plan_controls([layer("next_alarm")], resolve, T(2026, 11, 16, 6, 0), CTX)[0].text == "Alarm Mon 06:30"
    snoozed = RenderContext(formats.ENGLISH, None, T(2026, 11, 16, 6, 39, 10))
    assert plan_controls([layer("next_alarm")], resolve, T(2026, 11, 16, 6, 31), snoozed)[0].text == \
        "Snoozed until 06:39"
    both = RenderContext(formats.ENGLISH, ("a1", T(2026, 11, 17, 6, 30)), T(2026, 11, 16, 6, 39))
    assert plan_controls([layer("next_alarm")], resolve, NOW, both)[0].text == "Snoozed until 06:39"
    assert plan_controls([layer("next_alarm")], resolve, NOW, NO_ALARM)[0].text == ""


def test_text_layer_passthrough_with_font_for_size():
    (spec,) = plan_controls([layer("text", text="hi", size=45)], resolve, NOW, CTX)
    assert (spec.kind, spec.text, spec.font) == ("label", "hi", "font45")


def test_image_and_ascii_layers_become_images():
    img, art = plan_controls([layer("image", src="builtin:black", fit="fill", opacity=0.4, x=5, y=6, w=7, h=8),
                              layer("ascii", src="m2")], resolve, NOW, CTX)
    assert (img.kind, img.texture, img.opacity, (img.x, img.y, img.w, img.h)) == ("image", "/m/black", 0.4,
                                                                                (5, 6, 7, 8))
    assert img.align == "fill" and img.color is None and img.text is None
    assert (art.kind, art.texture, art.align) == ("image", "/m/m2", "fit")


def test_order_preserved_and_missing_media_skipped():
    specs = plan_controls([layer("image", "a", src="m1"), layer("text", "b"), layer("image", "c", src="m3")],
                          resolve, NOW, CTX)
    assert [(s.kind, s.texture) for s in specs] == [("image", "/m/m1"), ("label", None), ("image", "/m/m3")]
    assert plan_controls([layer("image", src="gone")], lambda s: None, NOW, CTX) == []


def test_opacity_and_geometry_pass_through():
    specs = plan_controls([layer("text", x=11, y=22, w=333, h=44, opacity=0.25)], resolve, NOW, CTX)
    assert (specs[0].x, specs[0].y, specs[0].w, specs[0].h, specs[0].opacity) == (11, 22, 333, 44, 0.25)


def test_a_bad_layer_does_not_stop_the_others():
    bad = {"id": "bad", "type": "time"}
    specs = plan_controls([bad, layer("text", text="ok")], resolve, NOW, CTX)
    assert [s.text for s in specs] == ["ok"]


def test_plan_is_bounded_by_the_control_cap_keeping_the_first_layers():
    layers = [layer("time", "t%d" % i, show_seconds=True, h=200) for i in range(5)]       # 8 controls each
    plan = modes_custom._plan(layers, resolve, NOW, CTX, 20)
    assert len(plan.specs) == 16 and plan.truncated                 # two layers fit; a third would pass 20


def test_twenty_freeform_layers_with_time_layers_stay_below_the_default_cap():
    layers = [layer("time", "t%d" % i, format="12h", show_seconds=True, h=100, size=100) for i in range(20)]
    plan = modes_custom._plan(layers, resolve, NOW, CTX, modes_custom.MAX_CONTROLS)
    assert len(plan.specs) <= modes_custom.MAX_CONTROLS


# --- builtin media resolver -----------------------------------------------------------------------

def test_builtin_media_resolves_to_bundled_png():
    assert resolve_builtin("/addon", "builtin:black") == os.path.join("/addon", "resources", "media", "black.png")
    assert resolve_builtin("/addon", "builtin:digits/thin/colon").endswith(os.path.join("digits", "thin", "colon.png"))


@pytest.mark.parametrize("bad", ["builtin:../x", "builtin:digits/../../x", "builtin:/etc/passwd", "builtin:..",
                                 "builtin:a/..", "builtin:..\\x", "builtin:\\x", "builtin:", "builtin:C:/x",
                                 "builtin:a\x00b", "builtin:digits//x", "builtin:a/./b", "builtin:%2e%2e/x"])
def test_builtin_resolver_rejects_traversal_and_odd_names(bad):
    assert resolve_builtin("/addon", bad) is None


def test_non_builtin_ids_resolve_to_none_for_now():
    assert resolve_builtin("/addon", "m1") is None
    assert resolve_builtin("/addon", "") is None
    assert resolve_builtin("/addon", None) is None


def test_the_resolver_can_check_that_the_file_exists(tmp_path):
    media = tmp_path / "resources" / "media"
    media.mkdir(parents=True)
    (media / "black.png").write_bytes(b"x")
    resolver = make_resolver(str(tmp_path), check_exists=True)
    assert resolver("builtin:black") == str(media / "black.png")
    assert resolver("builtin:nothing") is None
    (media / "nothing.png").write_bytes(b"x")                       # the answer is remembered
    assert resolver("builtin:nothing") is None
    assert make_resolver(str(tmp_path))("builtin:nothing") == str(media / "nothing.png")


# --- select_layers --------------------------------------------------------------------------------

def test_select_layers_digital():
    layers, error = select_layers("digital", config.DEFAULT_CONFIG["aod"]["digital"],
                                  config.DEFAULT_CONFIG["aod"]["custom"], True)
    assert error is None
    assert layers == templates.digital_layers(config.DEFAULT_CONFIG["aod"]["digital"], True)
    assert [l["type"] for l in layers] == ["time", "date", "next_alarm"]


def test_select_layers_digital_without_next_alarm():
    layers, _ = select_layers("digital", config.DEFAULT_CONFIG["aod"]["digital"],
                              config.DEFAULT_CONFIG["aod"]["custom"], False)
    assert [l["type"] for l in layers] == ["time", "date"]


def test_select_layers_custom_template_and_freeform():
    custom = {"template": "clock", "params": {"size": "m"}, "layers": []}
    layers, error = select_layers("custom", config.DEFAULT_CONFIG["aod"]["digital"], custom, True)
    assert error is None and layers == templates.expand("clock", {"size": "m"})
    free = {"template": "freeform", "params": {}, "layers": [layer("text", "x")]}
    assert select_layers("custom", config.DEFAULT_CONFIG["aod"]["digital"], free, True)[0] == free["layers"]


def test_select_layers_falls_back_to_digital_when_the_template_params_are_stale():
    custom = {"template": "clock", "params": {"overlay": 0.5}, "layers": []}          # a key of another template
    layers, error = select_layers("custom", config.DEFAULT_CONFIG["aod"]["digital"], custom, True)
    assert layers == templates.digital_layers(config.DEFAULT_CONFIG["aod"]["digital"], True)
    assert error and "overlay" in error


def test_select_layers_falls_back_even_when_the_custom_section_is_garbage():
    layers, error = select_layers("custom", config.DEFAULT_CONFIG["aod"]["digital"], {}, True)
    assert layers and error


def test_select_layers_last_resort_is_the_default_digital_layout():
    layers, error = select_layers("digital", {"size": "huge"}, {}, True)
    assert layers == templates.digital_layers(config.DEFAULT_CONFIG["aod"]["digital"], True)
    assert error


def test_select_layers_does_not_alias_the_stored_layers():
    free = {"template": "freeform", "params": {}, "layers": [layer("text", "x")]}
    layers, _ = select_layers("custom", config.DEFAULT_CONFIG["aod"]["digital"], free, True)
    layers[0]["text"] = "changed"
    assert free["layers"][0]["text"] == "hi"


# --- LayerRenderer --------------------------------------------------------------------------------

class FakeControl:
    def __init__(self, spec, dx, dy):
        self.spec = spec
        self.position = (spec.x + dx, spec.y + dy)
        self.calls = []

    def setImage(self, path):
        self.calls.append(("setImage", path))

    def setLabel(self, label="", font=None, textColor=None, **kw):
        self.calls.append(("setLabel", label, font, textColor))

    def setColorDiffuse(self, color):
        self.calls.append(("setColorDiffuse", color))

    def setPosition(self, x, y):
        self.position = (x, y)
        self.calls.append(("setPosition", x, y))

    def named(self, name):
        return [c for c in self.calls if c[0] == name]


class FakeWindow:
    def __init__(self):
        self.controls = []
        self.added = 0
        self.removed = 0
        self.fail_add = set()

    def addControl(self, control):
        if control.spec.texture in self.fail_add or control.spec.text in self.fail_add:
            raise RuntimeError("addControl failed")
        self.added += 1
        self.controls.append(control)

    def removeControl(self, control):
        self.removed += 1
        self.controls.remove(control)

    def count(self, name):
        return sum(len(c.named(name)) for c in self.controls)


@pytest.fixture
def errors(monkeypatch):
    seen = []
    monkeypatch.setattr(log, "error", lambda *a: seen.append(a))
    monkeypatch.setattr(log, "warning", lambda *a: seen.append(a))
    return seen


@pytest.fixture
def win():
    return FakeWindow()


def renderer(win, **kw):
    return LayerRenderer(win, resolve, control_factory=FakeControl, **kw)


L = [layer("time", "t", h=200, align="center"), layer("date", "d", y=400), layer("image", "i", src="m1")]


def n_of(layers, now=NOW, ctx=CTX):
    return len(plan_controls(layers, resolve, now, ctx))


def test_apply_alone_draws_nothing_until_the_first_tick(win):
    r = renderer(win)
    r.apply(L)
    assert win.added == 0
    r.tick(NOW, CTX)
    assert win.added == n_of(L) == 7


def test_apply_same_layers_twice_does_not_rebuild(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    n = win.added
    r.apply(copy.deepcopy(L))
    r.tick(NOW, CTX)
    r.tick(NOW, CTX)
    assert win.added == n and win.removed == 0


def test_steady_tick_makes_no_kodi_calls(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    before = [list(c.calls) for c in win.controls]
    r.tick(NOW, CTX)
    assert [list(c.calls) for c in win.controls] == before and win.added == 7 and win.removed == 0


def test_the_renderer_keeps_its_own_copy_of_the_layers(win):
    r = renderer(win)
    mine = copy.deepcopy(L)
    r.apply(mine)
    mine[1]["text"] = "mutated"
    mine.append(layer("text", "late"))
    r.tick(NOW, CTX)
    assert win.added == 7


def test_seconds_tick_updates_textures_without_rebuilding(win):
    r = renderer(win)
    r.apply([layer("time", show_seconds=True, h=200)])
    r.tick(T(2026, 11, 16, 6, 30, 5), CTX)
    added = win.added
    r.tick(T(2026, 11, 16, 6, 30, 6), CTX)
    assert win.added == added and win.removed == 0 and win.count("setImage") == 1
    assert win.controls[-1].named("setImage") == [("setImage", "/m/digits/regular/6")]
    r.tick(T(2026, 11, 16, 6, 30, 10), CTX)                            # tens digit changes too
    assert win.count("setImage") == 3 and win.removed == 0


def test_12h_hour_rollover_changes_glyph_count_and_rebuilds(win):
    r = renderer(win)
    r.apply([layer("time", format="12h", h=200)])
    r.tick(T(2026, 11, 16, 9, 59), CTX)
    assert win.removed == 0
    r.tick(T(2026, 11, 16, 10, 0), CTX)
    assert win.removed > 0 and len(win.controls) == 6          # five digits/colon glyphs + label ("10:00")


def test_label_text_change_is_an_update_not_a_rebuild(win):
    r = renderer(win)
    r.apply([layer("date", format="dddd, d MMMM")])
    r.tick(T(2026, 11, 13, 23, 59), CTX)
    r.tick(T(2026, 11, 14, 0, 0), CTX)
    assert win.removed == 0 and win.controls[0].named("setLabel")[-1][1] == "Saturday, 14 November"


def test_apply_changed_layers_replaces_controls(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    n_first = len(win.controls)
    L2 = [layer("text", "x", text="other", x=300)]
    r.apply(L2)
    r.tick(NOW, CTX)
    assert win.removed == n_first and win.added == n_first + 1 and len(win.controls) == 1


def test_changed_color_or_opacity_or_texture_only_updates(win):
    r = renderer(win)
    r.apply([layer("text", "x", color="#FF0000"), layer("image", "i", src="m1")])
    r.tick(NOW, CTX)
    r.apply([layer("text", "x", color="#00FF00", opacity=0.5), layer("image", "i", src="m9", opacity=0.5)])
    r.tick(NOW, CTX)
    assert win.removed == 0 and win.added == 2
    text, image = win.controls
    assert text.named("setLabel")[-1][3] == "8000FF00"
    assert image.named("setImage") == [("setImage", "/m/m9")] and image.named("setColorDiffuse")[-1] == (
        "setColorDiffuse", "80FFFFFF")


def test_geometry_change_rebuilds(win):
    r = renderer(win)
    r.apply([layer("text", x=0)])
    r.tick(NOW, CTX)
    r.apply([layer("text", x=10)])
    r.tick(NOW, CTX)
    assert win.removed == 1 and win.added == 2 and win.controls[0].position == (10, 0)


def test_alpha_encodes_opacity_in_the_colour(win):
    r = renderer(win)
    r.apply([layer("text", color="#102030", opacity=0.4)])
    r.tick(NOW, CTX)
    assert win.controls[0].spec.color == "#102030" and win.controls[0].spec.opacity == 0.4
    assert modes_custom._argb("#102030", 0.4) == "66102030"
    assert modes_custom._argb(None, 1.0) == "FFFFFFFF"
    assert modes_custom._argb("#abcdef", 0.0) == "00ABCDEF"
    assert modes_custom._argb("#abcdef", 7) == "FFABCDEF"


def test_layer_cap_respected_by_renderer(win, errors):
    layers = [layer("time", "t%d" % i, show_seconds=True, h=100, size=100) for i in range(20)]
    r = renderer(win, max_controls=50)
    r.apply(layers)
    r.tick(NOW, CTX)
    assert len(win.controls) == 48                          # six layers of eight controls
    r.tick(NOW, CTX)
    assert len([e for e in errors if "limit" in e[0] or "limit" in str(e)]) == 1


def test_twenty_layers_render_in_full_under_the_default_cap(win):
    layers = [layer("text", "t%d" % i, text=str(i)) for i in range(20)]
    r = renderer(win)
    r.apply(layers)
    r.tick(NOW, CTX)
    assert len(win.controls) == 20


def test_burn_in_offset_moves_every_dynamic_control(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    r.set_offset(3, -2)
    assert len(win.controls) == len(r.specs) and win.controls
    assert all(c.position == (s.x + 3, s.y - 2) for c, s in zip(win.controls, r.specs))
    r.set_offset(0, 0)
    assert all(c.position == (s.x, s.y) for c, s in zip(win.controls, r.specs))


def test_set_offset_before_any_controls_is_remembered(win):
    r = renderer(win)
    r.set_offset(4, 5)
    r.apply(L)
    r.tick(NOW, CTX)
    assert all(c.position == (s.x + 4, s.y + 5) for c, s in zip(win.controls, r.specs))


def test_new_controls_created_after_offset_use_current_offset(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    r.set_offset(3, -2)
    r.apply([layer("text", "x", text="n", x=50, y=60)])
    r.tick(NOW, CTX)
    assert [c.position for c in win.controls] == [(53, 58)]
    r.tick(NOW, CTX)
    assert win.controls[0].position == (53, 58)                    # an update does not drop the shift


def test_a_tick_update_keeps_the_offset(win):
    r = renderer(win)
    r.apply([layer("time", show_seconds=True, h=200)])
    r.set_offset(2, 2)
    r.tick(T(2026, 11, 16, 6, 30, 5), CTX)
    r.tick(T(2026, 11, 16, 6, 30, 6), CTX)
    assert all(c.position == (s.x + 2, s.y + 2) for c, s in zip(win.controls, r.specs))


def test_set_offset_to_the_same_value_makes_no_calls(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    r.set_offset(1, 1)
    calls = win.count("setPosition")
    r.set_offset(1, 1)
    assert win.count("setPosition") == calls


def test_clear_removes_every_control_and_kills_the_renderer(win):
    r = renderer(win)
    r.set_dim(0.5)
    r.apply(L)
    r.tick(NOW, CTX)
    r.clear()
    assert win.controls == [] and win.removed == 8 and r.specs == []
    r.tick(NOW, CTX)
    r.apply(L)
    r.set_dim(0.5)
    r.set_offset(3, 3)
    r.tick(NOW, CTX)
    assert win.controls == [] and win.added == 8                  # a cleared renderer is dead


def test_a_tick_that_races_with_a_drop_leaves_no_controls(win):
    r = renderer(win)
    r.set_dim(0.6)
    r.apply(L)
    captured = r                                                    # the tick thread's reference
    r.clear()                                                       # the window dropped it meanwhile
    captured.tick(NOW, CTX)
    assert win.controls == [] and win.added == 0


def test_an_empty_layer_set_draws_nothing_even_with_a_dim_level(win):
    r = renderer(win)
    r.set_dim(0.6)
    r.apply([])
    r.tick(NOW, CTX)
    assert win.controls == [] and win.added == 0


def test_a_layer_set_with_no_resolvable_media_has_no_dim_overlay(win):
    r = LayerRenderer(win, lambda s: "/m/black" if s == "builtin:black" else None, control_factory=FakeControl)
    r.set_dim(0.6)
    r.apply([layer("image", src="gone")])
    r.tick(NOW, CTX)
    assert win.controls == []


def test_the_overlay_goes_away_when_the_last_layer_control_does(win):
    r = renderer(win)
    r.set_dim(0.6)
    r.apply([layer("text")])
    r.tick(NOW, CTX)
    assert len(win.controls) == 2
    r.apply([])
    r.tick(NOW, CTX)
    assert win.controls == []


def test_a_failed_label_update_is_retried_until_it_succeeds(win, errors):
    r = renderer(win)
    r.apply([layer("text", "a", text="one")])
    r.tick(NOW, CTX)
    control = win.controls[0]
    real, state = control.setLabel, {"fail": 2}

    def flaky(*a, **k):
        if state["fail"]:
            state["fail"] -= 1
            raise RuntimeError("setLabel failed")
        return real(*a, **k)

    control.setLabel = flaky
    r.apply([layer("text", "a", text="two", color="#FF0000")])
    r.tick(NOW, CTX)                                              # fails
    r.tick(NOW, CTX)                                              # fails again, same log line
    assert control.named("setLabel") == [] and len(errors) == 1
    r.tick(NOW, CTX)                                              # retried and applied
    assert control.named("setLabel") == [("setLabel", "two", "font45", "FFFF0000")]
    r.tick(NOW, CTX)
    assert len(control.named("setLabel")) == 1 and win.removed == 0


def test_a_failed_image_or_tint_update_is_retried(win, errors):
    r = renderer(win)
    r.apply([layer("image", "i", src="m1")])
    r.tick(NOW, CTX)
    control = win.controls[0]
    fails = {"setImage": 1, "setColorDiffuse": 1}
    for name in fails:
        real = getattr(control, name)

        def flaky(*a, _name=name, _real=real, **k):
            if fails[_name]:
                fails[_name] -= 1
                raise RuntimeError(_name + " failed")
            return _real(*a, **k)

        setattr(control, name, flaky)
    r.apply([layer("image", "i", src="m9", opacity=0.5)])
    r.tick(NOW, CTX)
    assert control.calls == [] and len(errors) == 2
    r.tick(NOW, CTX)
    assert control.calls == [("setImage", "/m/m9"), ("setColorDiffuse", "80FFFFFF")]
    r.tick(NOW, CTX)
    assert len(control.calls) == 2


def test_a_failed_move_is_retried_on_the_next_tick(win, errors):
    r = renderer(win)
    r.apply([layer("text", "a", text="one", x=10, y=20)])
    r.tick(NOW, CTX)
    control = win.controls[0]
    real, state = control.setPosition, {"fail": 1}

    def flaky(x, y):
        if state["fail"]:
            state["fail"] -= 1
            raise RuntimeError("setPosition failed")
        real(x, y)

    control.setPosition = flaky
    r.set_offset(3, 4)
    assert control.position == (10, 20) and len(errors) == 1
    r.tick(NOW, CTX)
    assert control.position == (13, 24)
    r.set_offset(3, 4)
    assert len(control.named("setPosition")) == 1                   # in sync: no more calls


def test_a_failed_move_is_also_retried_by_set_offset_itself(win):
    r = renderer(win)
    r.apply([layer("text", "a", text="one", x=10, y=20)])
    r.tick(NOW, CTX)
    control = win.controls[0]
    real, state = control.setPosition, {"fail": 1}

    def flaky(x, y):
        if state["fail"]:
            state["fail"] -= 1
            raise RuntimeError("setPosition failed")
        real(x, y)

    control.setPosition = flaky
    r.set_offset(3, 4)
    r.set_offset(3, 4)
    assert control.position == (13, 24)


def test_index_keyed_failures_are_forgotten_when_the_control_list_is_rebuilt(win, errors):
    win.fail_add = {"boom"}
    r = renderer(win)
    r.apply([layer("text", "a", text="boom")])
    r.tick(NOW, CTX)
    r.tick(NOW, CTX)
    assert len(errors) == 1
    r.apply([layer("text", "a", text="boom", x=5)])                 # a rebuild; the same index fails again
    r.tick(NOW, CTX)
    assert len(errors) == 2


def test_a_failing_control_does_not_stop_the_others(win, errors):
    win.fail_add = {"/m/digits/regular/3"}
    r = renderer(win)
    r.apply([layer("time", h=200), layer("text", "t", text="after")])
    r.tick(NOW, CTX)
    assert [c.spec.text for c in win.controls if c.spec.kind == "label"] == ["after"]
    assert len([c for c in win.controls if c.spec.kind == "image"]) == 4
    assert len(errors) == 1                                           # one rate-limited line
    r.tick(NOW, CTX)
    assert len(errors) == 1


def test_a_failing_update_does_not_stop_the_others_and_logs_once(win, errors):
    r = renderer(win)
    r.apply([layer("text", "a", text="one"), layer("text", "b", text="two")])
    r.tick(NOW, CTX)

    def boom(*a, **k):
        raise RuntimeError("setLabel failed")

    win.controls[0].setLabel = boom
    r.apply([layer("text", "a", text="ONE"), layer("text", "b", text="TWO")])
    r.tick(NOW, CTX)
    r.tick(NOW, CTX)
    assert win.controls[1].named("setLabel")[-1][1] == "TWO"
    assert len(errors) == 1


def test_a_failing_removal_does_not_block_the_rebuild(win, errors):
    r = renderer(win)
    r.apply([layer("text", "a", text="one"), layer("text", "b", text="two")])
    r.tick(NOW, CTX)
    first = win.controls[0]
    real = win.removeControl
    win.removeControl = lambda c: (_ for _ in ()).throw(RuntimeError("gone")) if c is first else real(c)
    r.apply([layer("text", "a", text="x", x=9)])
    r.tick(NOW, CTX)
    assert [c.spec.text for c in win.controls][-1] == "x"
    assert errors


def test_planning_errors_are_logged_once_per_layer(win, errors):
    r = renderer(win)
    r.apply([{"id": "bad", "type": "time"}, layer("text", "ok", text="fine")])
    r.tick(NOW, CTX)
    r.tick(NOW, CTX)
    assert [c.spec.text for c in win.controls] == ["fine"] and len(errors) == 1


def test_dim_overlay_is_the_topmost_control_and_follows_the_offset(win):
    r = renderer(win)
    r.set_dim(0.6)
    r.apply(L)
    r.tick(NOW, CTX)
    top = win.controls[-1]
    assert (top.spec.kind, top.spec.texture, top.spec.opacity) == ("image", "/m/black", 0.6)
    assert (top.spec.w, top.spec.h) == (1952, 1112) and top.spec.x < 0
    r.set_offset(3, 3)
    assert top.position == (top.spec.x + 3, top.spec.y + 3)
    r.set_dim(0.2)
    r.tick(NOW, CTX)
    assert win.removed == 0 and top.named("setColorDiffuse")[-1] == ("setColorDiffuse", "33000000")
    r.set_dim(0)
    r.tick(NOW, CTX)                                                # no overlay at all at dim 0
    assert win.removed == 8 and len(win.controls) == 7 and all(c.spec.texture != "/m/black" for c in win.controls)


def test_default_factory_builds_real_kodi_controls_lazily():
    import xbmcgui
    image = modes_custom.make_control(ControlSpec("image", 1, 2, 3, 4, "/t.png", None, None, "#FF0000", "fill", 0.5),
                                      10, 20)
    label = modes_custom.make_control(ControlSpec("label", 1, 2, 3, 4, None, "x", "font37", "#FF0000", "center",
                                                  1.0), 0, 0)
    assert isinstance(image, xbmcgui.ControlImage) and isinstance(label, xbmcgui.ControlLabel)


def test_module_does_not_import_xbmcgui_at_import_time():
    src = Path(modes_custom.__file__).read_text(encoding="utf-8")
    head = src.split("class LayerRenderer")[0]
    assert "import xbmcgui" not in head.replace("    import xbmcgui", "")


def test_every_builtin_sprite_the_planner_can_ask_for_ships_with_the_add_on():
    addon = str(Path(modes_custom.__file__).resolve().parents[3])
    resolver = make_resolver(addon, check_exists=True)
    for style in digits.DIGIT_STYLES:
        for char in digits.GLYPHS:
            assert resolver(digits.glyph_texture(char, style)), (style, char)
    assert resolver("builtin:black") and resolver("builtin:white")


# --- suspension while an alarm rings -------------------------------------------------------------------

def test_a_suspended_renderer_removes_every_control_and_draws_none(win):
    r = renderer(win)
    r.set_dim(0.6)
    r.apply(L)
    r.tick(NOW, CTX)
    assert win.controls
    r.set_suspended(True)
    assert win.controls == []                         # content and dim overlay are both gone
    r.tick(NOW, CTX)
    assert win.controls == [] and win.added == 8


def test_resuming_redraws_content_and_the_dim_overlay_on_the_next_tick(win):
    r = renderer(win)
    r.set_dim(0.6)
    r.apply(L)
    r.tick(NOW, CTX)
    first = [c.spec for c in win.controls]
    r.set_suspended(True)
    r.set_suspended(False)
    assert win.controls == []                         # nothing until a tick
    r.tick(NOW, CTX)
    assert [c.spec for c in win.controls] == first and win.controls[-1].spec.texture == "/m/black"


def test_suspending_twice_and_resuming_twice_is_harmless(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    r.set_suspended(True)
    r.set_suspended(True)
    r.set_suspended(False)
    r.set_suspended(False)
    r.tick(NOW, CTX)
    assert win.controls and win.removed == win.added - len(win.controls)


def test_offset_and_dim_changes_while_suspended_apply_on_resume(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    r.set_suspended(True)
    r.set_offset(4, 5)
    r.set_dim(0.3)
    r.apply(L)
    r.set_suspended(False)
    r.tick(NOW, CTX)
    assert win.controls[-1].spec.opacity == 0.3
    assert all(c.position == (c.spec.x + 4, c.spec.y + 5) for c in win.controls)


def test_a_failing_remove_while_suspending_does_not_raise(win, errors):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)

    def boom(control):
        raise RuntimeError("remove failed")

    win.removeControl = boom
    r.set_suspended(True)                             # logs, does not raise


def test_a_dead_renderer_ignores_suspension(win):
    r = renderer(win)
    r.apply(L)
    r.tick(NOW, CTX)
    r.clear()
    r.set_suspended(False)
    r.tick(NOW, CTX)
    assert win.controls == []


# --- label markup is neutralised on its way to Kodi (final review R2) ----------------------------------------------

def test_a_label_update_replaces_brackets_so_markup_cannot_reach_kodi(win):
    r = renderer(win)
    r.apply([layer("text", "x", text="plain")])
    r.tick(NOW, CTX)
    r.apply([layer("text", "x", text="[COLOR red]hi[/COLOR] $INFO[System.Time]")])
    r.tick(NOW, CTX)
    assert win.controls[0].named("setLabel")[-1][1] == "(COLOR red)hi(/COLOR) $INFO(System.Time)"


def test_the_control_factory_gets_neutralised_text_for_a_new_label(monkeypatch):
    import xbmcgui
    seen = []

    class Recorder:
        def __init__(self, x, y, w, h, label="", **kw):
            seen.append(label)

    monkeypatch.setattr(xbmcgui, "ControlLabel", Recorder)
    spec = ControlSpec("label", 1, 2, 3, 4, None, "[B]bold[/B] and $LOCALIZE[31000]", "font37", "#FF0000", "center", 1.0)
    modes_custom.make_control(spec, 0, 0)
    assert seen == ["(B)bold(/B) and $LOCALIZE(31000)"]
