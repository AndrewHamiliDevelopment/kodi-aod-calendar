#!/usr/bin/env python3
"""Generate the add-on's store artwork: icon.png (256 x 256) and fanart.jpg (1920 x 1080).

A stylised clock face: dark background, light arcs and tick marks, two hands and a small warm accent. Drawn from simple
shapes (arcs, lines, discs); no fonts and no third-party images. The fanart also reuses the add-on's own digit sprites
(resources/media/digits/thin). Everything is drawn at 4x (icon) or 2x (fanart) and downsampled with LANCZOS, and nothing
is random, so running it twice gives the same files. Released with the add-on (GPL-2.0-or-later); the shapes are original.
Pillow is a development-only dependency.

Usage:
    python generate_store_assets.py [output_dir]      # default: the add-on root (next to addon.xml)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ADDON_ROOT = Path(__file__).resolve().parents[1]
DIGITS = ADDON_ROOT / "resources" / "media" / "digits" / "thin"

BG_TOP = (14, 18, 27)
BG_BOTTOM = (7, 9, 14)
LIGHT = (232, 236, 243)
DIM = (74, 86, 108)
ACCENT = (255, 176, 66)
ICON_SIZE = 256
FANART_SIZE = (1920, 1080)
FANART_TIME = "10:10"


def _gradient(size, top, bottom):
    width, height = size
    img = Image.new("RGB", size, top)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(1, height - 1)
        draw.line([(0, y), (width, y)], fill=tuple(int(round(a + (b - a) * t)) for a, b in zip(top, bottom)))
    return img


def _polar(cx, cy, r, deg):
    """Screen point at `deg` clockwise from 12 o'clock."""
    rad = math.radians(deg)
    return cx + r * math.sin(rad), cy - r * math.cos(rad)


def _round_line(draw, p, q, width, fill):
    draw.line([p, q], fill=fill, width=int(round(width)))
    r = width / 2.0
    for x, y in (p, q):
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def draw_dial(draw, cx, cy, radius, light, dim, accent, hour_deg=305.0, minute_deg=60.0):
    """A minimalist dial: an open ring (gap at the top right), 12 ticks, an hour hand, a minute hand and an accent dot."""
    ring = max(2.0, radius * 0.045)
    box = [cx - radius, cy - radius, cx + radius, cy + radius]
    # PIL arcs run clockwise from 3 o'clock; leave a gap between 12 and 2 o'clock for the "alarm" notch.
    draw.arc(box, start=-60, end=270, fill=light, width=int(round(ring)))
    for i in range(12):
        deg = i * 30.0
        major = i % 3 == 0
        inner = radius * (0.76 if major else 0.82)
        outer = radius * 0.90
        _round_line(draw, _polar(cx, cy, inner, deg), _polar(cx, cy, outer, deg),
                    ring * (0.9 if major else 0.55), light if major else dim)
    _round_line(draw, (cx, cy), _polar(cx, cy, radius * 0.46, hour_deg), ring * 1.5, light)
    _round_line(draw, (cx, cy), _polar(cx, cy, radius * 0.70, minute_deg), ring * 1.0, light)
    # the accent: a small disc where the ring opens, plus the hub
    ax, ay = _polar(cx, cy, radius, 30.0)
    dot = ring * 1.6
    draw.ellipse([ax - dot, ay - dot, ax + dot, ay + dot], fill=accent)
    hub = ring * 1.3
    draw.ellipse([cx - hub, cy - hub, cx + hub, cy + hub], fill=accent)


def make_icon(size=ICON_SIZE):
    ss = 4
    big = _gradient((size * ss, size * ss), BG_TOP, BG_BOTTOM)
    draw = ImageDraw.Draw(big)
    c = size * ss / 2.0
    draw_dial(draw, c, c, size * ss * 0.38, LIGHT, DIM, ACCENT)
    return big.resize((size, size), Image.LANCZOS)


def _paste_digits(canvas, text, left, top, height, color, alpha=0.92):
    """Paste the thin digit sprites for `text` (digits and colon) scaled to `height`; returns the right edge."""
    x = left
    for ch in text:
        name = "colon" if ch == ":" else ch
        sprite = Image.open(str(DIGITS / (name + ".png"))).convert("RGBA")
        w = max(1, int(round(sprite.width * height / float(sprite.height))))
        sprite = sprite.resize((w, height), Image.LANCZOS)
        mask = sprite.getchannel("A").point(lambda v: int(v * alpha))
        canvas.paste(Image.new("RGB", (w, height), color), (int(x), int(top)), mask)
        x += w
    return x


def make_fanart(size=FANART_SIZE):
    ss = 2
    w, h = size
    big = _gradient((w * ss, h * ss), BG_TOP, BG_BOTTOM)
    draw = ImageDraw.Draw(big)
    draw_dial(draw, 1540 * ss, 540 * ss, 340 * ss, (60, 72, 94), (38, 46, 62), (120, 90, 48))
    fanart = big.resize(size, Image.LANCZOS)
    # the big thin digits on the left, drawn at full size from the add-on's own sprites
    digit_h = 340
    _paste_digits(fanart, FANART_TIME, 120, (h - digit_h) // 2 - 20, digit_h, LIGHT)
    draw = ImageDraw.Draw(fanart)
    draw.rectangle([126, h // 2 + digit_h // 2 + 22, 126 + 150, h // 2 + digit_h // 2 + 28], fill=ACCENT)
    return fanart


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    out = Path(argv[0]) if argv else ADDON_ROOT
    out.mkdir(parents=True, exist_ok=True)
    make_icon().save(str(out / "icon.png"), "PNG", optimize=True)
    make_fanart().save(str(out / "fanart.jpg"), "JPEG", quality=88, optimize=True, progressive=False, subsampling=0)
    print("wrote %s and %s" % (out / "icon.png", out / "fanart.jpg"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
