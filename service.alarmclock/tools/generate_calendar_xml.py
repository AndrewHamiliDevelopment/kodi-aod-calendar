#!/usr/bin/env python3
"""Generate the calendar control group (id 9200) of the AOD skin and write it into aod.xml.

The group has ~140 near-identical controls (42 day labels, 42 alarm markers, headers, week numbers, the
right pane), so it is rendered from the geometry in resources/lib/aod/modes_calendar.py. The region of
aod.xml between the marker comments below is replaced; tests assert the committed XML contains
render_group() verbatim, so the file cannot drift from this generator.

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

from resources.lib.aod import modes_calendar as m  # noqa: E402

DEFAULT_XML = ROOT / "resources" / "skins" / "Default" / "1080i" / "aod.xml"
BEGIN = "<!-- calendar:begin -->"
END = "<!-- calendar:end -->"
INDENT = "      "                      # the group is a child of the root group 9000

WHITE = "FFFFFFFF"
GREY = "88FFFFFF"
SOFT = "CCFFFFFF"

PANE_LEFT, PANE_WIDTH = 1260, 564     # right pane, right edge 1824
WEEK_LEFT, WEEK_WIDTH = 90, 80
MONTH_LEFT, MONTH_TOP, MONTH_WIDTH, MONTH_HEIGHT = 170, 110, 980, 80


def _control(kind: str, cid: int, rect, fields: List[str], depth: int = 1) -> List[str]:
    left, top, width, height = rect
    pad = INDENT + "  " * depth
    lines = [pad + '<control type="%s" id="%d">' % (kind, cid)]
    for tag, value in (("left", left), ("top", top), ("width", width), ("height", height)):
        lines.append(pad + "  <%s>%d</%s>" % (tag, value, tag))
    lines += [pad + "  " + f for f in fields]
    lines.append(pad + "</control>")
    return lines


def _label(cid: int, rect, font: str, color: str, align: str) -> List[str]:
    return _control("label", cid, rect, [
        "<align>%s</align>" % align, "<aligny>center</aligny>", "<font>%s</font>" % font,
        "<textcolor>%s</textcolor>" % color, "<label></label>"])


def _image(cid: int, rect) -> List[str]:
    return _control("image", cid, rect, ["<aspectratio>stretch</aspectratio>"])


def render_group() -> str:
    lines = [INDENT + '<control type="group" id="%d">' % m.ID_GROUP,
             INDENT + "  <visible>String.IsEqual(Window.Property(mode),calendar)</visible>"]
    lines += _label(m.ID_MONTH, (MONTH_LEFT, MONTH_TOP, MONTH_WIDTH, MONTH_HEIGHT), "font60", WHITE, "left")
    for column in range(m.COLUMNS):
        lines += _label(m.ID_WEEKDAY_FIRST + column,
                        (m.cell_left(column), m.HEADER_TOP, m.CELL_WIDTH, m.HEADER_HEIGHT),
                        "font37", SOFT, "center")
    for i in range(m.CELLS):
        row, column = divmod(i, m.COLUMNS)
        lines += _label(m.ID_DAY_FIRST + i, (m.cell_left(column), m.cell_top(row), m.CELL_WIDTH, m.CELL_HEIGHT),
                        "font45", WHITE, "center")
    for row in range(m.ROWS):
        lines += _label(m.ID_WEEK_FIRST + row, (WEEK_LEFT, m.cell_top(row), WEEK_WIDTH, m.CELL_HEIGHT),
                        "font37", GREY, "right")
    lines += _image(m.ID_TODAY, (m.cell_left(0) + m.TODAY_INSET, m.cell_top(0), m.TODAY_WIDTH, m.CELL_HEIGHT))
    for i in range(m.CELLS):
        row, column = divmod(i, m.COLUMNS)
        lines += _image(m.ID_MARKER_FIRST + i, (m.cell_left(column) + m.MARKER_DX, m.cell_top(row) + m.MARKER_DY,
                                                m.MARKER_SIZE, m.MARKER_SIZE))
    lines += _label(m.ID_TIME, (PANE_LEFT, 340, PANE_WIDTH, 110), "font_clock", WHITE, "center")
    lines += _label(m.ID_DATE, (PANE_LEFT, 470, PANE_WIDTH, 70), "font52_title", WHITE, "center")
    lines += _label(m.ID_NEXT, (PANE_LEFT, 560, PANE_WIDTH, 60), "font37", SOFT, "center")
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
