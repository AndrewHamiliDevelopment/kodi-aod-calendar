"""settings.xml and strings.po stay in step: every id used is defined, ids are unique, none is left unused."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "resources" / "settings.xml"
STRINGS_PO = ROOT / "resources" / "language" / "resource.language.en_gb" / "strings.po"

# String ids that are defined on purpose without being referenced from settings.xml or Python code.
# Add an id here only with a comment saying where it is used (for example addon.xml or a skin).
ALLOWED_UNREFERENCED = {}


def po_ids():
    return re.findall(r'^msgctxt "#(\d+)"', STRINGS_PO.read_text(encoding="utf-8"), re.M)


def settings_ids():
    used = set()
    for el in ET.parse(SETTINGS).getroot().iter():
        for attr in ("label", "help"):
            value = el.get(attr)
            if value is not None and value.isdigit():
                used.add(value)
    return used


def test_settings_labels_all_defined():
    ids = set(re.findall(r'label="(\d+)"', SETTINGS.read_text(encoding="utf-8")))
    ids |= set(re.findall(r'help="(\d+)"', SETTINGS.read_text(encoding="utf-8")))
    assert ids
    po = STRINGS_PO.read_text(encoding="utf-8")
    assert all('msgctxt "#%s"' % i in po for i in ids), sorted(i for i in ids if 'msgctxt "#%s"' % i not in po)


def test_every_id_used_in_settings_xml_is_defined_including_headings():
    text = SETTINGS.read_text(encoding="utf-8")
    numbers = set(re.findall(r"\b(3\d{4})\b", text))      # labels, helps, <heading> and option labels
    assert numbers and numbers <= set(po_ids())


def test_string_ids_are_unique():
    ids = po_ids()
    assert len(ids) == len(set(ids))


def test_every_string_id_is_referenced_or_explicitly_allowed():
    code = ""
    for path in list(ROOT.glob("*.py")) + list((ROOT / "resources").rglob("*.py")):
        code += path.read_text(encoding="utf-8")
    used = set(re.findall(r"\b(3\d{4})\b", SETTINGS.read_text(encoding="utf-8")))
    used |= set(re.findall(r"\b(3\d{4})\b", code))
    unreferenced = set(po_ids()) - used - set(ALLOWED_UNREFERENCED)
    assert not unreferenced, "strings.po ids nobody uses: %s" % sorted(unreferenced)


def test_the_allow_list_has_no_stale_entries():
    assert set(ALLOWED_UNREFERENCED) <= set(po_ids())
