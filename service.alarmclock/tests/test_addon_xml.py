import xml.etree.ElementTree as ET
from pathlib import Path

ADDON_XML = Path(__file__).resolve().parents[1] / "addon.xml"


def test_addon_xml():
    root = ET.parse(ADDON_XML).getroot()
    assert root.get("id") == "service.alarmclock"
    points = {e.get("point"): e.get("library") for e in root.iter("extension")}
    assert points["xbmc.service"] == "service.py"
    assert points["xbmc.python.script"] == "default.py"
    assert points["xbmc.ui.screensaver"] == "screensaver.py"
    assert root.find(".//license").text == "GPL-2.0-or-later"
    provides = root.find(".//extension[@point='xbmc.python.script']/provides")
    assert provides is not None and provides.text == "executable"
    python = [r for r in root.iter("import") if r.get("addon") == "xbmc.python"]
    assert python and python[0].get("version") == "3.0.0"


def test_every_extension_library_exists_next_to_addon_xml():
    root = ET.parse(ADDON_XML).getroot()
    points = {e.get("point"): e.get("library") for e in root.iter("extension") if e.get("library")}
    assert set(points) == {"xbmc.service", "xbmc.python.script", "xbmc.ui.screensaver"}
    for library in points.values():
        assert (ADDON_XML.parent / library).is_file(), library


def test_the_screensaver_point_has_no_stray_children_and_keeps_the_metadata():
    root = ET.parse(ADDON_XML).getroot()
    (saver,) = [e for e in root.iter("extension") if e.get("point") == "xbmc.ui.screensaver"]
    assert len(list(saver)) == 0
    assert root.find(".//extension[@point='xbmc.addon.metadata']/summary") is not None
