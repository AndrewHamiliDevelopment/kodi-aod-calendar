"""aod.xml structure and the solid-color PNG assets."""
from __future__ import annotations

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

from resources.lib.aod import modes_calendar, window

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
    for cid in (9000, 9001, 9003, 9004) + tuple(range(9100, 9107)):
        assert str(cid) in ids
    assert "9002" not in ids                                 # the Task 12 placeholder label is gone


def test_top_level_is_one_group_9000_holding_everything():
    top = ET.parse(XML).getroot().find("controls")
    children = list(top)
    assert len(children) == 1
    root = children[0]
    assert root.get("type") == "group" and root.get("id") == "9000"
    assert {c.get("id") for c in root.iter("control") if c.get("id")} >= {"9001", "9003", "9004"}


def test_document_order_background_dim_ringing():
    assert order(9001) < order(9004) < order(9003)


def test_analog_group_sits_between_the_background_and_the_dim_overlay_inside_the_root():
    assert order(9001) < order(9100) < order(9101) < order(9102) < order(9103) < order(9104) \
        < order(9105) < order(9106) < order(9004)
    root = by_id(9000)
    assert "9100" in [c.get("id") for c in root.findall("control")]                       # shifted with the root by burn-in protection


def test_analog_group_is_conditional_on_the_analog_mode():
    group = by_id(9100)
    assert group.get("type") == "group"
    assert group.find("visible").text == "String.IsEqual(Window.Property(mode),analog)"
    assert {c.get("id") for c in group.iter("control") if c.get("id")} == {
        "9100", "9101", "9102", "9103", "9104", "9105", "9106"}


def test_the_xml_holds_no_label_for_digital_or_custom_mode():
    """Those modes are drawn by the layer renderer with addControl; the only XML labels belong to analog,
    calendar and the ringing banner."""
    root = by_id(9000)
    top_level = [c.get("id") for c in root.findall("control")]
    assert top_level == ["9001", "9100", "9200", "9400", "9004", "9003"]


def test_analog_layers_are_centred_1080_squares():
    for cid in (9101, 9102, 9103, 9104, 9105):
        c = by_id(cid)
        assert c.get("type") == "image"
        assert [int(c.find(t).text) for t in ("left", "top", "width", "height")] == [420, 0, 1080, 1080]
        assert c.find("aspectratio").text == "keep"
        assert c.find("texture") is None


def test_analog_date_label():
    c = by_id(9106)
    assert c.get("type") == "label"
    assert [int(c.find(t).text) for t in ("left", "top", "width", "height")] == [560, 650, 800, 70]
    assert c.find("align").text == "center"
    assert c.find("font").text == "font45"
    assert c.find("textcolor").text == "FFFFFFFF"


def test_the_dim_overlay_is_hidden_in_the_layer_modes():
    """Digital and custom are dimmed by the renderer's own overlay (its controls sit above 9004)."""
    cond = by_id(9004).find("visible").text
    assert cond == ("!String.IsEqual(Window.Property(mode),digital) + "
                    "!String.IsEqual(Window.Property(mode),custom)")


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
    for cid in (window.ID_ROOT, window.ID_BACKGROUND, window.ID_DIM,
                window.ID_RINGING, window.ID_ANALOG, window.ID_ANALOG_DIAL, window.ID_ANALOG_HOUR,
                window.ID_ANALOG_MINUTE, window.ID_ANALOG_SECOND, window.ID_ANALOG_CAP,
                window.ID_ANALOG_DATE):
        by_id(cid)


def test_analog_id_constants():
    assert (window.ID_ANALOG, window.ID_ANALOG_DIAL, window.ID_ANALOG_HOUR, window.ID_ANALOG_MINUTE,
            window.ID_ANALOG_SECOND, window.ID_ANALOG_CAP, window.ID_ANALOG_DATE) == tuple(range(9100, 9107))


def test_solid_pngs():
    for name, rgb in (("white.png", (255, 255, 255)), ("black.png", (0, 0, 0))):
        with Image.open(MEDIA / name) as raw:
            im = raw.convert("RGBA")
        assert im.size == (4, 4)
        assert im.tobytes() == bytes(rgb + (255,)) * 16


def test_analog_date_label_is_clear_of_every_dial_mark():
    label = by_id(9106)
    dial = by_id(9101)
    left, top, width, height = [int(label.find(t).text) for t in ("left", "top", "width", "height")]
    left -= int(dial.find("left").text)                      # into the dial image's own coordinates
    top -= int(dial.find("top").text)
    for face in ("classic", "minimal", "bold"):
        with Image.open(MEDIA / "analog" / face / "dial.png") as raw:
            alpha = raw.convert("RGBA").getchannel("A")
        assert alpha.crop((left, top, left + width, top + height)).getbbox() is None, face


# --- calendar group --------------------------------------------------------------------------

TOOL = ROOT / "tools" / "generate_calendar_xml.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("generate_calendar_xml", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rect(c):
    return tuple(int(c.find(t).text) for t in ("left", "top", "width", "height"))


def calendar_ids():
    return [c.get("id") for c in by_id(9200).iter("control") if c.get("id")]


def test_calendar_group_sits_after_analog_and_before_the_dim_overlay_inside_the_root():
    assert order(9100) < order(9106) < order(9200) < order(9201) < order(9332) < order(9004)
    assert "9200" in [c.get("id") for c in by_id(9000).findall("control")]


def test_calendar_group_is_conditional_on_the_calendar_mode():
    group = by_id(9200)
    assert group.get("type") == "group"
    assert group.find("visible").text == "String.IsEqual(Window.Property(mode),calendar)"


def test_calendar_group_holds_exactly_the_expected_ids():
    expected = ({9200, 9201, 9270, 9330, 9331, 9332} | set(range(9202, 9209)) | set(range(9210, 9252))
                | set(range(9260, 9266)) | set(range(9280, 9322)))
    ids = calendar_ids()
    assert len(ids) == len(set(ids))
    assert {int(i) for i in ids} == expected


def test_calendar_id_constants_match_the_xml_and_window():
    m = modes_calendar
    assert (window.ID_CALENDAR, window.ID_CALENDAR_MONTH, window.ID_CALENDAR_WEEKDAY_FIRST,
            window.ID_CALENDAR_DAY_FIRST, window.ID_CALENDAR_WEEK_FIRST, window.ID_CALENDAR_TODAY,
            window.ID_CALENDAR_MARKER_FIRST, window.ID_CALENDAR_TIME, window.ID_CALENDAR_DATE,
            window.ID_CALENDAR_NEXT) == (m.ID_GROUP, m.ID_MONTH, m.ID_WEEKDAY_FIRST, m.ID_DAY_FIRST,
                                         m.ID_WEEK_FIRST, m.ID_TODAY, m.ID_MARKER_FIRST, m.ID_TIME, m.ID_DATE,
                                         m.ID_NEXT)
    for cid in (m.ID_GROUP, m.ID_MONTH, m.ID_WEEKDAY_FIRST, m.ID_WEEKDAY_FIRST + 6, m.ID_DAY_FIRST,
                m.ID_DAY_FIRST + 41, m.ID_WEEK_FIRST, m.ID_WEEK_FIRST + 5, m.ID_TODAY, m.ID_MARKER_FIRST,
                m.ID_MARKER_FIRST + 41, m.ID_TIME, m.ID_DATE, m.ID_NEXT):
        by_id(cid)


def test_calendar_headers_and_fonts():
    month = by_id(9201)
    assert month.get("type") == "label" and rect(month) == (170, 110, 980, 80)
    assert month.find("font").text == "font60" and month.find("align").text == "left"
    for i in range(7):
        c = by_id(9202 + i)
        assert c.get("type") == "label" and rect(c) == (170 + 140 * i, 200, 140, 60)
    for cid, font in ((9330, "font_clock"), (9331, "font45"), (9332, "font37")):
        assert by_id(cid).find("font").text == font and by_id(cid).find("align").text == "center"
    assert rect(by_id(9330)) == (1260, 340, 564, 110)
    assert rect(by_id(9331)) == (1260, 470, 564, 70)
    assert rect(by_id(9332)) == (1260, 560, 564, 60)


def test_calendar_grid_geometry():
    for i in range(42):
        row, col = divmod(i, 7)
        left, top = 170 + 140 * col, 270 + 110 * row
        day = by_id(9210 + i)
        assert day.get("type") == "label" and rect(day) == (left, top, 140, 80)
        assert day.find("align").text == "center" and day.find("aligny").text == "center"
        assert day.find("font").text == "font45" and day.find("textcolor").text == "FFFFFFFF"
        marker = by_id(9280 + i)
        assert marker.get("type") == "image" and rect(marker) == (left + 64, top + 82, 12, 12)
        assert modes_calendar.today_position(i) == (left + 10, top)
    for r in range(6):
        week = by_id(9260 + r)
        assert rect(week) == (96, 270 + 110 * r, 70, 80)
        assert week.find("font").text == "font37" and week.find("align").text == "right"
        assert week.find("textcolor").text == "88FFFFFF"
    today = by_id(9270)
    assert today.get("type") == "image" and rect(today)[2:] == (120, 80)


def test_calendar_controls_stay_inside_the_strict_safe_area():
    # Safe area x 96..1824, y 54..1026 in 1920x1080 coordinates, no burn-in tolerance.
    for c in by_id(9200).iter("control"):
        if c.get("id") == "9200":
            continue
        left, top, width, height = rect(c)
        assert left >= 96 and top >= 54, c.get("id")
        assert left + width <= 1824 and top + height <= 1026, c.get("id")


def test_generator_output_is_embedded_verbatim_and_between_the_markers():
    text = XML.read_text(encoding="utf-8")
    group = load_tool().render_group()
    assert group in text
    begin, end = text.index("<!-- calendar:begin -->"), text.index("<!-- calendar:end -->")
    assert begin < text.index(group) < end


def test_generator_rewrite_is_idempotent():
    tool = load_tool()
    text = XML.read_text(encoding="utf-8")
    assert tool.rewrite(text) == text


# --- ringing group (Task 17) -------------------------------------------------------------------------

RINGING_IDS = (9010, 9011, 9012, 9013, 9014)


def test_the_ringing_group_holds_the_panel_banner_label_and_two_buttons():
    group = by_id(9003)
    assert [c.get("id") for c in group.findall("control")] == [str(i) for i in RINGING_IDS]
    types = [c.get("type") for c in group.findall("control")]
    assert types == ["image", "label", "label", "button", "button"]


def test_ringing_group_is_the_last_control_so_it_is_drawn_above_everything_in_the_xml():
    ids = [c.get("id") for c in controls()]
    assert ids[-6:] == ["9003"] + [str(i) for i in RINGING_IDS]
    assert order(9004) < order(9003)


def test_ringing_ids_match_the_window_constants():
    assert (window.ID_RINGING_PANEL, window.ID_RINGING_BANNER, window.ID_RINGING_LABEL, window.ID_SNOOZE,
            window.ID_DISMISS) == RINGING_IDS


def test_the_buttons_are_labelled_side_by_side_and_navigate_to_each_other():
    snooze, dismiss = by_id(9013), by_id(9014)
    assert snooze.find("label").text == "Snooze" and dismiss.find("label").text == "Dismiss"
    sl, st, sw, sh = rect(snooze)
    dl, dt, dw, dh = rect(dismiss)
    assert st == dt and sh == dh and sl + sw <= dl                           # side by side, same row
    assert snooze.find("onright").text == "9014" and snooze.find("onleft").text == "9014"
    assert dismiss.find("onright").text == "9013" and dismiss.find("onleft").text == "9013"
    for b in (snooze, dismiss):
        assert b.find("focusedcolor") is not None and b.find("textcolor") is not None


def test_the_ringing_ui_fits_on_the_screen_and_the_panel_covers_the_buttons():
    panel = rect(by_id(9010))
    assert 0 <= panel[0] and panel[0] + panel[2] <= 1920 and 0 <= panel[1] and panel[1] + panel[3] <= 1080
    for cid in (9011, 9012, 9013, 9014):
        l, t, w, h = rect(by_id(cid))
        assert panel[0] <= l and l + w <= panel[0] + panel[2] and panel[1] <= t and t + h <= panel[1] + panel[3]


def test_the_alarm_label_shows_the_ringing_label_property():
    assert "Window.Property(ringing_label)" in by_id(9012).find("label").text


def test_no_ringing_control_has_its_own_visibility_so_the_group_decides():
    for cid in RINGING_IDS:
        assert by_id(cid).find("visible") is None


# --- music band group (Task 24b) ---------------------------------------------------------------------------

from resources.lib.aod import music_band  # noqa: E402

BAND_IDS = (9400, 9401, 9402, 9403)


def test_band_group_holds_the_cover_and_two_labels_in_order():
    group = by_id(9400)
    assert group.get("type") == "group"
    assert [(c.get("id"), c.get("type")) for c in group.findall("control")] == [
        ("9401", "image"), ("9402", "label"), ("9403", "label")]
    assert "9400" in [c.get("id") for c in by_id(9000).findall("control")]      # shifted with the root by burn-in


def test_band_ids_are_unique_and_match_the_constants():
    ids = [c.get("id") for c in controls() if c.get("id")]
    assert len(ids) == len(set(ids))
    assert (music_band.ID_GROUP, music_band.ID_COVER, music_band.ID_TITLE, music_band.ID_LINE) == BAND_IDS
    for cid in BAND_IDS:
        by_id(cid)


def test_band_sits_after_the_calendar_and_before_the_dim_overlay_and_the_ringing_group():
    assert order(9332) < order(9400) < order(9401) < order(9402) < order(9403) < order(9004) < order(9003)


def test_band_group_is_hidden_while_ringing_and_when_there_is_no_data():
    cond = by_id(9400).find("visible").text
    assert "String.IsEqual(Window.Property(music_band),true)" in cond
    assert "!String.IsEqual(Window.Property(ringing),true)" in cond


def test_the_cover_is_visible_only_with_the_cover_property_and_the_labels_do_not_scroll():
    assert by_id(9401).find("visible").text == "String.IsEqual(Window.Property(music_cover),true)"
    for cid in (9402, 9403):
        assert by_id(cid).find("scroll").text == "false"
        assert by_id(cid).find("label").text in (None, "")
        assert by_id(cid).find("font").text in ("font37", "font45")


def test_band_geometry_matches_the_controller_constants():
    m = music_band
    assert rect(by_id(9401)) == (m.COVER_LEFT, m.COVER_TOP, m.COVER_SIZE, m.COVER_SIZE)
    assert rect(by_id(9402)) == (m.TEXT_LEFT_WITH_COVER, m.TITLE_TOP, m.TEXT_WIDTH, m.LINE_HEIGHT)
    assert rect(by_id(9403)) == (m.TEXT_LEFT_WITH_COVER, m.LINE_TOP, m.TEXT_WIDTH, m.LINE_HEIGHT)


def test_band_stays_inside_the_strict_safe_area_in_both_text_positions_and_below_y_930():
    for c in by_id(9400).iter("control"):
        if c.get("id") == "9400":
            continue
        left, top, width, height = rect(c)
        for x in ({left, music_band.TEXT_LEFT} if c.get("type") == "label" else {left}):
            assert x >= 96 and top >= 930, c.get("id")
            assert x + width <= 1824 and top + height <= 1026, c.get("id")


def test_band_starts_below_the_calendar_grid():
    grid_bottom = max(rect(c)[1] + rect(c)[3] for c in by_id(9200).iter("control") if c.get("id") != "9200")
    assert grid_bottom <= music_band.COVER_TOP


def band_rects():
    """The cover and the text boxes in both of their positions (with and without the cover), in screen pixels."""
    out = [rect(by_id(9401))]
    for cid in (9402, 9403):
        left, top, width, height = rect(by_id(cid))
        out += [(left, top, width, height), (music_band.TEXT_LEFT, top, width, height)]
    return out


def test_band_does_not_overlap_the_opaque_pixels_of_the_analog_dial_for_the_shipped_faces():
    faces = sorted(p.name for p in (MEDIA / "analog").iterdir() if (p / "dial.png").is_file())
    assert {"classic", "minimal", "bold"} <= set(faces)
    dial = rect(by_id(9101))                                  # the dial image is drawn at (420, 0), 1080x1080, keep
    for face in faces:
        with Image.open(MEDIA / "analog" / face / "dial.png") as raw:
            alpha = raw.convert("RGBA").getchannel("A")
        scale = dial[2] / alpha.size[0]
        for left, top, width, height in band_rects():
            x0, y0 = (left - dial[0]) / scale, (top - dial[1]) / scale
            x1, y1 = x0 + width / scale, y0 + height / scale
            box = (max(0, int(x0)), max(0, int(y0)), min(alpha.size[0], int(x1) + 1), min(alpha.size[1], int(y1) + 1))
            if box[0] >= box[2] or box[1] >= box[3]:
                continue                                       # the box lies left of the dial image altogether
            assert alpha.crop(box).getbbox() is None, (face, (left, top, width, height))


def test_text_does_not_run_into_the_cover():
    m = music_band
    assert m.TEXT_LEFT_WITH_COVER >= m.COVER_LEFT + m.COVER_SIZE
