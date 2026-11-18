"""The generated analog faces: five transparent 1080x1080 layers per face."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

Image = pytest.importorskip("PIL.Image")

from resources.lib.aod.modes_analog import FACES, face_texture_paths

ADDON_ROOT = Path(__file__).resolve().parents[1]
LAYERS = ("dial", "hour", "minute", "second", "cap")
SIZE = 1080
CENTRE = SIZE // 2


def path(face, layer):
    return Path(face_texture_paths(str(ADDON_ROOT), face)[layer])


def load(face, layer):
    with Image.open(path(face, layer)) as img:
        return img.convert("RGBA")


def alpha_rows(img):
    """Row index -> list of columns with alpha > 0."""
    a = img.getchannel("A")
    w, h = a.size
    raw = a.tobytes()
    return {y: [x for x in range(w) if raw[y * w + x] > 0] for y in range(h)}


def bbox(img):
    return img.getchannel("A").point(lambda v: 255 if v > 0 else 0).getbbox()


def top_row(img):
    return bbox(img)[1]


def last_row(img):
    return bbox(img)[3] - 1


def parametrize_layers():
    return pytest.mark.parametrize("face,layer", [(f, l) for f in FACES for l in LAYERS])


@parametrize_layers()
def test_every_layer_is_rgba_1080_square(face, layer):
    p = path(face, layer)
    assert p.is_file()
    with Image.open(p) as img:
        assert img.mode == "RGBA" and img.size == (SIZE, SIZE)


@parametrize_layers()
def test_layers_are_white_where_opaque_with_an_empty_frame(face, layer):
    img = load(face, layer)
    raw = img.tobytes()
    assert {tuple(raw[i:i + 3]) for i in range(0, len(raw), 4) if raw[i + 3] > 0} == {(255, 255, 255)}
    x0, y0, x1, y1 = bbox(img)
    assert x0 >= 2 and y0 >= 2 and x1 <= SIZE - 2 and y1 <= SIZE - 2


@pytest.mark.parametrize("face", FACES)
@pytest.mark.parametrize("hand", ("hour", "minute", "second"))
def test_hands_point_up_from_the_centre(face, hand):
    img = load(face, hand)
    top = top_row(img)
    cols = alpha_rows(img)[top]
    assert abs((min(cols) + max(cols)) / 2 + 0.5 - CENTRE) <= 4
    assert last_row(img) >= CENTRE


@pytest.mark.parametrize("face", FACES)
def test_hand_lengths_are_ordered(face):
    length = {h: CENTRE - top_row(load(face, h)) for h in ("hour", "minute", "second")}
    assert 0 < length["hour"] < length["minute"] <= length["second"]


@pytest.mark.parametrize("face", FACES)
def test_second_hand_has_a_tail(face):
    assert last_row(load(face, "second")) >= CENTRE + 40
    assert last_row(load(face, "minute")) < CENTRE + 40


@pytest.mark.parametrize("face", FACES)
def test_cap_is_a_centred_disc(face):
    img = load(face, "cap")
    x0, y0, x1, y1 = bbox(img)
    assert abs((x0 + x1) / 2 - CENTRE) <= 2 and abs((y0 + y1) / 2 - CENTRE) <= 2
    assert abs((x1 - x0) - (y1 - y0)) <= 2
    assert x1 - x0 >= 20
    a = img.getchannel("A")
    assert a.getpixel((CENTRE, CENTRE)) == 255
    assert a.getpixel((x0, y0)) == 0                       # corners of the bounding box are empty


def test_faces_differ():
    dials = {face: load(face, "dial").tobytes() for face in FACES}
    assert len(set(dials.values())) == 3


def test_classic_has_more_marks_than_minimal_and_bold_has_the_heaviest_bars():
    area = lambda face: sum(1 for v in load(face, "dial").getchannel("A").tobytes() if v > 0)
    assert area("minimal") < area("classic")
    assert area("bold") > area("minimal")


def test_classic_dial_has_numerals_inside_the_ring():
    img = load("classic", "dial")
    bar_free = img.crop((CENTRE - 100, 150, CENTRE + 100, 300))      # where the 12 sits
    assert bbox(bar_free) is not None


def test_minimal_dial_has_only_four_marks():
    img = load("minimal", "dial")
    inner = img.crop((150, 150, SIZE - 150, SIZE - 150))
    assert bbox(inner) is None                                         # nothing in the middle of the dial
    diagonal = img.crop((CENTRE + 250, CENTRE - 400, CENTRE + 500, CENTRE - 250))
    assert bbox(diagonal) is None


def _tool():
    spec = importlib.util.spec_from_file_location("generate_faces_tool", ADDON_ROOT / "tools" / "generate_faces.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_generate_writes_fifteen_files_of_the_right_size(tmp_path):
    _tool().generate(tmp_path)
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.png"))
    assert files == sorted("%s/%s.png" % (f, l) for f in FACES for l in LAYERS)
    for f in tmp_path.rglob("*.png"):
        with Image.open(f) as img:
            assert img.size == (SIZE, SIZE)


def test_generated_files_match_the_committed_ones(tmp_path):
    _tool().generate(tmp_path)
    for face in FACES:
        for layer in LAYERS:
            with Image.open(tmp_path / face / (layer + ".png")) as generated:
                assert generated.convert("RGBA").tobytes() == load(face, layer).tobytes()
