"""Pure layout of digit-sprite rows (Kodi's skin fonts top out at 70 px, so big digits are images)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

DIGIT_STYLES = ("thin", "regular", "bold")
GLYPHS = "0123456789:"
SOURCE_HEIGHT = 480
# Advance width divided by digit height; shared with tools/generate_digits.py.
ADVANCE = {"0": 0.60, "1": 0.60, "2": 0.60, "3": 0.60, "4": 0.60,
           "5": 0.60, "6": 0.60, "7": 0.60, "8": 0.60, "9": 0.60, ":": 0.28, " ": 0.28}

_ALIGNS = ("left", "center", "right")


@dataclass(frozen=True)
class Glyph:
    char: str
    x: int
    y: int
    w: int
    h: int
    texture: str


def glyph_name(char: str) -> str:
    """File stem of a glyph sprite: the character itself, or "colon"."""
    if char == ":":
        return "colon"
    if len(char) == 1 and char in GLYPHS:
        return char
    raise ValueError("no sprite for character %r" % (char,))


def glyph_texture(char: str, style: str) -> str:
    if style not in DIGIT_STYLES:
        raise ValueError("unknown digit style: %r" % (style,))
    return "builtin:digits/%s/%s" % (style, glyph_name(char))


def _advance(char: str, height_px: int) -> int:
    if char not in ADVANCE:
        raise ValueError("unsupported character %r" % (char,))
    return round(ADVANCE[char] * height_px)


def row_width(text: str, height_px: int) -> int:
    return sum(_advance(c, height_px) for c in text)


def plan_digit_row(text: str, height_px: int, style: str, align: str = "left",
                   box_w: Optional[int] = None) -> List[Glyph]:
    """Place the glyphs of `text` packed by advance; spaces advance but draw nothing.

    With align center/right the row is positioned inside `box_w` (a row wider than the box starts at 0).
    """
    if style not in DIGIT_STYLES:
        raise ValueError("unknown digit style: %r" % (style,))
    if align not in _ALIGNS:
        raise ValueError("unknown align: %r" % (align,))
    width = row_width(text, height_px)          # validates every character
    if align != "left" and box_w is None:
        raise ValueError("align %r needs box_w" % (align,))
    offset = 0
    if align == "center":
        offset = max(0, (box_w - width) // 2)
    elif align == "right":
        offset = max(0, box_w - width)
    glyphs = []
    x = offset
    for char in text:
        w = _advance(char, height_px)
        if char != " ":
            glyphs.append(Glyph(char, x, 0, w, height_px, glyph_texture(char, style)))
        x += w
    return glyphs


def fit_height(template: str, max_width: int) -> int:
    """Largest height h >= 1 with row_width(template, h) <= max_width (1 if even h = 1 does not fit)."""
    if row_width(template, 1) > max_width:      # also validates the characters
        return 1
    lo, hi = 1, 2                               # lo always fits; double hi until it does not
    while row_width(template, hi) <= max_width and hi < 1 << 24:
        lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if row_width(template, mid) <= max_width:
            lo = mid
        else:
            hi = mid
    return lo
