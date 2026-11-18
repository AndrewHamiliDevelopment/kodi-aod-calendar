"""Task 24: what the web UI's Custom panel relies on from the server, checked against the real routes:
the preview path (`POST /api/aod/controls`) works for every template with default and non-default parameters, `expand`
refuses what the panel never sends (stale keys), and ASCII art uploaded as `ascii-<slug>.png` keeps that display name
(the picker tells art from photos by it)."""
from __future__ import annotations

import urllib.parse

import pytest

from resources.lib.aod import templates
from tests import blobs
from tests.test_api import aod_cfg, rig  # noqa: F401  (rig is a fixture)

NOW = "2026-11-16T06:30:05"


def _other(spec):
    """A value different from the default that the server accepts."""
    if spec["type"] == "select":
        return next(o for o in reversed(spec["options"]) if o != spec["default"])
    if spec["type"] == "color":
        return "#12AB34"
    if spec["type"] == "number":
        return spec["max"] if spec["default"] != spec["max"] else spec["min"]
    return "0123456789abcdef0123456789abcdef"        # media: any well-formed id (the preview does not look the file up)


def _controls(rig, name, params):
    cfg = aod_cfg("custom")
    cfg["custom"].update(template=name, params=params)
    return rig.post("/api/aod/controls", {"aod": cfg, "now": NOW})


@pytest.mark.parametrize("name", [t["name"] for t in templates.describe()])
def test_controls_work_for_every_template_with_default_and_changed_parameters(rig, name):  # noqa: F811
    info = next(t for t in templates.describe() if t["name"] == name)
    defaults = _controls(rig, name, {})
    assert defaults.status == 200, defaults.text
    assert defaults.json()["controls"], "the clock at least is always drawn"
    changed_params = {spec["key"]: _other(spec) for spec in info["params"]}
    changed = _controls(rig, name, changed_params)
    assert changed.status == 200, changed.text
    assert changed.json()["layers"] == templates.expand(name, changed_params)
    # every parameter on its own as well (what the form sends after one edit)
    for spec in info["params"]:
        one = _controls(rig, name, {spec["key"]: _other(spec)})
        assert one.status == 200, (name, spec["key"], one.text)


def test_a_chosen_picture_reaches_the_preview_for_each_media_parameter(rig):  # noqa: F811
    media_id = "0123456789abcdef0123456789abcdef"
    cases = [("image_clock", {"image": media_id}), ("corner", {"image": media_id}), ("ascii_clock", {"art": media_id}),
             ("split", {"media": media_id, "kind": "image"}), ("split", {"media": media_id, "kind": "ascii"})]
    for name, params in cases:
        answer = _controls(rig, name, params).json()
        assert "/api/media/" + media_id in [c["texture"] for c in answer["controls"]], (name, params)
        kinds = [layer["type"] for layer in answer["layers"] if layer.get("src") == media_id]
        expected = "ascii" if name == "ascii_clock" or params.get("kind") == "ascii" else "image"
        assert kinds == [expected], (name, params)
    # no picture: the clock alone, no image control for a missing id
    answer = _controls(rig, "image_clock", {"image": ""}).json()
    assert all("/api/media/" not in (c["texture"] or "") for c in answer["controls"])


def test_stale_parameters_are_refused_which_is_why_the_panel_drops_them(rig):  # noqa: F811
    assert _controls(rig, "clock", {"image": "x"}).status == 422
    refused = rig.post("/api/aod/expand", {"template": "clock", "params": {"image": "x"}})
    assert refused.status == 422 and refused.code() == "invalid" and "unknown param" in refused.message()
    ok = rig.post("/api/aod/expand", {"template": "split", "params": {"kind": "ascii"}})
    assert ok.status == 200 and ok.json()["layers"]


def test_ascii_uploads_keep_the_ascii_prefix_as_their_display_name(rig):  # noqa: F811
    for filename, shown in (("ascii-my-cat.png", "ascii-my-cat"), ("ascii-art.png", "ascii-art"),
                            ("ascii-" + "x" * 24 + ".png", "ascii-" + "x" * 24)):
        put = rig.request("PUT", "/api/media/" + urllib.parse.quote(filename), raw=blobs.png(), headers={"Content-Type": "image/png"})
        assert put.status == 201, put.text
        assert put.json()["name"] == shown
        assert put.json()["id"] != shown                  # stored under a generated id
    names = [entry["name"] for entry in rig.get("/api/media").json()]
    assert "ascii-my-cat" in names and all(name.startswith("ascii-") for name in names)


def test_hostile_file_names_come_back_as_plain_names(rig):  # noqa: F811
    for filename in ('<img src=x onerror=alert(1)>.png', '"><script>alert(1)<b>.png'):
        put = rig.request("PUT", "/api/media/" + urllib.parse.quote(filename, safe=""), raw=blobs.png(), headers={"Content-Type": "image/png"})
        assert put.status == 201, put.text
        assert put.json()["name"] == filename[:-4]       # data, not markup: the page only ever shows it with textContent
