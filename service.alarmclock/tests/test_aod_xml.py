"""aod.xml structure and the solid-color PNG assets."""
from __future__ import annotations

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

from resources.lib.aod import calendar_geometry, calendar_layout, modes_calendar, window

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
    assert top_level == ["9001", "9100", "9200", "9400", "9410", "9004", "9003"]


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


def expected_calendar_ids():
    g = calendar_geometry
    ids = {g.ID_GROUP, g.ID_MONTH_GROUP, g.ID_DAY_GROUP, g.ID_WEEK_GROUP, g.ID_HINT_GROUP, g.ID_HINT_BG, g.ID_HINT}
    ids |= {g.M_TITLE, g.M_TIME, g.M_DATE, g.M_NEXT, g.M_TODAY, g.M_STAMP}
    ids |= set(range(g.M_WEEKDAY_FIRST, g.M_WEEKDAY_FIRST + 7)) | set(range(g.M_WEEK_FIRST, g.M_WEEK_FIRST + 6))
    for first in (g.M_KEY_IMG_FIRST, g.M_KEY_LBL_FIRST):
        ids |= set(range(first, first + g.KEY_MAX))
    for first in (g.M_BOX_FIRST, g.M_NUM_FIRST, g.M_PLUS_FIRST, g.M_MARK_FIRST):
        ids |= set(range(first, first + g.CELLS))
    for first in (g.M_PILL_IMG_FIRST, g.M_PILL_LBL_FIRST):
        ids |= set(range(first, first + g.CELLS * g.MONTH_CAP))
    ids |= {g.D_TIME, g.D_DATE, g.D_NEXT, g.D_NOW, g.D_ALLDAY_MORE, g.D_STAMP}
    for first in (g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST):
        ids |= set(range(first, first + g.ALLDAY_MAX))
    for first in (g.D_LINE_FIRST, g.D_HOUR_FIRST):
        ids |= set(range(first, first + g.HOUR_LABELS))
    ids |= set(range(g.D_MORE_FIRST, g.D_MORE_FIRST + g.MORE_LABELS))
    for first in (g.D_PILL_IMG_FIRST, g.D_PILL_LBL_FIRST):
        ids |= set(range(first, first + g.DAY_POOL))
    for first in (g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST):
        ids |= set(range(first, first + g.KEY_MAX))
    ids |= set(range(g.D_HALF_FIRST, g.D_HALF_FIRST + g.HALF_LINES))
    ids |= set(range(g.D_HALF_LBL_FIRST, g.D_HALF_LBL_FIRST + g.HALF_LABELS))
    ids |= {g.W_TIME, g.W_DATE, g.W_NEXT, g.W_NOW, g.W_TODAY, g.W_STAMP}
    for first in (g.W_HEAD_FIRST, g.W_MARK_FIRST, g.W_ALLDAY_IMG_FIRST, g.W_ALLDAY_LBL_FIRST, g.W_ALLDAY_MORE_FIRST):
        ids |= set(range(first, first + g.WEEK_DAYS))
    for first in (g.W_LINE_FIRST, g.W_HOUR_FIRST):
        ids |= set(range(first, first + g.WEEK_HOUR_MARKS))
    ids |= set(range(g.W_HALF_FIRST, g.W_HALF_FIRST + g.WEEK_HALF_MARKS))
    ids |= set(range(g.W_HALF_LBL_FIRST, g.W_HALF_LBL_FIRST + g.WEEK_HALF_LABELS))
    for first in (g.W_PILL_IMG_FIRST, g.W_PILL_LBL_FIRST):
        ids |= set(range(first, first + g.WEEK_DAYS * g.WEEK_DAY_POOL))
    ids |= set(range(g.W_MORE_FIRST, g.W_MORE_FIRST + g.WEEK_DAYS * g.WEEK_MORE_PER_DAY))
    for first in (g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST):
        ids |= set(range(first, first + g.KEY_MAX))
    return ids


def test_calendar_group_sits_after_analog_and_before_the_dim_overlay_inside_the_root():
    last = calendar_ids()[-1]
    assert order(9100) < order(9106) < order(9200) < order(9201) < order(last) < order(9004)
    assert "9200" in [c.get("id") for c in by_id(9000).findall("control")]


def test_calendar_group_is_conditional_on_the_calendar_mode():
    group = by_id(9200)
    assert group.get("type") == "group"
    assert group.find("visible").text == "String.IsEqual(Window.Property(mode),calendar)"


def test_the_three_views_are_sibling_groups_chosen_by_the_calendar_view_property():
    group = by_id(9200)
    assert [c.get("id") for c in group.findall("control")] == ["9201", "9202", "9203", "9204"]   # 9204: the shared hint
    assert by_id(9201).find("visible").text == "String.IsEqual(Window.Property(calendar_view),month)"
    assert by_id(9203).find("visible").text == "String.IsEqual(Window.Property(calendar_view),week)"
    # day is the default: shown for "day", for no value and for anything that is neither month nor week
    assert by_id(9202).find("visible").text == ("!String.IsEqual(Window.Property(calendar_view),month) + "
                                                "!String.IsEqual(Window.Property(calendar_view),week)")


def test_the_view_values_of_the_skin_are_the_values_the_mode_publishes():
    text = XML.read_text(encoding="utf-8")
    for view in modes_calendar.VIEWS:
        assert view == "day" or "Window.Property(calendar_view),%s)" % view in text


def test_calendar_group_holds_exactly_the_expected_ids():
    ids = calendar_ids()
    assert len(ids) == len(set(ids))
    assert {int(i) for i in ids} == expected_calendar_ids()


def test_the_calendar_pools_are_bounded():
    assert len(calendar_ids()) < 1000
    g = calendar_geometry
    assert len([c for c in by_id(9202).iter("control") if c.get("id")]) < 200                          # the day view
    week = [c for c in by_id(9203).iter("control") if c.get("id")]
    assert len(week) < 300 and len(week) == len({c.get("id") for c in week})                           # the week view
    assert g.MONTH_CAP * g.CELLS * 2 <= 420


def test_calendar_ids_do_not_clash_with_the_other_groups():
    everything = [c.get("id") for c in controls() if c.get("id")]
    assert len(everything) == len(set(everything))
    assert {"9001", "9003", "9004", "9100", "9400", "9401", "9402", "9403", "9410", "9411", "9412"} \
        <= set(everything) - set(calendar_ids())


def test_calendar_id_constants_match_the_window_and_the_mode():
    assert window.ID_CALENDAR == modes_calendar.ID_GROUP == calendar_geometry.ID_GROUP == 9200


def pill_pairs():
    g = calendar_geometry
    yield from ((g.M_PILL_IMG_FIRST + i, g.M_PILL_LBL_FIRST + i) for i in range(g.CELLS * g.MONTH_CAP))
    yield from ((g.D_PILL_IMG_FIRST + i, g.D_PILL_LBL_FIRST + i) for i in range(g.DAY_POOL))
    yield from ((g.D_ALLDAY_IMG_FIRST + i, g.D_ALLDAY_LBL_FIRST + i) for i in range(g.ALLDAY_MAX))
    yield from ((g.W_PILL_IMG_FIRST + i, g.W_PILL_LBL_FIRST + i) for i in range(g.WEEK_DAYS * g.WEEK_DAY_POOL))
    yield from ((g.W_ALLDAY_IMG_FIRST + i, g.W_ALLDAY_LBL_FIRST + i) for i in range(g.WEEK_DAYS))
    yield from ((first_i + i, first_l + i) for first_i, first_l in
                ((g.M_KEY_IMG_FIRST, g.M_KEY_LBL_FIRST), (g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST),
                 (g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST))
                for i in range(g.KEY_MAX))


def test_every_pill_image_uses_the_rounded_texture_with_an_unscaled_border_and_starts_transparent():
    g = calendar_geometry
    for img_id, _ in pill_pairs():
        c = by_id(img_id)
        assert c.get("type") == "image" and c.find("aspectratio").text == "stretch"
        texture = c.find("texture")
        assert texture.text == g.PILL_FILE and texture.get("border") == str(g.PILL_RADIUS)
        assert c.find("colordiffuse").text == g.INVISIBLE


def test_every_pill_label_is_the_small_font_in_black_by_default_and_clipped_to_its_pill():
    g = calendar_geometry
    for img_id, lbl_id in pill_pairs():
        label, img = by_id(lbl_id), by_id(img_id)
        assert label.get("type") == "label" and label.find("font").text == g.FONT_SMALL
        assert label.find("textcolor").text == "FF000000" and label.find("align").text == "left"
        l, t, w, h = rect(img)
        assert rect(label) == (l + g.PAD_X, t - g.TEXT_NUDGE_Y, w - 2 * g.PAD_X, h)


def test_pill_labels_are_drawn_above_their_pill_images():
    g = calendar_geometry
    for img_first, lbl_first, count in ((g.M_PILL_IMG_FIRST, g.M_PILL_LBL_FIRST, g.CELLS * g.MONTH_CAP),
                                        (g.D_PILL_IMG_FIRST, g.D_PILL_LBL_FIRST, g.DAY_POOL),
                                        (g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST, g.ALLDAY_MAX),
                                        (g.W_PILL_IMG_FIRST, g.W_PILL_LBL_FIRST, g.WEEK_DAYS * g.WEEK_DAY_POOL),
                                        (g.W_ALLDAY_IMG_FIRST, g.W_ALLDAY_LBL_FIRST, g.WEEK_DAYS)):
        assert order(img_first + count - 1) < order(lbl_first)


def test_the_now_line_and_the_counts_are_drawn_above_the_timed_pills():
    g = calendar_geometry
    assert order(g.D_PILL_LBL_FIRST + g.DAY_POOL - 1) < order(g.D_NOW) < order(g.D_MORE_FIRST)
    assert order(g.D_LINE_FIRST + g.HOUR_LABELS - 1) < order(g.D_PILL_IMG_FIRST)
    assert order(g.D_HALF_FIRST + g.HALF_LINES - 1) < order(g.D_PILL_IMG_FIRST)                        # half lines under the pills


def test_month_cells_match_the_geometry():
    g = calendar_geometry
    for i in range(g.CELLS):
        row, col = divmod(i, g.COLUMNS)
        left, top = 144 + 240 * col, g.GRID_TOP + g.ROW_PITCH * row
        assert rect(by_id(g.M_BOX_FIRST + i)) == (left + 2, top, 236, g.CELL_HEIGHT)
        assert rect(by_id(g.M_NUM_FIRST + i))[:2] == (left + 10, top)
        assert by_id(g.M_NUM_FIRST + i).find("font").text == g.FONT_SMALL
        plus = by_id(g.M_PLUS_FIRST + i)
        assert plus.find("align").text == "right" and rect(plus)[0] + rect(plus)[2] <= left + 240
        assert rect(by_id(g.M_MARK_FIRST + i)) == (left + g.MARKER_DX, top + g.MARKER_DY, 10, 10)
        for slot in range(g.MONTH_CAP):
            pill = rect(by_id(g.M_PILL_IMG_FIRST + i * g.MONTH_CAP + slot))
            assert pill == calendar_layout.month_pill_rect(i, slot)
            assert pill[0] >= left + 2 and pill[0] + pill[2] <= left + 238
            assert pill[1] + pill[3] <= top + g.CELL_HEIGHT
    assert rect(by_id(g.M_TODAY))[2:] == (236, g.CELL_HEIGHT)


def test_month_headers_and_week_numbers():
    g = calendar_geometry
    assert rect(by_id(g.M_TITLE)) == tuple(g.M_TITLE_RECT) and by_id(g.M_TITLE).find("align").text == "left"
    assert by_id(g.M_TITLE).find("font").text == g.FONT_TITLE
    for cid, font in ((g.M_TIME, g.FONT_TIME), (g.M_DATE, g.FONT_INFO), (g.M_NEXT, g.FONT_INFO)):
        assert by_id(cid).find("font").text == font and by_id(cid).find("align").text == "right"
    for i in range(7):
        assert rect(by_id(g.M_WEEKDAY_FIRST + i)) == (144 + 240 * i, g.WEEKDAY_TOP, 240, g.WEEKDAY_HEIGHT)
    for r in range(6):
        week = by_id(g.M_WEEK_FIRST + r)
        assert rect(week)[:2] == (g.WEEK_LEFT, g.GRID_TOP + g.ROW_PITCH * r) and week.find("align").text == "right"
        assert week.find("textcolor").text == "88FFFFFF"


def test_day_header_hours_and_rows():
    g = calendar_geometry
    assert rect(by_id(g.D_TIME)) == tuple(g.D_TIME_RECT) and by_id(g.D_TIME).find("align").text == "left"
    assert by_id(g.D_NEXT).find("align").text == "right"
    for i in range(g.HOUR_LABELS):
        line, label = by_id(g.D_LINE_FIRST + i), by_id(g.D_HOUR_FIRST + i)
        assert rect(line)[2:] == (g.SAFE_RIGHT - g.LINE_LEFT, 1) and label.find("align").text == "right"
        assert label.find("font").text == g.FONT_SMALL
    assert rect(by_id(g.D_NOW))[2:] == (g.SAFE_RIGHT - g.LINE_LEFT, g.NOW_HEIGHT)
    for i in range(g.MORE_LABELS):
        assert rect(by_id(g.D_MORE_FIRST + i))[0] == g.PILLS_RIGHT


def test_day_half_hour_lines_are_one_pixel_images_like_the_hour_lines():
    g = calendar_geometry
    assert g.D_HALF_FIRST + g.HALF_LINES <= g.M_PILL_IMG_FIRST and g.D_HALF_FIRST > g.M_MARK_FIRST + g.CELLS - 1
    for i in range(g.HALF_LINES):
        half, hour = by_id(g.D_HALF_FIRST + i), by_id(g.D_LINE_FIRST + i)
        assert half.get("type") == "image" and rect(half) == rect(hour)
    assert order(g.D_LINE_FIRST + g.HOUR_LABELS - 1) < order(g.D_HALF_FIRST) < order(g.D_HOUR_FIRST)


def week_ids(first, count):
    return [by_id(first + i) for i in range(count)]


def test_week_headers_sit_over_their_columns_and_the_highlight_is_under_everything():
    g = calendar_geometry
    for i, head in enumerate(week_ids(g.W_HEAD_FIRST, g.WEEK_DAYS)):
        assert rect(head) == (g.WEEK_GRID_LEFT + g.WEEK_COL_W * i, g.WEEK_HEAD_TOP, g.WEEK_COL_W, g.WEEK_HEAD_H)
        assert head.find("align").text == "center" and head.find("font").text == g.FONT_SMALL
    assert rect(by_id(g.W_TODAY))[1] == g.WEEK_HEAD_TOP
    assert order(g.W_TODAY) < order(g.W_HALF_FIRST) < order(g.W_LINE_FIRST) < order(g.W_HEAD_FIRST)
    assert by_id(g.W_TODAY).find("texture").get("border") == str(g.PILL_RADIUS)
    for i, mark in enumerate(week_ids(g.W_MARK_FIRST, g.WEEK_DAYS)):
        left, top, width, height = rect(mark)
        assert (width, height) == (g.WEEK_MARKER_SIZE, g.WEEK_MARKER_SIZE)
        assert g.WEEK_GRID_LEFT + g.WEEK_COL_W * i <= left and left + width <= g.WEEK_GRID_LEFT + g.WEEK_COL_W * (i + 1)


def test_week_header_labels():
    g = calendar_geometry
    assert rect(by_id(g.W_TIME)) == tuple(g.W_TIME_RECT) and by_id(g.W_TIME).find("font").text == g.FONT_TIME
    assert by_id(g.W_DATE).find("align").text == "left" and by_id(g.W_NEXT).find("align").text == "right"
    assert by_id(g.W_NEXT).find("font").text == g.FONT_INFO


def test_week_hour_lines_half_lines_and_labels():
    g = calendar_geometry
    width = g.WEEK_DAYS * g.WEEK_COL_W
    for first, count in ((g.W_LINE_FIRST, g.WEEK_HOUR_MARKS), (g.W_HALF_FIRST, g.WEEK_HALF_MARKS)):
        for line in week_ids(first, count):
            assert line.get("type") == "image" and rect(line)[0] == g.WEEK_GRID_LEFT and rect(line)[2:] == (width, 1)
    for label in week_ids(g.W_HOUR_FIRST, g.WEEK_HOUR_MARKS):
        assert label.find("align").text == "right" and label.find("font").text == g.FONT_SMALL
        assert rect(label)[0] + rect(label)[2] <= g.WEEK_GRID_LEFT
    assert order(g.W_LINE_FIRST + g.WEEK_HOUR_MARKS - 1) < order(g.W_HOUR_FIRST)
    assert g.WEEK_HOUR_MARKS == 25 and g.WEEK_HALF_MARKS == 24


def test_week_pill_pool_is_seven_columns_of_eight_inside_their_day():
    g = calendar_geometry
    for day in range(g.WEEK_DAYS):
        left, width = calendar_layout.week_area(day)
        for slot in range(g.WEEK_DAY_POOL):
            n = day * g.WEEK_DAY_POOL + slot
            image, label = by_id(g.W_PILL_IMG_FIRST + n), by_id(g.W_PILL_LBL_FIRST + n)
            assert rect(image)[0] == left and rect(image)[2] == width and rect(image)[1] >= g.WEEK_GRID_TOP
            assert label.find("align").text == "left" and label.find("aligny").text == "center"


def test_week_all_day_pills_and_counts_sit_in_their_columns():
    g = calendar_geometry
    for day in range(g.WEEK_DAYS):
        pill = rect(by_id(g.W_ALLDAY_IMG_FIRST + day))
        more = rect(by_id(g.W_ALLDAY_MORE_FIRST + day))
        assert pill[1] == more[1] == g.WEEK_ALLDAY_TOP and pill[3] == more[3] == g.WEEK_ALLDAY_H
        assert by_id(g.W_ALLDAY_MORE_FIRST + day).find("align").text == "right"
        column = g.WEEK_GRID_LEFT + g.WEEK_COL_W * day
        assert column <= pill[0] and more[0] + more[2] <= column + g.WEEK_COL_W
    for label in week_ids(g.W_MORE_FIRST, g.WEEK_DAYS * g.WEEK_MORE_PER_DAY):
        assert label.find("align").text == "right" and rect(label)[2] == g.WEEK_MORE_W


def test_week_draw_order_now_line_and_counts_above_the_pills():
    g = calendar_geometry
    last_label = g.W_PILL_LBL_FIRST + g.WEEK_DAYS * g.WEEK_DAY_POOL - 1
    assert order(last_label) < order(g.W_NOW) < order(g.W_MORE_FIRST)
    assert order(g.W_PILL_IMG_FIRST + g.WEEK_DAYS * g.WEEK_DAY_POOL - 1) < order(g.W_PILL_LBL_FIRST)
    assert order(g.W_HOUR_FIRST + g.WEEK_HOUR_MARKS - 1) < order(g.W_PILL_IMG_FIRST)
    assert rect(by_id(g.W_NOW))[2:] == (g.WEEK_COL_W, g.NOW_HEIGHT)


def test_the_week_grid_controls_stay_above_the_color_key_and_the_key_is_at_its_row():
    g = calendar_geometry
    key_ids = set(range(g.W_KEY_IMG_FIRST, g.W_KEY_IMG_FIRST + g.KEY_MAX)) | set(
        range(g.W_KEY_LBL_FIRST, g.W_KEY_LBL_FIRST + g.KEY_MAX))
    for c in by_id(9203).iter("control"):
        if c.get("type") == "group":
            continue
        left, top, width, height = rect(c)
        cid = int(c.get("id"))
        if cid == g.W_STAMP:                                                            # shares the key row, at its right end
            assert (left, top, width, height) == tuple(g.STAMP_RECT)
        elif cid in key_ids:
            nudge = g.TEXT_NUDGE_Y if cid >= g.W_KEY_LBL_FIRST else 0                  # labels carry the text nudge
            assert top == g.KEY_TOP - nudge, cid
        else:
            assert top + height <= g.KEY_TOP, c.get("id")
            assert top + height <= g.WEEK_GRID_BOTTOM + g.LINE_H // 2, c.get("id")


def test_the_week_group_has_no_id_outside_its_block():
    ids = [int(c.get("id")) for c in by_id(9203).iter("control") if c.get("id")]
    assert ids[0] == 9203 and all(11000 <= i < 11500 for i in ids[1:])


def test_month_pill_labels_fill_the_taller_pills():
    g = calendar_geometry
    assert g.MONTH_PILL_H >= 30
    for n in (0, 20, g.CELLS * g.MONTH_CAP - 1):
        assert rect(by_id(g.M_PILL_IMG_FIRST + n))[3] == g.MONTH_PILL_H
        assert rect(by_id(g.M_PILL_LBL_FIRST + n))[3] == g.MONTH_PILL_H
        assert by_id(g.M_PILL_LBL_FIRST + n).find("aligny").text == "center"


def test_the_texture_is_shipped_in_the_skin_media_folder():
    texture = ROOT / "resources" / "skins" / "Default" / "media" / calendar_geometry.PILL_FILE
    assert texture.is_file()
    with Image.open(texture) as raw:
        assert raw.size == (calendar_geometry.PILL_SIZE, calendar_geometry.PILL_SIZE)


def test_calendar_controls_stay_inside_the_strict_safe_area_and_above_the_music_band():
    # Safe area x 96..1824, y 54..1026 in 1920x1080 coordinates, no burn-in tolerance; the band group 9400 starts at 930.
    for c in by_id(9200).iter("control"):
        if c.get("type") == "group":
            continue
        left, top, width, height = rect(c)
        assert left >= 96 and top >= 54, c.get("id")
        assert left + width <= 1824 and top + height <= 1026, c.get("id")
        assert top + height <= 930, c.get("id")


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


def test_the_cover_is_visible_only_with_the_cover_property_and_the_labels_scroll_what_does_not_fit():
    assert by_id(9401).find("visible").text == "String.IsEqual(Window.Property(music_cover),true)"
    for cid in (9402, 9403):
        assert by_id(cid).find("scroll").text == "true"
        assert int(by_id(cid).find("scrollspeed").text) == music_band.SCROLL_SPEED
        assert by_id(cid).find("scrollsuffix").text == music_band.SCROLL_SUFFIX
        assert by_id(cid).find("label").text in (None, "")
        assert by_id(cid).find("font").text in ("font37", "font45")


def test_band_geometry_matches_the_controller_constants():
    m = music_band
    assert rect(by_id(9401)) == (m.COVER_LEFT, m.COVER_TOP, m.COVER_SIZE, m.COVER_SIZE)
    assert rect(by_id(9402)) == (m.TEXT_LEFT_WITH_COVER, m.TITLE_TOP, m.TEXT_WIDTH, m.LINE_HEIGHT)
    assert rect(by_id(9403)) == (m.TEXT_LEFT_WITH_COVER, m.LINE_TOP, m.TEXT_WIDTH, m.LINE_HEIGHT)


def test_both_text_labels_keep_the_same_460_wide_box_in_every_mode():
    # the width keeps the text clear of the analog dial rim (x >= 661); long text scrolls inside it instead of widening
    assert music_band.TEXT_WIDTH == 460
    assert [rect(by_id(cid))[2] for cid in (9402, 9403)] == [460, 460]
    assert music_band.TEXT_LEFT_WITH_COVER + music_band.TEXT_WIDTH <= 661


def test_band_stays_inside_the_strict_safe_area_in_both_text_positions_and_below_y_930():
    for c in by_id(9400).iter("control"):
        if c.get("id") == "9400":
            continue
        left, top, width, height = rect(c)
        for x in ({left, music_band.TEXT_LEFT} if c.get("type") == "label" else {left}):
            assert x >= 96 and top >= 930, c.get("id")
            assert x + width <= 1824 and top + height <= 1026, c.get("id")


def test_band_starts_below_the_calendar_grid():
    # 9200/9201/9202 are plain groups without geometry (at 0,0 of their parent), so every leaf holds screen coordinates.
    controls = [c for c in by_id(9200).iter("control") if c.get("type") != "group"]
    assert controls and all(c.find(t) is not None for c in controls for t in ("left", "top", "width", "height"))
    grid_bottom = max(rect(c)[1] + rect(c)[3] for c in controls)
    assert grid_bottom <= music_band.COVER_TOP
    # Python moves pills and hour lines at runtime: their limits come from the geometry constants
    g = calendar_geometry
    assert g.TL_BOTTOM <= g.KEY_TOP
    assert g.KEY_TOP + g.KEY_HEIGHT <= music_band.COVER_TOP
    assert g.GRID_TOP + (g.ROWS - 1) * g.ROW_PITCH + g.CELL_HEIGHT <= g.KEY_TOP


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


# --- Claude status strip (group 9410, spec 16.9) --------------------------------------------------------------------

from resources.lib.aod import status_strip  # noqa: E402

STRIP_IDS = (9410, 9411, 9412)
STRIP_BOX = (status_strip.LEFT, status_strip.MAIN_TOP, status_strip.WIDTH,
             status_strip.DETAIL_TOP + status_strip.LINE_HEIGHT - status_strip.MAIN_TOP)


def test_strip_group_holds_two_labels_in_order_inside_the_root_group():
    group = by_id(9410)
    assert group.get("type") == "group"
    assert [(c.get("id"), c.get("type")) for c in group.findall("control")] == [("9411", "label"), ("9412", "label")]
    assert "9410" in [c.get("id") for c in by_id(9000).findall("control")]      # shifted with the root by burn-in


def test_strip_ids_are_unique_match_the_constants_and_clash_with_no_reserved_range():
    ids = [c.get("id") for c in controls() if c.get("id")]
    assert len(ids) == len(set(ids))
    assert (status_strip.ID_GROUP, status_strip.ID_MAIN, status_strip.ID_DETAIL) == STRIP_IDS
    for cid in STRIP_IDS:
        by_id(cid)
    taken = set(calendar_ids()) | {str(i) for i in range(9000, 9200)} | {str(i) for i in BAND_IDS} \
        | {str(i) for i in RINGING_IDS}
    assert not {str(c) for c in STRIP_IDS} & taken


def test_strip_sits_after_the_music_band_and_before_the_dim_overlay_and_the_ringing_group():
    assert order(9403) < order(9410) < order(9411) < order(9412) < order(9004) < order(9003)


def test_strip_is_in_the_group_that_is_hidden_while_ringing_like_the_band():
    cond = by_id(9410).find("visible").text
    assert "String.IsEqual(Window.Property(claude_strip),true)" in cond
    assert "!String.IsEqual(Window.Property(ringing),true)" in cond
    assert status_strip.PROPERTY == "claude_strip"
    assert by_id(9411).find("visible") is None and by_id(9412).find("visible") is None      # the group decides
    # the same ringing condition as the music band's group, so both bands go and return together
    assert "!String.IsEqual(Window.Property(ringing),true)" in by_id(9400).find("visible").text


def test_strip_is_outside_the_ringing_group_and_the_ringing_group_stays_the_last_control():
    assert "9410" not in [c.get("id") for c in by_id(9003).iter("control")]
    ids = [c.get("id") for c in controls()]
    assert ids[-6:] == ["9003"] + [str(i) for i in RINGING_IDS]


def test_strip_geometry_matches_the_module_constants():
    s = status_strip
    assert rect(by_id(9411)) == (s.LEFT, s.MAIN_TOP, s.WIDTH, s.LINE_HEIGHT)
    assert rect(by_id(9412)) == (s.LEFT, s.DETAIL_TOP, s.WIDTH, s.LINE_HEIGHT)


def test_strip_labels_are_right_aligned_unscrolled_font37_and_start_empty():
    for cid in (9411, 9412):
        c = by_id(cid)
        assert c.find("align").text == "right" and c.find("aligny").text == "center"
        assert c.find("font").text == "font37"
        assert c.find("scroll") is None                      # text that does not fit is truncated, never scrolled
        assert c.find("label").text in (None, "")
        assert len(c.find("textcolor").text) == 8 and c.find("textcolor").text == c.find("textcolor").text.upper()
    assert by_id(9411).find("textcolor").text == status_strip.WHITE
    assert by_id(9412).find("textcolor").text == status_strip.DETAIL_DIM


def test_strip_stays_inside_the_strict_safe_area_and_below_y_930():
    for cid in (9411, 9412):
        left, top, width, height = rect(by_id(cid))
        assert left >= 96 and top >= 930, cid
        assert left + width <= 1824 and top + height <= 1026, cid


def test_strip_starts_below_the_calendar_grid_and_the_color_key():
    leaves = [c for c in by_id(9200).iter("control") if c.get("type") != "group"]
    assert max(rect(c)[1] + rect(c)[3] for c in leaves) <= status_strip.MAIN_TOP
    g = calendar_geometry
    assert g.KEY_TOP + g.KEY_HEIGHT <= status_strip.MAIN_TOP


def test_strip_does_not_overlap_the_music_band_in_either_text_position():
    sx0, sy0, sw, sh = STRIP_BOX
    for left, top, width, height in band_rects():
        apart = left + width <= sx0 or sx0 + sw <= left or top + height <= sy0 or sy0 + sh <= top
        assert apart, (left, top, width, height)
    assert music_band.TEXT_LEFT_WITH_COVER + music_band.TEXT_WIDTH < status_strip.LEFT


def test_strip_does_not_overlap_the_opaque_pixels_of_the_analog_dial_for_the_shipped_faces():
    faces = sorted(p.name for p in (MEDIA / "analog").iterdir() if (p / "dial.png").is_file())
    assert {"classic", "minimal", "bold"} <= set(faces)
    dial = rect(by_id(9101))
    left, top, width, height = STRIP_BOX
    for face in faces:
        with Image.open(MEDIA / "analog" / face / "dial.png") as raw:
            alpha = raw.convert("RGBA").getchannel("A")
        scale = dial[2] / alpha.size[0]
        x0, y0 = (left - dial[0]) / scale, (top - dial[1]) / scale
        x1, y1 = x0 + width / scale, y0 + height / scale
        box = (max(0, int(x0)), max(0, int(y0)), min(alpha.size[0], int(x1) + 1), min(alpha.size[1], int(y1) + 1))
        assert box[0] < box[2] and box[1] < box[3]
        assert alpha.crop(box).getbbox() is None, face


def test_strip_text_budget_fits_the_label_width():
    assert status_strip.MAX_CHARS * status_strip.CHAR_PX <= status_strip.WIDTH


def test_strip_is_far_from_the_ringing_ui_which_hides_it_anyway():
    panel = rect(by_id(9010))
    assert panel[1] + panel[3] <= status_strip.MAIN_TOP


# --- :30 labels and clearer lines (1.2.1) ---------------------------------------------------------------------------

def test_the_half_hour_label_pools_have_the_sizes_the_density_rule_needs():
    g = calendar_geometry
    assert (g.HALF_LABELS, g.WEEK_HALF_LABELS) == (12, 13)                  # 12 h day window; a 12 h week range from :30
    for first, count in ((g.D_HALF_LBL_FIRST, g.HALF_LABELS), (g.W_HALF_LBL_FIRST, g.WEEK_HALF_LABELS)):
        assert all(by_id(first + i).get("type") == "label" for i in range(count))
        assert str(first + count) not in calendar_ids()


def test_the_calendar_ids_are_unique_and_exactly_the_expected_ones():
    ids = [int(i) for i in calendar_ids()]
    assert len(ids) == len(set(ids)) and set(ids) == expected_calendar_ids()


def test_the_half_hour_labels_use_the_hour_label_slot_with_a_dimmer_grey():
    g = calendar_geometry
    for first, count, top, hour_first in ((g.D_HALF_LBL_FIRST, g.HALF_LABELS, g.TL_TOP, g.D_HOUR_FIRST),
                                          (g.W_HALF_LBL_FIRST, g.WEEK_HALF_LABELS, g.WEEK_GRID_TOP, g.W_HOUR_FIRST)):
        hour = by_id(hour_first)
        for label in (by_id(first + i) for i in range(count)):
            assert rect(label) == (g.HOUR_LABEL_LEFT, top - g.LINE_H // 2, g.HOUR_LABEL_WIDTH, g.LINE_H)
            assert label.find("align").text == "right" and label.find("font").text == g.FONT_SMALL
            assert label.find("textcolor").text == g.HALF_LABEL_COLOR != hour.find("textcolor").text
            assert rect(label)[0] + rect(label)[2] <= g.LINE_LEFT                       # left of the lines
    assert order(g.D_HOUR_FIRST + g.HOUR_LABELS - 1) < order(g.D_HALF_LBL_FIRST) < order(g.D_PILL_IMG_FIRST)
    assert order(g.W_HOUR_FIRST + g.WEEK_HOUR_MARKS - 1) < order(g.W_HALF_LBL_FIRST) < order(g.W_PILL_IMG_FIRST)


def test_everything_the_half_hour_grid_adds_stays_above_the_music_band():
    g = calendar_geometry
    for first, count in ((g.D_HALF_LBL_FIRST, g.HALF_LABELS), (g.W_HALF_LBL_FIRST, g.WEEK_HALF_LABELS)):
        for i in range(count):
            _, top, _, height = rect(by_id(first + i))
            assert top + height <= g.KEY_TOP < 930


# --- the "Updated" stamp (1.2.2) ----------------------------------------------------------------------------------------

STAMPS = ((9201, "M_STAMP", "M_KEY_LBL_FIRST"), (9202, "D_STAMP", "D_KEY_LBL_FIRST"), (9203, "W_STAMP", "W_KEY_LBL_FIRST"))


def test_every_view_has_an_empty_right_aligned_dim_stamp_label_on_the_key_row():
    g = calendar_geometry
    for group, name, _ in STAMPS:
        label = by_id(getattr(g, name))
        assert label.get("type") == "label"
        assert rect(label) == tuple(g.STAMP_RECT) and g.STAMP_RECT.top == g.KEY_TOP
        assert label.find("align").text == "right" and label.find("font").text == g.FONT_SMALL
        assert label.find("textcolor").text == g.SOFT                                  # dim white like the other secondary labels
        assert (label.find("label").text or "") == ""                                  # hidden until the mode sets a text
        assert str(getattr(g, name)) in {c.get("id") for c in by_id(group).iter("control")}   # ids: by_id re-parses each call


def test_the_stamp_label_is_drawn_after_the_color_key_and_in_the_view_of_its_own_id_block():
    g = calendar_geometry
    for _, name, key_lbl in STAMPS:
        assert order(getattr(g, key_lbl) + g.KEY_MAX - 1) < order(getattr(g, name))


def test_the_stamp_stays_inside_the_safe_area_and_above_the_music_band():
    g = calendar_geometry
    left, top, width, height = rect(by_id(g.M_STAMP))
    assert left >= g.SAFE_LEFT and left + width <= g.SAFE_RIGHT and top >= g.SAFE_TOP
    assert top + height <= g.SAFE_BOTTOM and top + height <= 930


# --- the view-switch hint (1.2.3) ------------------------------------------------------------------------------------------

def test_the_hint_is_one_group_after_the_three_views_and_outside_all_of_them():
    g = calendar_geometry
    assert (g.ID_HINT_GROUP, g.ID_HINT_BG, g.ID_HINT) == (9204, 9205, 9206)
    assert g.ID_WEEK_GROUP < g.ID_HINT_GROUP < g.ID_HINT_BG < g.ID_HINT < g.M_TITLE
    assert [c.get("id") for c in by_id(9200).findall("control")][-1] == str(g.ID_HINT_GROUP)    # drawn above the views
    for view in (9201, 9202, 9203):
        inside = {c.get("id") for c in by_id(view).iter("control")}
        assert not inside & {"9204", "9205", "9206"}
    assert [c.get("id") for c in by_id(9204).findall("control")] == ["9205", "9206"]           # the card, then the text on it


def test_the_hint_shows_while_its_window_property_is_not_empty_and_reads_it_into_the_label():
    g = calendar_geometry
    assert g.HINT_PROPERTY == "calendar_hint"
    assert by_id(9204).find("visible").text == "!String.IsEmpty(Window.Property(calendar_hint))"
    label = by_id(g.ID_HINT)
    assert label.get("type") == "label" and label.find("label").text == "$INFO[Window.Property(calendar_hint)]"
    assert label.find("align").text == "center" and label.find("aligny").text == "center"
    assert label.find("font").text == g.HINT_FONT and label.find("textcolor").text == g.WHITE
    card = by_id(g.ID_HINT_BG)
    assert card.get("type") == "image" and card.find("texture").text == g.PILL_FILE
    assert card.find("texture").get("border") == str(g.PILL_RADIUS) and card.find("colordiffuse").text == g.HINT_TINT


def test_the_hint_is_a_centred_card_clear_of_the_header_the_key_row_and_the_music_band():
    g = calendar_geometry
    assert rect(by_id(g.ID_HINT_BG)) == rect(by_id(g.ID_HINT)) == tuple(g.HINT_RECT)
    left, top, width, height = g.HINT_RECT
    assert (left + width // 2, top + height // 2) == (960, 540)
    assert top > g.WEEK_HEAD_TOP + g.WEEK_HEAD_H and top + height < g.KEY_TOP < 930             # below every header, above the key
    assert g.SAFE_LEFT <= left and left + width <= g.SAFE_RIGHT


def test_the_hint_is_not_a_second_copy_of_the_generator_output():
    text = XML.read_text(encoding="utf-8")
    assert text.count('<control type="group" id="9204">') == 1 and text.count('id="9206"') == 1
