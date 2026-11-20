#!/usr/bin/env python3
"""Generate the AOD analog clock faces: dial, hour, minute and second hands and the centre cap.

Original artwork drawn from geometric shapes (rotated bars, tapered strokes, discs) and, for the numerals of
the classic dial, the stroke digits of generate_digits.py; no fonts and no third-party artwork. The generated
artwork is part of the add-on and licensed under GPL-2.0-or-later like the rest.

Output: resources/media/analog/<face>/<layer>.png for face in classic|minimal|bold and layer in
dial|hour|minute|second|cap. Every image is RGBA, exactly 1080 x 1080, pure white with the shape in the alpha
channel (the window tints the hands at runtime; the dial stays white). Hands are drawn pointing up from the
exact image centre, so Kodi's rotate effect with center=auto turns them about the dial centre. Everything keeps
a 2 px empty frame. Strokes are drawn at 4x and downsampled with LANCZOS. Pillow is a development-only
dependency.

Usage:
    python generate_faces.py [output_dir]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

TOOLS_DIR = Path(__file__).resolve().parent
ADDON_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import generate_digits  # noqa: E402  (shares the stroke glyphs used for the numerals)

SIZE = 1080
SS = 4                      # supersampling factor
C = SIZE / 2                # the exact image centre, in continuous coordinates
FACES = ("classic", "minimal", "bold")
LAYERS = ("dial", "hour", "minute", "second", "cap")

# Hands: (length, base width, tip width, tail length). Widths taper linearly from the centre to the tip.
HANDS = {
    "classic": {"hour": (280, 34, 14, 0), "minute": (420, 24, 9, 0), "second": (436, 6, 6, 90)},
    "minimal": {"hour": (270, 12, 12, 0), "minute": (400, 8, 8, 0), "second": (420, 3, 3, 70)},
    "bold": {"hour": (250, 46, 38, 0), "minute": (380, 34, 28, 0), "second": (400, 12, 12, 100)},
}
CAP_RADIUS = {"classic": 24, "minimal": 14, "bold": 36}
# Dial marks: (inner radius, outer radius, width) of hour marks, of the quarter marks and of minute ticks.
DIAL = {
    "classic": {"hour": (444, 502, 14), "quarter": None, "tick": (482, 502, 4)},
    "minimal": {"hour": None, "quarter": (430, 502, 7), "tick": None},
    "bold": {"hour": (426, 502, 30), "quarter": (394, 502, 36), "tick": None},
}


def _blank():
    return Image.new("L", (SIZE * SS, SIZE * SS), 0)


def _finish(mask):
    img = Image.new("RGBA", (SIZE, SIZE), (255, 255, 255, 0))      # RGB stays white; only alpha varies
    img.putalpha(mask.resize((SIZE, SIZE), Image.LANCZOS))
    return img


def _stroke(draw, p0, p1, r0, r1):
    """Stamp discs from p0 (radius r0) to p1 (radius r1): a tapered stroke with round ends."""
    (x0, y0), (x1, y1) = [(x * SS, y * SS) for x, y in (p0, p1)]
    n = max(1, int(math.hypot(x1 - x0, y1 - y0)))
    for i in range(n + 1):
        t = i / n
        x, y, r = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, (r0 + (r1 - r0) * t) * SS
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)


def _bar(draw, angle_deg, r_in, r_out, width):
    """A flat-ended bar along the radius at `angle_deg` clockwise from 12, between two radii."""
    a = math.radians(angle_deg)
    ux, uy = math.sin(a), -math.cos(a)                 # outward direction (screen coordinates, y down)
    nx, ny = -uy, ux
    hw = width / 2
    pts = [(C + ux * r + nx * s * hw, C + uy * r + ny * s * hw) for r, s in
           ((r_in, -1), (r_out, -1), (r_out, 1), (r_in, 1))]
    draw.polygon([(x * SS, y * SS) for x, y in pts], fill=255)


def _numerals(mask, radius=345, height=150):
    """The 12, 3, 6 and 9 of the classic dial, scaled from the stroke digit sprites."""
    scale = height / generate_digits.SOURCE_HEIGHT
    gap = 4
    for text, angle in (("12", 0), ("3", 90), ("6", 180), ("9", 270)):
        glyphs = [generate_digits.render(ch, "regular") for ch in text]
        glyphs = [g.resize((max(1, round(g.width * scale)), height), Image.LANCZOS) for g in glyphs]
        width = sum(g.width for g in glyphs) + gap * (len(glyphs) - 1)
        strip = Image.new("L", (width, height), 0)
        x = 0
        for g in glyphs:
            strip.paste(g.getchannel("A"), (x, 0))
            x += g.width + gap
        a = math.radians(angle)
        cx, cy = C + radius * math.sin(a), C - radius * math.cos(a)
        box = (round(cx * SS - width * SS / 2), round(cy * SS - height * SS / 2))
        big = strip.resize((width * SS, height * SS), Image.LANCZOS)
        layer = _blank()
        layer.paste(big, box)
        mask.paste(ImageChops.lighter(mask, layer))


def render_dial(face):
    mask = _blank()
    draw = ImageDraw.Draw(mask)
    spec = DIAL[face]
    if spec["tick"]:
        for minute in range(60):
            if minute % 5:
                _bar(draw, minute * 6, *spec["tick"])
    for hour in range(12):
        key = "quarter" if hour % 3 == 0 and spec["quarter"] else "hour"
        if spec[key]:
            _bar(draw, hour * 30, *spec[key])
    if face == "classic":
        _numerals(mask)
    return _finish(mask)


def render_hand(face, hand):
    length, base, tip, tail = HANDS[face][hand]
    mask = _blank()
    draw = ImageDraw.Draw(mask)
    _stroke(draw, (C, C), (C, C - length), base / 2, tip / 2)
    if tail:
        _stroke(draw, (C, C), (C, C + tail), base / 2, base / 2)
    return _finish(mask)


def render_cap(face):
    mask = _blank()
    r = CAP_RADIUS[face] * SS
    ImageDraw.Draw(mask).ellipse((C * SS - r, C * SS - r, C * SS + r, C * SS + r), fill=255)
    return _finish(mask)


def render(face, layer):
    if layer == "dial":
        return render_dial(face)
    if layer == "cap":
        return render_cap(face)
    return render_hand(face, layer)


def generate(out_dir) -> None:
    out = Path(out_dir)
    for face in FACES:
        (out / face).mkdir(parents=True, exist_ok=True)
        for layer in LAYERS:
            render(face, layer).save(out / face / (layer + ".png"), optimize=True)


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    generate(argv[0] if argv else ADDON_ROOT / "resources" / "media" / "analog")


if __name__ == "__main__":
    main()
