from __future__ import annotations

import importlib.util
from collections import deque
from pathlib import Path

import pytest

Image = pytest.importorskip("PIL.Image")

from resources.lib.aod import digits

ADDON_ROOT = Path(__file__).resolve().parents[1]
MEDIA = ADDON_ROOT / "resources" / "media" / "digits"


def sprite_path(style, ch):
    return MEDIA / style / ("colon.png" if ch == ":" else ch + ".png")


def _pixels(img):
    raw = img.tobytes()
    return [tuple(raw[i:i + 4]) for i in range(0, len(raw), 4)]


def load(style, ch):
    with Image.open(sprite_path(style, ch)) as img:
        return img.convert("RGBA")


def test_sprites_exist_with_expected_geometry():
    for style in digits.DIGIT_STYLES:
        for ch in digits.GLYPHS:
            img = load(style, ch)
            assert img.height == 480 and img.width == round(digits.ADVANCE[ch] * 480)
            assert {px[:3] for px in _pixels(img) if px[3] > 0} <= {(255, 255, 255)}          # white; tinted at runtime


def test_heavier_styles_cover_more_pixels():
    area = lambda s: sum(a > 0 for a in load(s, "8").getchannel("A").tobytes())
    assert area("thin") < area("regular") < area("bold")


def test_no_opaque_pixel_in_the_outer_frame():
    for style in digits.DIGIT_STYLES:
        for ch in digits.GLYPHS:
            img = load(style, ch)
            w, h = img.size
            a = img.getchannel("A").tobytes()
            frame = [a[y * w + x] for y in range(h) for x in range(w) if x < 2 or y < 2 or x >= w - 2 or y >= h - 2]
            assert not any(frame), (style, ch)


def test_digits_within_a_style_are_pairwise_different():
    for style in digits.DIGIT_STYLES:
        data = {ch: bytes(load(style, ch).getchannel("A").tobytes()) for ch in "0123456789"}
        assert len(set(data.values())) == 10, style


def _blobs(img):
    w, h = img.size
    raw = img.getchannel("A").tobytes()
    a = lambda x, y: raw[y * w + x]
    seen = set()
    blobs = []
    for sy in range(h):
        for sx in range(w):
            if a(sx, sy) > 0 and (sx, sy) not in seen:
                q = deque([(sx, sy)])
                seen.add((sx, sy))
                pts = []
                while q:
                    x, y = q.popleft()
                    pts.append((x, y))
                    for nx, ny in ((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                        if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen and a(nx, ny) > 0:
                            seen.add((nx, ny))
                            q.append((nx, ny))
                blobs.append(pts)
    return blobs


def test_colon_is_two_stacked_dots_symmetric_about_the_center():
    for style in digits.DIGIT_STYLES:
        img = load(style, ":")
        blobs = _blobs(img)
        assert len(blobs) == 2, style
        blobs.sort(key=lambda b: sum(y for _, y in b) / len(b))
        top = sum(y for _, y in blobs[0]) / len(blobs[0])
        bottom = sum(y for _, y in blobs[1]) / len(blobs[1])
        assert top < bottom
        assert abs((top + bottom) / 2 - img.height / 2) <= 4, style
        for b in blobs:
            cx = sum(x for x, _ in b) / len(b)
            assert abs(cx - img.width / 2) <= 3, style


def _tool():
    path = ADDON_ROOT / "tools" / "generate_digits.py"
    spec = importlib.util.spec_from_file_location("generate_digits_tool", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_generate_writes_every_sprite_with_the_right_size(tmp_path):
    _tool().generate(tmp_path)
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.png"))
    expected = sorted("%s/%s.png" % (s, "colon" if c == ":" else c)
                      for s in digits.DIGIT_STYLES for c in digits.GLYPHS)
    assert len(files) == 33 and files == expected
    for style in digits.DIGIT_STYLES:
        for ch in digits.GLYPHS:
            with Image.open(tmp_path / style / ("colon.png" if ch == ":" else ch + ".png")) as img:
                assert img.size == (round(digits.ADVANCE[ch] * 480), 480) and img.mode == "RGBA"


def _bbox_y(img):
    box = img.getchannel("A").getbbox()
    return box[1], box[3]            # top row, one past the last row


def test_digits_share_the_baseline_and_cap_height():
    """Every digit, in every style, sits on the generator's baseline and cap height.

    Round glyphs may overshoot a few px (tolerance 4 px outside Y_TOP / Y_BOTTOM) and hooked
    glyphs (6, 9) may stop a few px short (14 px inside); flat glyphs must match. The 5 is pinned
    against the 4 (a flat-bottomed glyph) so it cannot hang below its neighbours again.
    """
    tool = _tool()
    for style in digits.DIGIT_STYLES:
        for ch in "0123456789":
            top, bottom = _bbox_y(load(style, ch))
            assert tool.Y_TOP - 4 <= top <= tool.Y_TOP + 14, (style, ch, top)
            assert tool.Y_BOTTOM - 14 <= bottom <= tool.Y_BOTTOM + 4, (style, ch, bottom)
        assert abs(_bbox_y(load(style, "5"))[1] - _bbox_y(load(style, "4"))[1]) <= 4, style
