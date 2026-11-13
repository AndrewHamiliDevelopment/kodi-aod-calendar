"""settings.xml and strings.po for the one setting this task adds."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "resources" / "settings.xml"
PO = ROOT / "resources" / "language" / "resource.language.en_gb" / "strings.po"


def setting():
    root = ET.parse(SETTINGS).getroot()
    found = [s for s in root.iter("setting") if s.get("id") == "auto_open_idle_minutes"]
    assert len(found) == 1
    return found[0]


def test_settings_schema_and_structure():
    root = ET.parse(SETTINGS).getroot()
    assert root.tag == "settings" and root.get("version") == "1"
    assert len(root.findall("section")) == 1
    assert len(root.find("section").findall("category")) == 1
    assert len(root.find("section").find("category").findall("group")) == 1


def test_auto_open_setting_definition():
    s = setting()
    assert s.get("type") == "integer"
    assert s.findtext("default") == "0"
    assert s.findtext("level") == "0"
    c = s.find("constraints")
    assert (c.findtext("minimum"), c.findtext("maximum"), c.findtext("step")) == ("0", "720", "1")
    assert s.find("control").get("type") == "slider"


def test_every_label_and_help_id_exists_in_strings_po():
    ids = set(re.findall(r'^msgctxt "#(\d+)"', PO.read_text(encoding="utf-8"), re.M))
    used = set()
    for el in ET.parse(SETTINGS).getroot().iter():
        for attr in ("label", "help"):
            v = el.get(attr)
            if v is not None and v.isdigit():
                used.add(v)
    assert {"30000", "30001", "30002"} <= used
    assert used <= ids
    assert all(30000 <= int(i) < 31000 for i in used)
