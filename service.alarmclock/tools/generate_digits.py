#!/usr/bin/env python3
"""Generate the AOD digit sprites (0-9 and the colon) in three weights.

Original artwork drawn from geometric strokes (lines, arcs, round caps); no fonts and no third-party
glyphs. The generated artwork is part of the add-on and licensed under GPL-2.0-or-later like the rest.

Output: resources/media/digits/<style>/<name>.png for style in thin|regular|bold and name in
0..9|colon. Every sprite is round(ADVANCE[ch] * 480) wide and 480 high, RGBA, pure white with
the shape in the alpha channel (the window tints it at runtime). Strokes are drawn at 4x and
downsampled with LANCZOS. Pillow is a development-only dependency.

Usage:
    python generate_digits.py [output_dir]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ADDON_ROOT = Path(__file__).resolve().parents[1]
if str(ADDON_ROOT) not in sys.path:
    sys.path.insert(0, str(ADDON_ROOT))

from resources.lib.aod.digits import ADVANCE, DIGIT_STYLES, GLYPHS, SOURCE_HEIGHT, glyph_name  # noqa: E402

SS = 4                                              # supersampling factor
STROKE = {"thin": 0.04, "regular": 0.08, "bold": 0.14}   # stroke width / height
MARGIN_X = 40                                       # outer bounds of a digit inside its 288 x 480 cell
Y_TOP, Y_BOTTOM = 36, 444                           # shared cap height and baseline


def _arc(cx, cy, rx, ry, start_deg, end_deg, step=2.0):
    """Points on an ellipse; screen coordinates (y down), angles increase clockwise, 270 = top."""
    n = max(2, int(abs(end_deg - start_deg) / step) + 1)
    pts = []
    for i in range(n + 1):
        t = math.radians(start_deg + (end_deg - start_deg) * i / n)
        pts.append((cx + rx * math.cos(t), cy + ry * math.sin(t)))
    return pts


def _bezier(p0, p1, p2, p3, n=48):
    pts = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        pts.append(tuple(u ** 3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t ** 3 * d
                         for a, b, c, d in zip(p0, p1, p2, p3)))
    return pts


def _digit_paths(ch, width, sw):
    """Centerline polylines for one digit; the stroke (sw wide, round caps) stays inside the cell margin."""
    left, right = MARGIN_X + sw / 2, width - MARGIN_X - sw / 2
    top, bottom = Y_TOP + sw / 2, Y_BOTTOM - sw / 2
    cx, cy = width / 2, (Y_TOP + Y_BOTTOM) / 2
    w, h = right - left, bottom - top
    rx = w / 2
    if ch == "0":
        r = rx
        return [_arc(cx, top + r, r, r, 180, 360) + _arc(cx, bottom - r, r, r, 0, 180)
                + [(left, top + r)]]
    if ch == "1":
        sx = cx + 0.08 * w
        return [[(left + 0.12 * w, top + 0.2 * h), (sx, top), (sx, bottom)]]
    if ch == "2":
        r = rx
        return [_arc(cx, top + r, r, r, 180, 395) + [(left, bottom), (right, bottom)]]
    if ch == "3":
        ry = h / 4
        return [_arc(cx, top + ry, rx, ry, 200, 450), _arc(cx, bottom - ry, rx, ry, 270, 520)]
    if ch == "4":
        sx = left + 0.72 * w
        bar = top + 0.68 * h
        return [[(sx, top), (left, bar), (right, bar)], [(sx, top), (sx, bottom)]]
    if ch == "5":
        ry = 0.31 * h
        ccy = bottom - ry                            # the bowl rests on the shared baseline
        bowl = _arc(cx, ccy, rx, ry, 225, 520)
        return [[(right, top), (left + 0.04 * w, top)] + bowl]
    if ch in ("6", "9"):
        ry = 0.30 * h
        ccy = bottom - ry
        bowl = _arc(cx, ccy, rx, ry, 0, 360)
        stem = _bezier((right - 0.06 * w, top + 0.04 * h), (left + 0.45 * w, top - 0.02 * h),
                       (left, ccy - 0.42 * h), (left, ccy))
        paths = [stem, bowl]
        if ch == "9":                                # a 6 turned half a turn about the cell center
            paths = [[(2 * cx - x, 2 * cy - y) for x, y in p] for p in paths]
        return paths
    if ch == "7":
        return [[(left, top), (right, top), (left + 0.3 * w, bottom)]]
    if ch == "8":
        ru, rl = 0.23 * h, 0.27 * h
        return [_arc(cx, top + ru, 0.88 * rx, ru, 0, 360), _arc(cx, bottom - rl, rx, rl, 0, 360)]
    raise ValueError(ch)


def _stroke(draw, pts, sw):
    """Stamp a disc along the polyline; this gives round caps and joins and clean curved edges."""
    r = sw * SS / 2
    step = max(1.0, r / 6)
    pts = [(x * SS, y * SS) for x, y in pts]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
        for i in range(n + 1):
            x, y = x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n
            draw.ellipse((x - r, y - r, x + r, y + r), fill=255)


def render(ch, style):
    """Return the RGBA sprite for one glyph."""
    width, height = round(ADVANCE[ch] * SOURCE_HEIGHT), SOURCE_HEIGHT
    sw = STROKE[style] * height
    mask = Image.new("L", (width * SS, height * SS), 0)
    draw = ImageDraw.Draw(mask)
    if ch == ":":
        r = sw * 0.55 + 6
        mid = (Y_TOP + Y_BOTTOM) / 2
        for y in (mid - 0.18 * (Y_BOTTOM - Y_TOP), mid + 0.18 * (Y_BOTTOM - Y_TOP)):
            x = width / 2
            draw.ellipse(((x - r) * SS, (y - r) * SS, (x + r) * SS, (y + r) * SS), fill=255)
    else:
        for path in _digit_paths(ch, width, sw):
            _stroke(draw, path, sw)
    mask = mask.resize((width, height), Image.LANCZOS)
    img = Image.new("RGBA", (width, height), (255, 255, 255, 0))   # RGB stays white; only alpha varies
    img.putalpha(mask)
    return img


def generate(out_dir) -> None:
    out = Path(out_dir)
    for style in DIGIT_STYLES:
        (out / style).mkdir(parents=True, exist_ok=True)
        for ch in GLYPHS:
            render(ch, style).save(out / style / (glyph_name(ch) + ".png"), optimize=True)


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    generate(argv[0] if argv else ADDON_ROOT / "resources" / "media" / "digits")


if __name__ == "__main__":
    main()
