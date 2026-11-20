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
    groups = root.find("section").find("category").findall("group")
    assert [g.get("label") for g in groups] == ["30009", "30016", "30017", "30018", "30027"]   # Web UI, Alarm screen, Display, Music, Troubleshooting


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


# --- ringing key actions (Task 17) -----------------------------------------------------------------

def ringing_setting(sid):
    root = ET.parse(SETTINGS).getroot()
    found = [s for s in root.iter("setting") if s.get("id") == sid]
    assert len(found) == 1
    return found[0]


def po_strings():
    text = PO.read_text(encoding="utf-8")
    return dict(re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', text))


import pytest  # noqa: E402


@pytest.mark.parametrize("sid,default", [("ringing_ok_action", "snooze"), ("ringing_back_action", "dismiss")])
def test_ringing_action_settings_are_selects_with_the_right_defaults(sid, default):
    s = ringing_setting(sid)
    assert s.get("type") == "string"
    assert s.findtext("default") == default
    assert s.findtext("level") == "0"
    assert [o.text for o in s.find("constraints").find("options").findall("option")] == ["snooze", "dismiss"]
    assert s.find("control").get("type") == "list" and s.find("control").get("format") == "string"


def test_ringing_settings_labels_exist_and_old_ids_are_untouched():
    strings = po_strings()
    assert strings["30000"] == "General"
    assert strings["30001"].startswith("Open the clock after")
    for sid in ("ringing_ok_action", "ringing_back_action"):
        s = ringing_setting(sid)
        ids = [s.get("label"), s.get("help"), s.find("control").findtext("heading")]
        ids += [o.get("label") for o in s.find("constraints").find("options").findall("option")]
        assert all(i and i in strings and 30003 <= int(i) < 31000 for i in ids)


def test_string_ids_are_unique():
    ids = re.findall(r'^msgctxt "#(\d+)"', PO.read_text(encoding="utf-8"), re.M)
    assert len(ids) == len(set(ids))


# --- music playback (Task 24b) ------------------------------------------------------------------------------

from resources.lib.aod.music_settings import DEFAULTS, MusicSettings  # noqa: E402

MUSIC = {"aod_during_music": "false", "music_show_now_playing": "true", "music_show_cover_art": "false"}


@pytest.mark.parametrize("sid,default", sorted(MUSIC.items()))
def test_music_settings_are_toggles_with_the_documented_defaults(sid, default):
    s = ringing_setting(sid)
    assert s.get("type") == "boolean" and s.findtext("default") == default and s.findtext("level") == "0"
    assert s.find("control").get("type") == "toggle"
    strings = po_strings()
    assert s.get("label") in strings and s.get("help") in strings and len(strings[s.get("help")]) > 40


def test_music_defaults_in_the_code_match_settings_xml():
    assert {k: str(v).lower() for k, v in DEFAULTS.items()} == MUSIC
    assert MusicSettings().KEYS == tuple(MUSIC)


def test_the_music_group_is_in_the_display_category_after_the_existing_groups():
    root = ET.parse(SETTINGS).getroot()
    (category,) = root.find("section").findall("category")
    group = [g for g in category.findall("group") if g.get("label") == "30018"][0]
    assert group.get("label") == "30018" and po_strings()["30018"] == "Music playback"
    assert [s.get("id") for s in group.findall("setting")] == list(MUSIC)


def test_existing_string_ids_are_not_renumbered():
    strings = po_strings()
    assert strings["30016"] == "Alarm screen" and strings["30017"] == "Display"


# --- web UI allowed host names (Task 25b) -------------------------------------------------------------------

def test_allowed_hosts_setting_is_an_empty_string_in_the_web_ui_group_with_a_label_and_help():
    s = ringing_setting("web_ui_allowed_hosts")
    assert s.get("type") == "string" and s.findtext("default") == "" and s.findtext("level") == "0"
    assert s.find("control").get("type") == "edit" and s.find("control").get("format") == "string"
    strings = po_strings()
    assert (s.get("label"), s.get("help"), s.find("control").findtext("heading")) == ("30030", "30031", "30030")
    assert strings["30030"] == "Extra host names for the web UI"
    assert "not the box's hostname, add it here" in strings["30031"]
    root = ET.parse(SETTINGS).getroot()
    web = [g for g in root.iter("group") if g.get("label") == "30009"][0]
    assert [x.get("id") for x in web.findall("setting")] == ["web_ui_enabled", "web_ui_port", "web_ui_password", "web_ui_allowed_hosts"]


def test_the_service_default_for_the_allowed_hosts_matches_settings_xml():
    import service
    assert service.ALLOWED_HOSTS_KEY == "web_ui_allowed_hosts"
    assert ringing_setting(service.ALLOWED_HOSTS_KEY).findtext("default") == ""


def test_every_string_setting_with_an_empty_default_allows_empty():
    """Kodi (CSettingString::Deserialize) drops a `type="string"` setting whose default is empty unless
    `<constraints><allowempty>true</allowempty></constraints>` is present: the field vanishes from the dialog and kodi.log
    fills with "error reading the default value" lines. The Kodi stubs cannot show this, so check the structure."""
    root = ET.parse(SETTINGS).getroot()
    strings = [s for s in root.iter("setting") if s.get("type") == "string"]
    assert {s.get("id") for s in strings} >= {"web_ui_password", "web_ui_allowed_hosts"}
    for s in strings:
        if (s.findtext("default") or "").strip():
            continue
        constraints = s.find("constraints")
        allow = constraints.findtext("allowempty") if constraints is not None else None
        assert allow == "true", (
            "string setting %r has an empty default but no <constraints><allowempty>true</allowempty></constraints>: "
            "Kodi would not show it in the settings dialog" % s.get("id"))
