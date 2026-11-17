"""Task 20: the image store (`media.Media`) and how the on-device renderer resolves stored media ids."""
from __future__ import annotations

import io
import os
import struct
from pathlib import Path

import pytest

import resources.lib.media as media_module
from tests import blobs
from resources.lib.aod import formats, modes_custom
from resources.lib.aod.modes_custom import RenderContext, make_resolver, plan_controls
from resources.lib.blobstore import BlobError
from resources.lib.media import MAX_IMAGE_BYTES, Media
from tests.helpers import T

PNG, JPG, WEBP = blobs.png(), blobs.jpeg(), blobs.webp_vp8()
NOW = T(2026, 11, 16, 6, 30)
CTX = RenderContext(formats.ENGLISH, None, None)


def put(m, name, data):
    return m.save(name, io.BytesIO(data), len(data))


def code_of(fn):
    with pytest.raises(BlobError) as info:
        fn()
    return info.value.code


@pytest.fixture
def media(tmp_path):
    return Media(str(tmp_path))


def test_constants_and_location(tmp_path):
    assert MAX_IMAGE_BYTES == 5 * 1024 * 1024
    m = Media(str(tmp_path))
    blob = put(m, "a.png", PNG)
    assert os.path.isfile(tmp_path / "media" / (blob.id + ".png"))


@pytest.mark.parametrize("name,data,ext", [("a.png", PNG, ".png"), ("a.JPG", JPG, ".jpg"), ("a.jpeg", JPG, ".jpeg"),
                                           ("a.webp", WEBP, ".webp")])
def test_accepts_the_three_formats(media, name, data, ext):
    assert put(media, name, data).ext == ext


@pytest.mark.parametrize("name,data", [("a.jpg", PNG), ("a.png", JPG), ("a.webp", PNG), ("a.png", WEBP),
                                       ("a.gif", b"GIF89a" + b"\0" * 94), ("a.svg", b"<svg/>"), ("a.png", b"RIFF" + b"\0" * 96)])
def test_rejects_wrong_magic_and_other_formats(media, name, data):
    assert code_of(lambda: put(media, name, data)) in ("bad_magic", "bad_extension")
    assert media.list() == []


def test_per_file_cap_is_the_image_cap(media):
    assert code_of(lambda: media.save("a.png", io.BytesIO(PNG), MAX_IMAGE_BYTES + 1)) == "too_large"


@pytest.mark.parametrize("bad", ["../x", "", None, "a" * 65, "a b", "a/b", "..", "x" * 32, 5, "A" * 32, "builtin:black"])
def test_path_for_refuses_unknown_and_unsafe_ids(media, bad):
    put(media, "a.png", PNG)
    assert media.path_for(bad) is None


def test_path_for_returns_the_stored_file_and_none_after_it_vanishes(media):
    blob = put(media, "a.png", PNG)
    path = media.path_for(blob.id)
    assert path is not None and os.path.basename(path) == blob.id + ".png" and Path(path).read_bytes() == PNG
    os.remove(path)
    assert media.path_for(blob.id) is None


def test_path_for_does_not_depend_on_a_cached_index(tmp_path):
    """The renderer runs in another process than the uploader: a miss must not be remembered."""
    reader = Media(str(tmp_path))
    ghost = "a" * 32
    assert reader.path_for(ghost) is None
    blob = put(Media(str(tmp_path)), "a.jpg", JPG)          # "the service" uploads later
    assert reader.path_for(blob.id) == os.path.join(str(tmp_path), "media", blob.id + ".jpg")


def test_path_for_never_follows_a_symlink(media, tmp_path):
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG)
    blob = put(media, "a.png", PNG)
    stored = Path(media.path_for(blob.id))
    stored.unlink()
    stored.symlink_to(outside)
    assert media.path_for(blob.id) is None and media.path(blob.id) is None and media.list() == []
    link_id = "b" * 32
    (tmp_path / "media" / (link_id + ".png")).symlink_to(outside)   # a planted link without an index entry
    assert media.path_for(link_id) is None


def test_module_does_not_touch_kodi():
    assert "xbmc" not in Path(media_module.__file__).read_text(encoding="utf-8")


# --- the renderer's resolver ---------------------------------------------------------------------------------

def image_layer(src, lid="i"):
    return {"id": lid, "type": "image", "x": 0, "y": 0, "w": 100, "h": 100, "opacity": 1.0, "src": src, "fit": "fit"}


def test_a_custom_layer_with_an_uploaded_id_renders_an_image_with_the_stored_path(media, tmp_path):
    blob = put(media, "pic.png", PNG)
    resolver = make_resolver(str(tmp_path / "addon"), stored=media.path_for)
    (spec,) = plan_controls([image_layer(blob.id)], resolver, NOW, CTX)
    assert spec.kind == "image" and spec.texture == os.path.join(str(tmp_path), "media", blob.id + ".png")


@pytest.mark.parametrize("src", ["f" * 32, "../../etc/passwd", "..%2f..%2fx", "a/../b", "/etc/passwd", "x" * 65,
                                 "builtin:../x"])
def test_unknown_and_traversal_ids_are_dropped(media, tmp_path, src):
    put(media, "pic.png", PNG)
    resolver = make_resolver(str(tmp_path / "addon"), check_exists=True, stored=media.path_for)
    assert plan_controls([image_layer(src)], resolver, NOW, CTX) == []


def test_builtin_ids_still_resolve_and_a_stored_lookup_is_not_asked_for_them(tmp_path):
    asked = []
    resolver = make_resolver(str(tmp_path), stored=lambda i: asked.append(i))
    assert resolver("builtin:black") == modes_custom.resolve_builtin(str(tmp_path), "builtin:black")
    assert asked == []


def test_without_a_stored_resolver_non_builtin_ids_still_resolve_to_none(tmp_path):
    assert make_resolver(str(tmp_path))("a" * 32) is None


def test_a_stored_miss_is_not_remembered(media, tmp_path):
    resolver = make_resolver(str(tmp_path), check_exists=True, stored=media.path_for)
    ghost = "c" * 32
    assert resolver(ghost) is None
    blob = put(Media(str(tmp_path)), "late.png", PNG)               # the service uploads while the window is open
    assert resolver(blob.id) == str(tmp_path / "media" / (blob.id + ".png"))


def test_a_failing_stored_resolver_resolves_to_none(tmp_path):
    def boom(media_id):
        raise OSError("disk gone")

    assert make_resolver(str(tmp_path), stored=boom)("a" * 32) is None


# --- header validation ------------------------------------------------------------------------------------------

def codes(media, name, data):
    return code_of(lambda: put(media, name, data))


@pytest.mark.parametrize("name,data", [
    ("a.png", blobs.png(1, 1)), ("a.png", blobs.png(4096, 4096)), ("a.png", blobs.png(4096, 1)),
    ("a.jpg", blobs.jpeg(4096, 4096)), ("a.jpg", blobs.jpeg(1, 1, ncomp=1)),
    ("a.webp", blobs.webp_vp8(4096, 4096)), ("a.webp", blobs.webp_vp8l(4096, 4096)), ("a.webp", blobs.webp_vp8x(4096, 4096)),
    ("a.webp", blobs.webp_vp8l(1, 1)), ("a.webp", blobs.webp_vp8x(1, 1)),
])
def test_valid_headers_up_to_4096_square_are_accepted(media, name, data):
    assert put(media, name, data).size == len(data)


@pytest.mark.parametrize("name,data", [
    ("a.png", blobs.png(20000, 20000)), ("a.png", blobs.png(4097, 10)), ("a.png", blobs.png(10, 4097)),
    ("a.png", blobs.png(5000, 5000)), ("a.png", blobs.png(0, 10)), ("a.png", blobs.png(10, 0)),
    ("a.png", blobs.png(2 ** 31, 2 ** 31)),
    ("a.jpg", blobs.jpeg(4097, 10)), ("a.jpg", blobs.jpeg(65535, 65535)), ("a.jpg", blobs.jpeg(0, 5)),
    ("a.webp", blobs.webp_vp8(4097, 10)), ("a.webp", blobs.webp_vp8(16383, 16383)), ("a.webp", blobs.webp_vp8(0, 5)),
    ("a.webp", blobs.webp_vp8l(5000, 5000)), ("a.webp", blobs.webp_vp8l(16384, 16384)),
    ("a.webp", blobs.webp_vp8x(5000, 5000)), ("a.webp", blobs.webp_vp8x(2 ** 24, 2 ** 24)),
])
def test_oversized_or_empty_dimensions_are_too_many_pixels(media, name, data):
    assert codes(media, name, data) == "too_many_pixels"
    assert media.list() == [] and os.listdir(media._dir) in ([], ["index.json"])


def test_jpeg_with_the_frame_header_after_app_segments(media):
    filler = b"\xff\xe1" + struct.pack(">H", 2 + 300) + b"x" * 300 + b"\xff\xfe" + struct.pack(">H", 2 + 5) + b"hello"
    assert put(media, "a.jpg", blobs.jpeg(320, 200, before=filler, size=700)).size == 700
    assert codes(media, "a.jpg", blobs.jpeg(5000, 200, before=filler, size=700)) == "too_many_pixels"


def test_progressive_and_baseline_extended_frames_are_read(media):
    for marker in (b"\xc1", b"\xc2"):
        data = blobs.jpeg(10, 10).replace(b"\xff\xc0", b"\xff" + marker)
        assert put(media, "a.jpg", data)


def test_jpeg_without_a_frame_header_in_64k_is_rejected(media):
    big = b"\xff\xd8" + (b"\xff\xe1" + struct.pack(">H", 0xFFFF) + b"x" * 0xFFFD) * 2 + blobs.jpeg(10, 10)[2:]
    assert codes(media, "a.jpg", big) == "bad_image"
    scan_first = b"\xff\xd8\xff\xda\x00\x08" + b"\0" * 100
    assert codes(media, "a.jpg", scan_first) == "bad_image"
    assert codes(media, "a.jpg", b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 1) + b"\0" * 100) == "bad_image"   # length < 2
    cut = b"\xff\xd8\xff\xfe" + struct.pack(">H", 52) + b"x" * 50 + b"\xff\xc0\x00\x11\x08\x00\x0a\x00"
    assert len(cut) == 64 and codes(media, "a.jpg", cut) == "bad_image"       # the frame header is cut off by the file end
    unsupported = blobs.jpeg(10, 10).replace(b"\xff\xc0", b"\xff\xc3")
    assert codes(media, "a.jpg", unsupported) == "bad_image"
    inconsistent = bytearray(blobs.jpeg(10, 10))
    inconsistent[inconsistent.index(b"\xff\xc0") + 9] = 7           # component count disagrees with the length
    assert codes(media, "a.jpg", bytes(inconsistent)) == "bad_image"


def test_malformed_png_and_webp_headers_are_bad_image(media):
    good_png = blobs.png()
    for broken in (good_png[:4] + b"\0" * 96,                                  # the old 4-byte magic alone
                   good_png[:8] + b"\0\0\0\x0c" + good_png[12:],                 # IHDR length 12
                   good_png[:12] + b"IDAT" + good_png[16:],                      # IHDR not first
                   good_png[:5] + b"X" + good_png[6:]):
        assert codes(media, "a.png", broken) in ("bad_image", "bad_magic"), broken[:20]
    assert codes(media, "a.png", good_png[:4] + b"\0" * 96) == "bad_image"
    webp = blobs.webp_vp8()
    assert codes(media, "a.webp", webp[:12] + b"JUNK" + webp[16:]) == "bad_image"
    assert codes(media, "a.webp", webp[:23] + b"\0\0\0" + webp[26:]) == "bad_image"      # VP8 start code
    assert codes(media, "a.webp", blobs.webp_vp8l()[:20] + b"\x00" + blobs.webp_vp8l()[21:]) == "bad_image"


@pytest.mark.parametrize("name,data", [("a.png", PNG[:63]), ("a.jpg", JPG[:63]), ("a.webp", WEBP[:63]), ("a.png", PNG[:4]),
                                       ("a.jpg", JPG[:3])])
def test_files_under_64_bytes_are_too_small(media, name, data):
    assert codes(media, name, data) == "too_small"


def test_truncated_headers_longer_than_the_minimum_are_rejected(media):
    assert codes(media, "a.png", PNG[:20] + b"\0" * 44) == "too_many_pixels"   # zeros where the size should be
    assert codes(media, "a.jpg", JPG[:12].ljust(64, b"\xff")) == "bad_image"


def test_extension_and_content_mismatch_is_bad_magic(media):
    for name, data in (("a.png", blobs.jpeg()), ("a.jpg", blobs.webp_vp8()), ("a.webp", blobs.png()), ("a.jpeg", blobs.png())):
        assert codes(media, name, data) == "bad_magic"


# --- orphans, the index and the device accessor ----------------------------------------------------------------

def test_path_for_requires_the_id_to_be_in_the_index(tmp_path):
    media = Media(str(tmp_path))
    blob = put(media, "a.png", PNG)
    orphan = "d" * 32
    (tmp_path / "media" / (orphan + ".png")).write_bytes(PNG)           # a file that no index entry lists
    fresh = Media(str(tmp_path))
    assert fresh.path_for(orphan) is None
    assert fresh.path_for(blob.id) is not None
    assert os.path.exists(tmp_path / "media" / (orphan + ".png"))      # reading never deletes anything


def test_the_first_index_load_removes_part_files_and_orphans_and_logs_once(tmp_path, monkeypatch):
    first = Media(str(tmp_path))
    kept = put(first, "keep.png", PNG)
    directory = tmp_path / "media"
    (directory / "tmpabc.part").write_bytes(b"half")
    (directory / ("e" * 32 + ".png")).write_bytes(PNG)                 # crash between rename and index write
    (directory / ("f" * 32 + ".webp")).write_bytes(WEBP)
    (directory / "notes.txt").write_text("not a blob type")
    messages = []
    monkeypatch.setattr("resources.lib.blobstore.log.info", lambda fmt, *a: messages.append(fmt % a))
    second = Media(str(tmp_path))
    assert [b.id for b in second.list()] == [kept.id]
    assert sorted(os.listdir(directory)) == sorted([kept.id + ".png", "index.json", "notes.txt"])
    assert len(messages) == 1 and "3" in messages[0]
    second.list()
    assert len(messages) == 1                                         # only the first load sweeps


def test_a_damaged_index_never_costs_the_user_their_files(tmp_path):
    first = Media(str(tmp_path))
    blob = put(first, "keep.png", PNG)
    (tmp_path / "media" / "index.json").write_text("{ not json")
    (tmp_path / "media" / "x.part").write_bytes(b"1")
    Media(str(tmp_path)).list()
    assert os.path.exists(tmp_path / "media" / (blob.id + ".png"))      # kept: the index could not be read
    assert not os.path.exists(tmp_path / "media" / "x.part")            # a temp file is always stale


def test_a_fresh_store_without_an_index_sweeps_its_orphans(tmp_path):
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / ("a" * 32 + ".png")).write_bytes(PNG)
    assert Media(str(tmp_path)).list() == []
    assert os.listdir(tmp_path / "media") == []


def test_a_media_upload_cut_off_by_disconnect_leaves_nothing(tmp_path):
    media = Media(str(tmp_path))
    data = blobs.png(10, 10, size=5000)

    class Cut(io.BytesIO):
        def read(self, n=-1):
            if self.tell() >= 2000:
                raise ConnectionResetError("peer went away")
            return super().read(min(n, 1000) if n > 0 else n)

    assert code_of(lambda: media.save("a.png", Cut(data), len(data))) == "incomplete"
    assert [e for e in os.listdir(tmp_path / "media") if e != "index.json"] == []
    assert media.list() == []
