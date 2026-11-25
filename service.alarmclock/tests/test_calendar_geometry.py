"""calendar_geometry: the id ranges of the control pools, the one-line constants, and the pill texture generator."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from PIL import Image

from resources.lib import config
from resources.lib.aod import calendar_geometry as g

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


def test_the_id_pools_never_overlap_each_other_or_the_ids_of_other_groups():
    taken = {}
    singles = [g.ID_GROUP, g.ID_MONTH_GROUP, g.ID_DAY_GROUP, g.M_TITLE, g.M_TIME, g.M_DATE, g.M_NEXT, g.M_TODAY,
               g.D_TIME, g.D_DATE, g.D_NEXT, g.D_NOW, g.D_ALLDAY_MORE]
    for cid in singles:
        assert cid not in taken
        taken[cid] = "single"
    for name, first, count in pools():
        for cid in range(first, first + count):
            assert cid not in taken, (name, cid, taken.get(cid))
            taken[cid] = name
    reserved = set(range(9000, 9200)) | set(range(9400, 9404))                 # window, analog, ringing and the music band
    assert not reserved & set(taken)


def test_the_day_pool_sizes_fit_their_id_blocks():
    assert g.D_ALLDAY_MORE == g.D_ALLDAY_LBL_FIRST + 8 and g.ALLDAY_MAX <= 8
    assert g.D_LINE_FIRST + g.HOUR_LABELS <= g.D_HOUR_FIRST and g.D_HOUR_FIRST + g.HOUR_LABELS <= g.D_MORE_FIRST
    assert g.D_MORE_FIRST + g.MORE_LABELS <= g.D_PILL_IMG_FIRST
    assert g.D_PILL_IMG_FIRST + g.DAY_POOL <= g.D_PILL_LBL_FIRST and g.D_PILL_LBL_FIRST + g.DAY_POOL <= g.D_KEY_IMG_FIRST


def test_the_color_key_has_room_for_every_feed():
    assert g.KEY_MAX == config.MAX_FEEDS


def test_the_reserved_alarm_amber_is_the_marker_and_no_feed_may_use_it():
    assert g.MARKER_TINT == "FF" + config.RESERVED_COLOR[1:]


def test_a_month_pill_fits_one_line_of_the_small_font():
    assert g.MONTH_PILL_H >= 24
    assert g.MIN_PILL_MINUTES * g.PX_PER_MINUTE - 2 >= g.MONTH_PILL_H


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
