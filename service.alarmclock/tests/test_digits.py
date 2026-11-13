from __future__ import annotations

import pytest

from resources.lib.aod import digits


def test_digit_row_geometry():
    row = digits.plan_digit_row("06:30", 200, "regular")
    assert [g.char for g in row] == list("06:30") and all(g.h == 200 for g in row) and row[0].x == 0
    assert row[1].x == row[0].x + row[0].w and digits.row_width("06:30", 200) == row[-1].x + row[-1].w


def test_digit_row_alignment_in_box():
    w = digits.row_width("06:30", 200)
    assert digits.plan_digit_row("06:30", 200, "thin", "center", 1000)[0].x == (1000 - w) // 2
    assert digits.plan_digit_row("06:30", 200, "thin", "right", 1000)[0].x == 1000 - w


def test_digit_row_scales_with_height():
    assert abs(digits.row_width("08:15", 400) - 2 * digits.row_width("08:15", 200)) <= 5


def test_glyph_textures():
    assert digits.glyph_texture("0", "thin") == "builtin:digits/thin/0"
    assert digits.glyph_texture(":", "bold") == "builtin:digits/bold/colon"
    assert digits.glyph_name(":") == "colon" and digits.glyph_name("7") == "7"


def test_glyph_texture_rejects_space_unknown_char_and_style():
    for ch in (" ", "x", ""):
        with pytest.raises(ValueError):
            digits.glyph_texture(ch, "thin")
    with pytest.raises(ValueError):
        digits.glyph_texture("1", "neon")


def test_fit_height_never_overflows():
    h = digits.fit_height("88:88:88", 1728)
    assert digits.row_width("88:88:88", h) <= 1728 and digits.row_width("88:88:88", h + 1) > 1728
    assert digits.fit_height("88:88", 10_000) >= 480


def test_fit_height_is_one_when_nothing_fits():
    assert digits.fit_height("88:88", 0) == 1
    assert digits.fit_height("88:88", 1) == 1


def test_unknown_char_or_style_raises():
    with pytest.raises(ValueError):
        digits.plan_digit_row("6x30", 200, "regular")
    with pytest.raises(ValueError):
        digits.plan_digit_row("06:30", 200, "neon")


def test_row_width_unknown_char_raises():
    with pytest.raises(ValueError):
        digits.row_width("6x", 100)


def test_spaces_advance_but_yield_no_glyph():
    row = digits.plan_digit_row("1 2", 100, "bold")
    assert [g.char for g in row] == ["1", "2"]
    assert row[1].x == round(0.60 * 100) + round(0.28 * 100)
    assert digits.row_width("1 2", 100) == 60 + 28 + 60
    assert digits.row_width("", 100) == 0 and digits.plan_digit_row("", 100, "bold") == []


def test_glyph_fields():
    g = digits.plan_digit_row("7", 150, "thin")[0]
    assert (g.char, g.x, g.y, g.w, g.h, g.texture) == ("7", 0, 0, 90, 150, "builtin:digits/thin/7")


def test_overflowing_row_is_clamped_to_zero_for_center_and_right():
    assert digits.row_width("88:88", 200) > 100
    for align in ("center", "right"):
        assert digits.plan_digit_row("88:88", 200, "thin", align, 100)[0].x == 0


def test_alignment_adds_offset_to_every_glyph():
    left = digits.plan_digit_row("06:30", 200, "thin")
    right = digits.plan_digit_row("06:30", 200, "thin", "right", 1000)
    off = right[0].x
    assert [g.x for g in right] == [g.x + off for g in left]


def test_alignment_needs_a_box_and_a_known_name():
    for align in ("center", "right"):
        with pytest.raises(ValueError):
            digits.plan_digit_row("06:30", 200, "thin", align)
    with pytest.raises(ValueError):
        digits.plan_digit_row("06:30", 200, "thin", "middle", 1000)
    assert digits.plan_digit_row("06:30", 200, "thin", "left", 1000)[0].x == 0
