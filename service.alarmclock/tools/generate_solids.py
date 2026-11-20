#!/usr/bin/env python3
"""Generate the two solid-color textures the AOD window tints (white.png, black.png).

Both are 4x4 and fully opaque. The window shows the background and the dim overlay by pointing an
image control at one of them and setting its diffuse color.

Original, plain generated textures (no third-party material). The output is part of the add-on and licensed under
GPL-2.0-or-later like the rest.

Usage:
    python generate_solids.py [output_dir]    (default: ../resources/media)
"""
import os
import sys

from PIL import Image

SIZE = 4


def main(out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    for name, rgb in (("white.png", (255, 255, 255)), ("black.png", (0, 0, 0))):
        Image.new("RGBA", (SIZE, SIZE), rgb + (255,)).save(os.path.join(out_dir, name), optimize=True)


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "..", "resources", "media"))
