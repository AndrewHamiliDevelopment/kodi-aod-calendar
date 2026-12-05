#!/usr/bin/env python3
"""Generate the calendar control group (id 9200) of the AOD skin and write it into aod.xml.

The group is ~900 near-identical controls: the month view (42 day boxes with a number, a "+N" label, an alarm marker
and MONTH_CAP pills each), the day view (hour and half-hour lines, hour and :30 labels, all-day pills, the timed-pill pool, "+N"
labels) and the week view (seven day columns: headers, all-day pills, hour and half-hour lines, a timed-pill pool per
day, "+N" labels), all as fixed pools that Python only repositions, tints and fills. It is rendered from the ids and geometry in
resources/lib/aod/calendar_geometry.py (and calendar_layout.month_pill_rect), so the pill cap, the day view's pool and
the font are one-line changes there. The region of aod.xml between the marker comments below is replaced; tests
assert the committed XML contains render_group() verbatim, so the file cannot drift from this generator.

Every pill image declares the rounded texture with `border`, so Kodi keeps the corners unscaled and stretches only the
middle (tools/generate_pill.py makes the texture), and starts fully transparent (`colordiffuse` 00FFFFFF): nothing is
drawn until Python tints it with its calendar's color.

Usage (needs the dev environment, the add-on package imports the Kodi stubs):
    python tools/generate_calendar_xml.py [path/to/aod.xml]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from resources.lib.aod import calendar_geometry as g  # noqa: E402
from resources.lib.aod import calendar_grid as grid  # noqa: E402
from resources.lib.aod import calendar_layout as lay  # noqa: E402
from resources.lib.aod.calendar_geometry import Rect  # noqa: E402

DEFAULT_XML = ROOT / "resources" / "skins" / "Default" / "1080i" / "aod.xml"
BEGIN = "<!-- calendar:begin -->"
END = "<!-- calendar:end -->"
INDENT = "      "                      # the group is a child of the root group 9000

MODE_CONDITION = "String.IsEqual(Window.Property(mode),calendar)"
MONTH_CONDITION = "String.IsEqual(Window.Property(calendar_view),month)"
WEEK_CONDITION = "String.IsEqual(Window.Property(calendar_view),week)"
HINT_CONDITION = "!String.IsEmpty(Window.Property(%s))" % g.HINT_PROPERTY
# the default view when unset (or anything else)
DAY_CONDITION = ("!String.IsEqual(Window.Property(calendar_view),month) + "
                 "!String.IsEqual(Window.Property(calendar_view),week)")


def _pad(depth: int) -> str:
    return INDENT + "  " * depth


def _control(kind: str, cid: int, rect: Rect, fields: List[str], depth: int) -> List[str]:
    pad = _pad(depth)
    lines = [pad + '<control type="%s" id="%d">' % (kind, cid)]
    for tag, value in zip(("left", "top", "width", "height"), rect):
        lines.append(pad + "  <%s>%d</%s>" % (tag, value, tag))
    lines += [pad + "  " + f for f in fields]
    lines.append(pad + "</control>")
    return lines


def _label(cid: int, rect: Rect, font: str, color: str, align: str, depth: int) -> List[str]:
    return _control("label", cid, rect, [
        "<align>%s</align>" % align, "<aligny>center</aligny>", "<font>%s</font>" % font,
        "<textcolor>%s</textcolor>" % color, "<label></label>"], depth)


def _image(cid: int, rect: Rect, depth: int, rounded: bool = False, tint: str = g.INVISIBLE) -> List[str]:
    """An image control. `rounded`: the pill texture with its unscaled corners, transparent (`tint`) until tinted."""
    fields = ["<aspectratio>stretch</aspectratio>"]
    if rounded:
        fields += ['<texture border="%d">%s</texture>' % (g.PILL_RADIUS, g.PILL_FILE),
                   "<colordiffuse>%s</colordiffuse>" % tint]
    return _control("image", cid, rect, fields, depth)


def _group(cid: int, condition: str, body: List[str], depth: int) -> List[str]:
    pad = _pad(depth)
    return ([pad + '<control type="group" id="%d">' % cid, pad + "  <visible>%s</visible>" % condition]
            + body + [pad + "</control>"])


def _pill_pool(img_first: int, lbl_first: int, rects: List[Rect], depth: int) -> List[str]:
    """Pill images (all of them first) and then their labels, so every label is drawn above every image."""
    lines = []              # type: List[str]
    for i, rect in enumerate(rects):
        lines += _image(img_first + i, rect, depth, rounded=True)
    for i, rect in enumerate(rects):
        lines += _label(lbl_first + i, lay.text_rect(rect), g.FONT_SMALL, "FF000000", "left", depth)
    return lines


def _key_pool(img_first: int, lbl_first: int, depth: int) -> List[str]:
    return _pill_pool(img_first, lbl_first, [Rect(g.KEY_LEFT, g.KEY_TOP, 120, g.KEY_HEIGHT)] * g.KEY_MAX, depth)


def _stamp(cid: int, depth: int) -> List[str]:
    """The "Updated 09:29" label at the right end of the color key row (empty until the mode sets it)."""
    return _label(cid, g.STAMP_RECT, g.FONT_SMALL, g.SOFT, "right", depth)


def hint_group(depth: int) -> List[str]:
    """The view-switch hint: a dark card and a centred label that shows Window.Property(calendar_hint). The group is
    visible only while that property is not empty (CalendarMode sets it for g.HINT_SECONDS), so no control is touched to
    show or hide it. One group for all views, outside their groups."""
    body = _image(g.ID_HINT_BG, g.HINT_RECT, depth + 1, rounded=True, tint=g.HINT_TINT)
    body += _control("label", g.ID_HINT, g.HINT_RECT, [
        "<align>center</align>", "<aligny>center</aligny>", "<font>%s</font>" % g.HINT_FONT,
        "<textcolor>%s</textcolor>" % g.WHITE, "<label>$INFO[Window.Property(%s)]</label>" % g.HINT_PROPERTY], depth + 1)
    return _group(g.ID_HINT_GROUP, HINT_CONDITION, body, depth)


# --- month view ------------------------------------------------------------------------------------------------------------

def month_body(depth: int) -> List[str]:
    lines = []              # type: List[str]
    for i in range(g.CELLS):
        lines += _image(g.M_BOX_FIRST + i, grid.cell_rect(i), depth, rounded=True)
    lines += _image(g.M_TODAY, grid.cell_rect(0), depth, rounded=True)
    for i in range(g.CELLS):
        row, column = divmod(i, g.COLUMNS)
        left, top = grid.cell_left(column), grid.cell_top(row)
        lines += _label(g.M_NUM_FIRST + i, Rect(left + 10, top, 64, g.NUM_HEIGHT), g.FONT_SMALL, g.WHITE, "left", depth)
        lines += _label(g.M_PLUS_FIRST + i,
                        Rect(left + g.CELL_WIDTH - g.PILL_INSET_X - g.PLUS_WIDTH - 6, top, g.PLUS_WIDTH, g.NUM_HEIGHT),
                        g.FONT_SMALL, g.SOFT, "right", depth)
        lines += _image(g.M_MARK_FIRST + i, Rect(left + g.MARKER_DX, top + g.MARKER_DY, g.MARKER_SIZE, g.MARKER_SIZE),
                        depth)
    for row in range(g.ROWS):
        lines += _label(g.M_WEEK_FIRST + row, Rect(g.WEEK_LEFT, grid.cell_top(row), g.WEEK_WIDTH, g.NUM_HEIGHT),
                        g.FONT_SMALL, g.GREY, "right", depth)
    for column in range(g.COLUMNS):
        lines += _label(g.M_WEEKDAY_FIRST + column,
                        Rect(grid.cell_left(column), g.WEEKDAY_TOP, g.CELL_WIDTH, g.WEEKDAY_HEIGHT),
                        g.FONT_SMALL, g.SOFT, "center", depth)
    lines += _label(g.M_TITLE, g.M_TITLE_RECT, g.FONT_TITLE, g.WHITE, "left", depth)
    lines += _label(g.M_TIME, g.M_TIME_RECT, g.FONT_TIME, g.WHITE, "right", depth)
    lines += _label(g.M_DATE, g.M_DATE_RECT, g.FONT_INFO, g.WHITE, "right", depth)
    lines += _label(g.M_NEXT, g.M_NEXT_RECT, g.FONT_INFO, g.SOFT, "right", depth)
    cells = [lay.month_pill_rect(i, slot) for i in range(g.CELLS) for slot in range(g.MONTH_CAP)]
    lines += _pill_pool(g.M_PILL_IMG_FIRST, g.M_PILL_LBL_FIRST, cells, depth)
    lines += _key_pool(g.M_KEY_IMG_FIRST, g.M_KEY_LBL_FIRST, depth)
    lines += _stamp(g.M_STAMP, depth)
    return lines


# --- day view ----------------------------------------------------------------------------------------------------------------

def day_body(depth: int) -> List[str]:
    lines = []              # type: List[str]
    lines += _label(g.D_TIME, g.D_TIME_RECT, g.FONT_TIME, g.WHITE, "left", depth)
    lines += _label(g.D_DATE, g.D_DATE_RECT, g.FONT_INFO, g.WHITE, "left", depth)
    lines += _label(g.D_NEXT, g.D_NEXT_RECT, g.FONT_INFO, g.SOFT, "right", depth)
    for i in range(g.HOUR_LABELS):
        lines += _image(g.D_LINE_FIRST + i, Rect(g.LINE_LEFT, g.TL_TOP, g.SAFE_RIGHT - g.LINE_LEFT, 1), depth)
    for i in range(g.HALF_LINES):
        lines += _image(g.D_HALF_FIRST + i, Rect(g.LINE_LEFT, g.TL_TOP, g.SAFE_RIGHT - g.LINE_LEFT, 1), depth)
    for i in range(g.HOUR_LABELS):
        lines += _label(g.D_HOUR_FIRST + i,
                        Rect(g.HOUR_LABEL_LEFT, g.TL_TOP - g.LINE_H // 2, g.HOUR_LABEL_WIDTH, g.LINE_H),
                        g.FONT_SMALL, g.SOFT, "right", depth)
    for i in range(g.HALF_LABELS):
        lines += _label(g.D_HALF_LBL_FIRST + i,
                        Rect(g.HOUR_LABEL_LEFT, g.TL_TOP - g.LINE_H // 2, g.HOUR_LABEL_WIDTH, g.LINE_H),
                        g.FONT_SMALL, g.HALF_LABEL_COLOR, "right", depth)
    allday = [Rect(g.ALLDAY_LEFT, g.ALLDAY_TOP, 120, g.ALLDAY_HEIGHT)] * g.ALLDAY_MAX
    lines += _pill_pool(g.D_ALLDAY_IMG_FIRST, g.D_ALLDAY_LBL_FIRST, allday, depth)
    lines += _label(g.D_ALLDAY_MORE, Rect(g.ALLDAY_LEFT, g.ALLDAY_TOP, g.ALLDAY_MORE_WIDTH, g.ALLDAY_HEIGHT),
                    g.FONT_SMALL, g.SOFT, "left", depth)
    timed = [Rect(g.PILLS_LEFT, g.TL_TOP, g.PILLS_WIDTH, g.PILL_MIN_H)] * g.DAY_POOL
    lines += _pill_pool(g.D_PILL_IMG_FIRST, g.D_PILL_LBL_FIRST, timed, depth)
    lines += _image(g.D_NOW, Rect(g.LINE_LEFT, lay.line_y(g.WINDOW_BEFORE) - g.NOW_HEIGHT // 2,
                                  g.SAFE_RIGHT - g.LINE_LEFT, g.NOW_HEIGHT), depth)
    for i in range(g.MORE_LABELS):
        lines += _label(g.D_MORE_FIRST + i, Rect(g.PILLS_RIGHT, g.TL_TOP, g.MORE_WIDTH, g.LINE_H), g.FONT_SMALL,
                        g.SOFT, "right", depth)
    lines += _key_pool(g.D_KEY_IMG_FIRST, g.D_KEY_LBL_FIRST, depth)
    lines += _stamp(g.D_STAMP, depth)
    return lines


# --- week view -----------------------------------------------------------------------------------------------------------------

def week_body(depth: int) -> List[str]:
    lines = []              # type: List[str]
    width = g.WEEK_DAYS * g.WEEK_COL_W
    lines += _image(g.W_TODAY, lay.week_today_rect(0), depth, rounded=True)
    for i in range(g.WEEK_HALF_MARKS):
        lines += _image(g.W_HALF_FIRST + i, Rect(g.WEEK_GRID_LEFT, g.WEEK_GRID_TOP, width, 1), depth)
    for i in range(g.WEEK_HOUR_MARKS):
        lines += _image(g.W_LINE_FIRST + i, Rect(g.WEEK_GRID_LEFT, g.WEEK_GRID_TOP, width, 1), depth)
    for i in range(g.WEEK_HOUR_MARKS):
        lines += _label(g.W_HOUR_FIRST + i,
                        Rect(g.HOUR_LABEL_LEFT, g.WEEK_GRID_TOP - g.LINE_H // 2, g.HOUR_LABEL_WIDTH, g.LINE_H),
                        g.FONT_SMALL, g.SOFT, "right", depth)
    for i in range(g.WEEK_HALF_LABELS):
        lines += _label(g.W_HALF_LBL_FIRST + i,
                        Rect(g.HOUR_LABEL_LEFT, g.WEEK_GRID_TOP - g.LINE_H // 2, g.HOUR_LABEL_WIDTH, g.LINE_H),
                        g.FONT_SMALL, g.HALF_LABEL_COLOR, "right", depth)
    lines += _label(g.W_TIME, g.W_TIME_RECT, g.FONT_TIME, g.WHITE, "left", depth)
    lines += _label(g.W_DATE, g.W_DATE_RECT, g.FONT_INFO, g.WHITE, "left", depth)
    lines += _label(g.W_NEXT, g.W_NEXT_RECT, g.FONT_INFO, g.SOFT, "right", depth)
    for i in range(g.WEEK_DAYS):
        lines += _label(g.W_HEAD_FIRST + i, lay.week_head_rect(i), g.FONT_SMALL, g.SOFT, "center", depth)
    for i in range(g.WEEK_DAYS):
        lines += _image(g.W_MARK_FIRST + i, lay.week_marker_rect(i), depth)
    allday = [Rect(lay.week_area(i)[0], g.WEEK_ALLDAY_TOP, lay.week_area(i)[1], g.WEEK_ALLDAY_H)
              for i in range(g.WEEK_DAYS)]
    lines += _pill_pool(g.W_ALLDAY_IMG_FIRST, g.W_ALLDAY_LBL_FIRST, allday, depth)
    for i in range(g.WEEK_DAYS):
        lines += _label(g.W_ALLDAY_MORE_FIRST + i, lay.week_all_day_more_rect(i), g.FONT_SMALL, g.SOFT, "right", depth)
    timed = [Rect(lay.week_area(day)[0], g.WEEK_GRID_TOP, lay.week_area(day)[1], g.PILL_MIN_H)
             for day in range(g.WEEK_DAYS) for _ in range(g.WEEK_DAY_POOL)]
    lines += _pill_pool(g.W_PILL_IMG_FIRST, g.W_PILL_LBL_FIRST, timed, depth)
    lines += _image(g.W_NOW, Rect(g.WEEK_GRID_LEFT, g.WEEK_GRID_TOP, g.WEEK_COL_W, g.NOW_HEIGHT), depth)
    for i in range(g.WEEK_DAYS * g.WEEK_MORE_PER_DAY):
        strip = lay.week_more_rect(i // g.WEEK_MORE_PER_DAY, 0, *g.WEEK_DEFAULT_RANGE)
        lines += _label(g.W_MORE_FIRST + i, strip, g.FONT_SMALL, g.SOFT, "right", depth)
    lines += _key_pool(g.W_KEY_IMG_FIRST, g.W_KEY_LBL_FIRST, depth)
    lines += _stamp(g.W_STAMP, depth)
    return lines


def render_group() -> str:
    lines = [INDENT + '<control type="group" id="%d">' % g.ID_GROUP,
             INDENT + "  <visible>%s</visible>" % MODE_CONDITION]
    lines += _group(g.ID_MONTH_GROUP, MONTH_CONDITION, month_body(2), 1)
    lines += _group(g.ID_DAY_GROUP, DAY_CONDITION, day_body(2), 1)
    lines += _group(g.ID_WEEK_GROUP, WEEK_CONDITION, week_body(2), 1)
    lines += hint_group(1)
    lines.append(INDENT + "</control>")
    return "\n".join(lines)


_REGION = re.compile(r"(%s\n)(?:.*?\n)?([ ]*%s)" % (re.escape(BEGIN), re.escape(END)), re.DOTALL)


def rewrite(text: str) -> str:
    """`text` with the region between the marker comments replaced by render_group()."""
    if not _REGION.search(text):
        raise ValueError("aod.xml has no %s ... %s region" % (BEGIN, END))
    group = render_group()
    return _REGION.sub(lambda mo: mo.group(1) + group + "\n" + mo.group(2), text, count=1)


def main(path: Path = DEFAULT_XML) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(rewrite(text), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_XML)
