"""Task 20: the image store (`media.Media`) and how the on-device renderer resolves stored media ids."""
from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

import resources.lib.media as media_module
from resources.lib.aod import formats, modes_custom
from resources.lib.aod.modes_custom import RenderContext, make_resolver, plan_controls
from resources.lib.blobstore import BlobError
from resources.lib.media import MAX_IMAGE_BYTES, Media
from tests.helpers import T

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 40
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\0" * 40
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
                                       ("a.gif", b"GIF89a" + b"\0" * 20), ("a.svg", b"<svg/>"), ("a.png", b"RIFF" + b"\0" * 20)])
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
    blob_id = "c" * 32
    assert resolver(blob_id) is None
    (tmp_path / "media").mkdir(exist_ok=True)
    (tmp_path / "media" / (blob_id + ".png")).write_bytes(PNG)
    assert resolver(blob_id) == str(tmp_path / "media" / (blob_id + ".png"))


def test_a_failing_stored_resolver_resolves_to_none(tmp_path):
    def boom(media_id):
        raise OSError("disk gone")

    assert make_resolver(str(tmp_path), stored=boom)("a" * 32) is None
