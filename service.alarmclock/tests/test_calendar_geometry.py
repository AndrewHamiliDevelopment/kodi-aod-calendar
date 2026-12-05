"""calendar_geometry: the id ranges of the control pools, the one-line constants, and the pill texture generator."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from PIL import Image

from resources.lib import config
from resources.lib.aod import calendar_geometry as g
from resources.lib.aod import calendar_layout as lay

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "generate_pill.py"
TEXTURE = ROOT / "resources" / "skins" / "Default" / "media" / g.PILL_FILE


def load_tool():
    spec = importlib.util.spec_from_file_location("generate_pill", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pools():
    """(name, first id, count) of every pool; the month pill pools reserve room for a cap of five."""
    yield "month weekdays", g.M_WEEKDAY_FIRST, 7
    yield "month weeks", g.M_WEEK_FIRST, g.ROWS
    yield "month stamp", g.M_STAMP, 1
    yield "day stamp", g.D_STAMP, 1
    yield "week stamp", g.W_STAMP, 1
    for name, first in (("key img", g.M_KEY_IMG_FIRST), ("key lbl", g.M_KEY_LBL_FIRST)):
        yield "month " + name, first, g.KEY_MAX
    for name, first in (("box", g.M_BOX_FIRST), ("num", g.M_NUM_FIRST), ("plus", g.M_PLUS_FIRST), ("mark", g.M_MARK_FIRST)):
        yield "month " + name, first, g.CELLS
    yield "month pill img", g.M_PILL_IMG_FIRST, g.CELLS * 5
    yield "month pill lbl", g.M_PILL_LBL_FIRST, g.CELLS * 5
    yield "day allday img", g.D_ALLDAY_IMG_FIRST, g.ALLDAY_MAX
    yield "day allday lbl", g.D_ALLDAY_LBL_FIRST, g.ALLDAY_MAX
    yield "day lines", g.D_LINE_FIRST, g.HOUR_LABELS
    yield "day hours", g.D_HOUR_FIRST, g.HOUR_LABELS
    yield "day more", g.D_MORE_FIRST, g.MORE_LABELS
    yield "day pill img", g.D_PILL_IMG_FIRST, 30
    yield "day pill lbl", g.D_PILL_LBL_FIRST, 30
    yield "day key img", g.D_KEY_IMG_FIRST, g.KEY_MAX
    yield "day key lbl", g.D_KEY_LBL_FIRST, g.KEY_MAX
    yield "day half lines", g.D_HALF_FIRST, g.HALF_LINES
    yield "day half labels", g.D_HALF_LBL_FIRST, g.HALF_LABELS
    yield "week heads", g.W_HEAD_FIRST, g.WEEK_DAYS
    yield "week markers", g.W_MARK_FIRST, g.WEEK_DAYS
    yield "week allday img", g.W_ALLDAY_IMG_FIRST, g.WEEK_DAYS
    yield "week allday lbl", g.W_ALLDAY_LBL_FIRST, g.WEEK_DAYS
    yield "week allday more", g.W_ALLDAY_MORE_FIRST, g.WEEK_DAYS
    yield "week lines", g.W_LINE_FIRST, g.WEEK_HOUR_MARKS
    yield "week hours", g.W_HOUR_FIRST, g.WEEK_HOUR_MARKS
    yield "week half lines", g.W_HALF_FIRST, g.WEEK_HALF_MARKS
    yield "week half labels", g.W_HALF_LBL_FIRST, g.WEEK_HALF_LABELS
    yield "week pill img", g.W_PILL_IMG_FIRST, g.WEEK_DAYS * g.WEEK_DAY_POOL
    yield "week pill lbl", g.W_PILL_LBL_FIRST, g.WEEK_DAYS * g.WEEK_DAY_POOL
    yield "week more", g.W_MORE_FIRST, g.WEEK_DAYS * g.WEEK_MORE_PER_DAY
    yield "week key img", g.W_KEY_IMG_FIRST, g.KEY_MAX
    yield "week key lbl", g.W_KEY_LBL_FIRST, g.KEY_MAX


def test_the_id_pools_never_overlap_each_other_or_the_ids_of_other_groups():
    taken = {}
    singles = [g.ID_GROUP, g.ID_MONTH_GROUP, g.ID_DAY_GROUP, g.ID_WEEK_GROUP, g.ID_HINT_GROUP, g.ID_HINT_BG, g.ID_HINT, g.M_TITLE, g.M_TIME, g.M_DATE, g.M_NEXT,
               g.M_TODAY, g.D_TIME, g.D_DATE, g.D_NEXT, g.D_NOW, g.D_ALLDAY_MORE, g.W_TIME, g.W_DATE, g.W_NEXT, g.W_NOW,
               g.W_TODAY]
    for cid in singles:
        assert cid not in taken
        taken[cid] = "single"
    for name, first, count in pools():
        for cid in range(first, first + count):
            assert cid not in taken, (name, cid, taken.get(cid))
            taken[cid] = name
    reserved = set(range(9000, 9200)) | set(range(9400, 9404)) | set(range(9410, 9413))   # window, analog, ringing, music band, Claude strip
    assert not reserved & set(taken)


def test_the_day_pool_sizes_fit_their_id_blocks():
    assert g.D_ALLDAY_MORE == g.D_ALLDAY_LBL_FIRST + 8 and g.ALLDAY_MAX <= 8
    assert g.D_LINE_FIRST + g.HOUR_LABELS <= g.D_HOUR_FIRST and g.D_HOUR_FIRST + g.HOUR_LABELS <= g.D_MORE_FIRST
    assert g.D_MORE_FIRST + g.MORE_LABELS <= g.D_PILL_IMG_FIRST
    assert g.D_PILL_IMG_FIRST + g.DAY_POOL <= g.D_PILL_LBL_FIRST and g.D_PILL_LBL_FIRST + g.DAY_POOL <= g.D_KEY_IMG_FIRST


def test_the_week_pools_have_the_sizes_the_brief_asks_for():
    assert (g.WEEK_DAYS, g.WEEK_DAY_COLUMNS, g.WEEK_DAY_POOL) == (7, 2, 8)
    assert g.WEEK_DAYS * g.WEEK_DAY_POOL == 56 and g.WEEK_HOUR_MARKS == 25 and g.WEEK_HALF_MARKS == 24
    assert g.HALF_LINES == 12                                                      # a 12 hour day window
    assert g.HALF_LABELS == 12 and g.WEEK_HALF_LABELS == 13                         # :30 labels only up to a 12 h range


def test_the_week_ids_are_a_block_of_their_own_clear_of_every_other_view():
    week = [first + i for name, first, count in pools() if name.startswith("week") for i in range(count)]
    assert min(week) >= 11000 and max(week) < 11500
    assert not set(week) & {first + i for name, first, count in pools() if not name.startswith("week")
                            for i in range(count)}


def test_the_week_grid_ends_above_the_color_key_and_the_music_band():
    assert g.WEEK_GRID_BOTTOM < g.KEY_TOP < 930
    assert g.WEEK_GRID_LEFT + g.WEEK_DAYS * g.WEEK_COL_W == g.SAFE_RIGHT
    assert g.WEEK_GRID_H == g.WEEK_GRID_BOTTOM - g.WEEK_GRID_TOP
    assert g.WEEK_GRID_BOTTOM + g.LINE_H // 2 <= g.KEY_TOP                          # the last hour label too


def test_a_24_hour_week_still_has_a_readable_hour_spacing():
    assert g.WEEK_GRID_H / 24.0 >= g.LINE_H                                           # one hour label per line


def test_every_pill_is_tall_enough_for_descenders():
    assert g.PILL_MIN_H >= 30 and g.MONTH_PILL_H >= g.PILL_MIN_H
    assert g.ALLDAY_HEIGHT >= g.PILL_MIN_H and g.WEEK_ALLDAY_H >= g.PILL_MIN_H and g.KEY_HEIGHT >= g.PILL_MIN_H
    assert g.TEXT_NUDGE_Y >= 1                                                    # the label sits higher than centred
    assert g.MIN_EXTENT_PX == g.PILL_MIN_H and g.MIN_PILL_MINUTES * g.PX_PER_MINUTE == g.MIN_EXTENT_PX


def test_three_month_pills_and_the_number_line_fit_a_cell():
    assert g.MONTH_CAP == 3 and g.MONTH_PILL_H == 30
    used = g.NUM_HEIGHT + g.MONTH_CAP * g.MONTH_PILL_H + (g.MONTH_CAP - 1) * g.PILL_GAP
    assert used <= g.CELL_HEIGHT
    assert g.GRID_TOP + 5 * g.ROW_PITCH + g.CELL_HEIGHT < g.KEY_TOP
    assert g.ROW_PITCH > g.CELL_HEIGHT                                                # rows do not touch


def test_the_half_hour_line_is_fainter_than_the_hour_line():
    assert int(g.HALF_LINE_TINT[:2], 16) < int(g.LINE_TINT[:2], 16)
    assert g.HALF_LINE_TINT[2:] == g.LINE_TINT[2:] == g.HALF_LABEL_COLOR[2:] == "FFFFFF"


def test_the_grid_tints_survive_the_dim_overlay():
    """Under dim 0.6 a channel is multiplied by 0.4: 1.2.0's lines (1A, 26) reached RGB 10 and 15, which the device
    showed as invisible. The new values must stay readable and keep the hour line apart from the half-hour line."""
    shown = lambda tint: lay.shown_level(tint, 0.6)                                   # noqa: E731
    assert (shown(g.LINE_TINT), shown(g.HALF_LINE_TINT)) == (32, 19)
    assert shown(g.HALF_LINE_TINT) > shown("26FFFFFF")                                 # clearer than 1.2.0's hour line
    assert shown(g.LINE_TINT) >= 1.5 * shown(g.HALF_LINE_TINT) - 1                      # :00 stays distinguishable
    assert shown(g.LINE_TINT) >= 2 * shown("1AFFFFFF")                                 # and far above 1.2.0's half line


def test_the_half_hour_label_is_a_little_dimmer_than_the_hour_label():
    hour, half = lay.shown_level(g.SOFT, 0.6), lay.shown_level(g.HALF_LABEL_COLOR, 0.6)
    assert (hour, half) == (82, 64)
    assert 0.7 <= half / float(hour) < 1.0
    assert half > lay.shown_level(g.GREY, 0.6)                                          # brighter than the week numbers


def test_the_color_key_has_room_for_every_feed():
    assert g.KEY_MAX == config.MAX_FEEDS


def test_the_reserved_alarm_amber_is_the_marker_and_no_feed_may_use_it():
    assert g.MARKER_TINT == "FF" + config.RESERVED_COLOR[1:]


def test_a_month_pill_fits_one_line_of_the_small_font():
    assert g.MONTH_PILL_H >= g.LINE_H
    assert g.MIN_PILL_MINUTES * g.PX_PER_MINUTE >= g.MONTH_PILL_H                  # a minimum pill fills its extent, no gap
    assert g.MONTH_PILL_H - g.LINE_H >= g.TEXT_NUDGE_Y                             # 2+ px under descenders after the nudge


def test_the_pill_texture_is_larger_than_its_two_borders():
    assert g.PILL_SIZE > 2 * g.PILL_RADIUS


def test_the_generated_texture_is_white_with_rounded_transparent_corners():
    image = load_tool().render()
    assert image.size == (g.PILL_SIZE, g.PILL_SIZE) and image.mode == "RGBA"
    assert image.getpixel((0, 0))[3] == 0 and image.getpixel((g.PILL_SIZE - 1, g.PILL_SIZE - 1))[3] == 0
    centre = g.PILL_SIZE // 2
    assert image.getpixel((centre, centre)) == (255, 255, 255, 255)
    assert image.getpixel((centre, 0))[3] == 255 and image.getpixel((0, centre))[3] == 255        # the straight edges
    assert all(image.getpixel((x, y))[:3] == (255, 255, 255) for x in range(g.PILL_SIZE) for y in range(g.PILL_SIZE)
               if image.getpixel((x, y))[3] > 0)


def test_the_committed_texture_is_what_the_generator_makes():
    with Image.open(TEXTURE) as committed:
        assert committed.convert("RGBA").tobytes() == load_tool().render().convert("RGBA").tobytes()


def test_the_generator_writes_the_texture_where_it_is_told(tmp_path):
    load_tool().main(tmp_path / "out")
    assert (tmp_path / "out" / g.PILL_FILE).is_file()


# --- the "Updated" stamp on the key row (1.2.2) -----------------------------------------------------------------------------

def test_the_stamp_has_its_own_free_id_in_each_view_block():
    assert 9210 <= g.M_STAMP < 9250 and g.M_STAMP >= g.M_KEY_LBL_FIRST + g.KEY_MAX
    assert 9300 <= g.D_STAMP < 9400 and g.D_STAMP >= g.D_KEY_LBL_FIRST + g.KEY_MAX
    assert 11400 <= g.W_STAMP < 11500 and g.W_STAMP >= g.W_KEY_LBL_FIRST + g.KEY_MAX
    assert len({g.M_STAMP, g.D_STAMP, g.W_STAMP}) == 3


def test_the_stamp_sits_on_the_key_row_inside_the_safe_area():
    r = g.STAMP_RECT
    assert (r.top, r.height) == (g.KEY_TOP, g.KEY_HEIGHT)
    assert r.left >= g.SAFE_LEFT and r.left + r.width <= g.SAFE_RIGHT
    assert r.top >= g.SAFE_TOP and r.top + r.height <= g.SAFE_BOTTOM


def test_the_key_ends_at_least_16_px_before_the_stamp():
    assert g.KEY_LEFT + g.KEY_WIDTH <= g.STAMP_RECT.left - 16
    assert g.KEY_LEFT + g.KEY_WIDTH + g.STAMP_GAP <= g.STAMP_RECT.left


def test_the_key_and_the_stamp_never_overlap_however_many_calendars_there_are():
    for count in range(2, g.KEY_MAX + 1):
        plan = lay.plan_key([("A long calendar name %d" % i, "#4FC3F7") for i in range(count)])
        assert plan.hidden == 0 and len(plan.items) == count
        right = max(item.pill.left + item.pill.width for item in plan.items)
        assert right <= g.STAMP_RECT.left - 16


def test_the_stamp_box_holds_the_longest_text_the_label_can_show():
    longest = "Updated Wed 12:29 PM \u00b7 8 calendars not updating"
    assert len(longest) * g.CHAR_PX <= g.STAMP_RECT.width


# --- the view-switch hint (1.2.3) -------------------------------------------------------------------------------------------

def test_the_hint_ids_are_three_free_ids_after_the_view_groups_and_before_the_month_view():
    ids = (g.ID_HINT_GROUP, g.ID_HINT_BG, g.ID_HINT)
    assert ids == (9204, 9205, 9206)
    assert g.ID_WEEK_GROUP < min(ids) and max(ids) < g.M_TITLE
    assert not set(ids) & {first + i for _, first, count in pools() for i in range(count)}


def test_the_hint_card_is_centred_and_clear_of_the_header_and_the_key_row():
    left, top, width, height = g.HINT_RECT
    assert (left * 2 + width, top * 2 + height) == (1920, 1080)
    assert top > g.WEEK_HEAD_TOP + g.WEEK_HEAD_H > g.D_TIME_RECT.top + g.D_TIME_RECT.height     # under every header row
    assert top + height < g.KEY_TOP
    assert g.HINT_RECT.left >= g.SAFE_LEFT and g.HINT_RECT.left + g.HINT_RECT.width <= g.SAFE_RIGHT


def test_the_hint_shows_for_about_two_seconds():
    assert g.HINT_SECONDS == 2.0
