"""aod.xml structure and the solid-color PNG assets."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

from resources.lib.aod import window

ROOT = Path(__file__).resolve().parents[1]
XML = ROOT / "resources" / "skins" / "Default" / "1080i" / "aod.xml"
MEDIA = ROOT / "resources" / "media"


def controls():
    tree = ET.parse(XML)
    return list(tree.getroot().iter("control"))


def by_id(cid):
    found = [c for c in controls() if c.get("id") == str(cid)]
    assert len(found) == 1, "control id %s must exist exactly once" % cid
    return found[0]


def order(cid):
    return [c.get("id") for c in controls()].index(str(cid))


def test_parses_as_a_window():
    assert ET.parse(XML).getroot().tag == "window"


def test_ids_exist_and_are_unique():
    ids = [c.get("id") for c in controls() if c.get("id")]
    assert len(ids) == len(set(ids))
    for cid in range(9000, 9005):
        assert str(cid) in ids


def test_top_level_is_one_group_9000_holding_everything():
    top = ET.parse(XML).getroot().find("controls")
    children = list(top)
    assert len(children) == 1
    root = children[0]
    assert root.get("type") == "group" and root.get("id") == "9000"
    assert {c.get("id") for c in root.iter("control") if c.get("id")} >= {"9001", "9002", "9003", "9004"}


def test_document_order_background_placeholder_dim_ringing():
    assert order(9001) < order(9002) < order(9004) < order(9003)


def test_ringing_group_is_conditional_on_the_ringing_property():
    group = by_id(9003)
    assert group.get("type") == "group"
    cond = group.find("visible")
    assert cond is not None
    assert "Window.Property(ringing)" in cond.text and "true" in cond.text


def test_background_and_dim_are_oversize_and_have_no_texture():
    for cid in (9001, 9004):
        c = by_id(cid)
        assert c.get("type") == "image"
        assert int(c.find("left").text) < 0 and int(c.find("top").text) < 0
        assert int(c.find("width").text) >= 1920 + 16
        assert int(c.find("height").text) >= 1080 + 16
        assert c.find("texture") is None


def test_window_constants_exist_in_the_xml():
    for cid in (window.ID_ROOT, window.ID_BACKGROUND, window.ID_PLACEHOLDER, window.ID_DIM,
                window.ID_RINGING):
        by_id(cid)


def test_solid_pngs():
    for name, rgb in (("white.png", (255, 255, 255)), ("black.png", (0, 0, 0))):
        im = Image.open(MEDIA / name).convert("RGBA")
        assert im.size == (4, 4)
        assert im.tobytes() == bytes(rgb + (255,)) * 16
