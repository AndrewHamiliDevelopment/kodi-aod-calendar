#!/usr/bin/env python3
"""Generate the rounded texture the calendar views tint into pills (pill.png).

Every event pill, day box, today highlight and color-key chip of the calendar views is one image control showing this
texture, tinted with `setColorDiffuse` (white times the calendar's color). The skin declares it as
`<texture border="PILL_RADIUS">pill.png</texture>`, so Kodi keeps the PILL_RADIUS pixel corners unscaled and
stretches only the middle: the rounded ends do not distort at any pill size (see calendar_geometry).

The texture is PILL_SIZE x PILL_SIZE, pure white, with the rounded rectangle in the alpha channel (drawn at 8x and
downsampled with LANCZOS for clean edges). Original plain generated artwork, part of the add-on and licensed under
GPL-2.0-or-later like the rest. Pillow is a development-only dependency.

Usage:
    python generate_pill.py [output_dir]    (default: ../resources/skins/Default/media)
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ADDON_ROOT = Path(__file__).resolve().parents[1]
if str(ADDON_ROOT) not in sys.path:
    sys.path.insert(0, str(ADDON_ROOT))

from resources.lib.aod import calendar_geometry as g  # noqa: E402

SS = 8                                              # supersampling factor


def render() -> Image.Image:
    big = g.PILL_SIZE * SS
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=g.PILL_RADIUS * SS, fill=255)
    alpha = mask.resize((g.PILL_SIZE, g.PILL_SIZE), Image.LANCZOS)
    out = Image.new("RGBA", (g.PILL_SIZE, g.PILL_SIZE), (255, 255, 255, 0))
    out.putalpha(alpha)
    return out


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    render().save(out_dir / g.PILL_FILE, optimize=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ADDON_ROOT / "resources" / "skins" / "Default" / "media")
