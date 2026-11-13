import xml.etree.ElementTree as ET
from pathlib import Path

ADDON_XML = Path(__file__).resolve().parents[1] / "addon.xml"


def test_addon_xml():
    root = ET.parse(ADDON_XML).getroot()
    assert root.get("id") == "service.alarmclock"
    points = {e.get("point"): e.get("library") for e in root.iter("extension")}
    assert points["xbmc.service"] == "service.py"
    assert points["xbmc.python.script"] == "default.py"
    assert root.find(".//license").text == "GPL-2.0-or-later"
    provides = root.find(".//extension[@point='xbmc.python.script']/provides")
    assert provides is not None and provides.text == "executable"
    python = [r for r in root.iter("import") if r.get("addon") == "xbmc.python"]
    assert python and python[0].get("version") == "3.0.0"
