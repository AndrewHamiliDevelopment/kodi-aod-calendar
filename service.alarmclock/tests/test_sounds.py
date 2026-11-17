from __future__ import annotations

import io
import os

import pytest

from tests import blobs
from resources.lib.blobstore import BlobError
from resources.lib.sounds import MAX_SOUND_BYTES, MAX_TOTAL_SOUND_BYTES, Sounds

WAV, MP3_ID3, MP3_SYNC = blobs.wav(), blobs.mp3_id3(), blobs.mp3_sync()


class ExplodingStream:
    def __init__(self):
        self.read_called = False

    def read(self, n=-1):
        self.read_called = True
        raise AssertionError("stream must not be read")


def code_of(fn):
    with pytest.raises(BlobError) as info:
        fn()
    return info.value.code


@pytest.fixture
def bundled(tmp_path):
    p = tmp_path / "bundled" / "default_alarm.wav"
    p.parent.mkdir()
    p.write_bytes(WAV)
    return str(p)


@pytest.fixture
def data_dir(tmp_path):
    return str(tmp_path / "data")


@pytest.fixture
def sounds(data_dir, bundled):
    return Sounds(data_dir, bundled)


def put(sounds, name="a.wav", data=WAV):
    return sounds.save(name, io.BytesIO(data), len(data))


def test_constants():
    assert MAX_SOUND_BYTES == 20 * 1024 * 1024
    assert MAX_TOTAL_SOUND_BYTES == 100 * 1024 * 1024


def test_sounds_list_has_default_first(sounds, bundled):
    snd = put(sounds, "mine.wav")
    entries = sounds.list()
    assert entries[0] == {"id": "default", "name": "Default alarm", "builtin": True,
                          "size": len(WAV), "ext": ".wav"}
    assert entries[1] == {"id": snd["id"], "name": "mine.wav", "builtin": False,
                          "size": len(WAV), "ext": ".wav"}
    assert len(entries) == 2


def test_default_size_zero_when_bundled_file_missing(data_dir, tmp_path):
    s = Sounds(data_dir, str(tmp_path / "nope.wav"))
    assert s.list() == [{"id": "default", "name": "Default alarm", "builtin": True, "size": 0, "ext": ".wav"}]


def test_save_returns_entry_dict_for_each_format(sounds):
    for name, data, ext in [("a.WAV", WAV, ".wav"), ("b.mp3", MP3_ID3, ".mp3"), ("c.mp3", MP3_SYNC, ".mp3")]:
        e = put(sounds, name, data)
        assert set(e) == {"id", "name", "builtin", "size", "ext"}
        assert e["builtin"] is False and e["ext"] == ext and e["size"] == len(data) and e["name"] == name


def test_save_validation_errors_propagate(sounds):
    assert code_of(lambda: put(sounds, "a.exe")) == "bad_extension"
    assert code_of(lambda: put(sounds, "a.wav", MP3_ID3)) == "bad_magic"
    assert code_of(lambda: put(sounds, "a.mp3", WAV)) == "bad_magic"
    assert code_of(lambda: sounds.save("a.wav", io.BytesIO(WAV[:20]), len(WAV))) == "incomplete"
    stream = ExplodingStream()
    assert code_of(lambda: sounds.save("a.wav", stream, MAX_SOUND_BYTES + 1)) == "too_large"
    assert not stream.read_called
    assert len(sounds.list()) == 1  # only the default


def test_total_quota_is_enforced(data_dir, bundled, monkeypatch):
    monkeypatch.setattr("resources.lib.sounds.MAX_TOTAL_SOUND_BYTES", len(WAV))
    s = Sounds(data_dir, bundled)
    put(s, "a.wav")
    assert code_of(lambda: put(s, "b.wav")) == "quota"


def test_real_file_lands_under_data_dir_sounds(sounds, data_dir):
    snd = put(sounds)
    folder = os.path.join(data_dir, "sounds")
    assert os.path.isdir(folder)
    assert os.path.dirname(sounds.file_path(snd["id"])) == folder
    assert snd["id"] + ".wav" in os.listdir(folder)
    assert "index.json" in os.listdir(folder)


def test_rename(sounds):
    snd = put(sounds)
    r = sounds.rename(snd["id"], "Birdsong")
    assert r == {"id": snd["id"], "name": "Birdsong", "builtin": False, "size": len(WAV), "ext": ".wav"}
    assert [e["name"] for e in sounds.list()] == ["Default alarm", "Birdsong"]


def test_rename_errors(sounds):
    snd = put(sounds)
    assert code_of(lambda: sounds.rename("default", "x")) == "builtin"
    assert code_of(lambda: sounds.rename("a" * 32, "x")) == "not_found"
    assert code_of(lambda: sounds.rename(snd["id"], "  ")) == "bad_name"


def test_cannot_delete_default(sounds):
    assert code_of(lambda: sounds.delete("default")) == "builtin"
    assert sounds.list()[0]["id"] == "default"


def test_delete_custom_and_unknown(sounds):
    snd = put(sounds)
    path = sounds.file_path(snd["id"])
    assert sounds.delete(snd["id"]) is None
    assert not os.path.exists(path)
    assert [e["id"] for e in sounds.list()] == ["default"]
    assert sounds.delete(snd["id"]) is None  # already gone: no-op
    assert sounds.delete("nonsense") is None
    assert sounds.delete("../../x") is None


def test_file_path(sounds, bundled):
    snd = put(sounds)
    assert sounds.file_path("default") == bundled
    assert sounds.file_path(snd["id"]).endswith(snd["id"] + ".wav")
    assert sounds.file_path("a" * 32) is None
    assert sounds.file_path("../x") is None
    assert sounds.file_path(None) is None


def test_resolve_falls_back_to_default_after_delete(sounds, bundled):
    snd = put(sounds)
    assert sounds.resolve({"type": "custom", "id": snd["id"]}) == sounds.file_path(snd["id"])
    sounds.delete(snd["id"])
    assert sounds.resolve({"type": "custom", "id": snd["id"]}) == bundled
    assert sounds.resolve({"type": "default"}) == bundled


def test_resolve_custom_when_file_vanished_from_disk(sounds, bundled):
    snd = put(sounds)
    os.remove(sounds.file_path(snd["id"]))
    assert sounds.resolve({"type": "custom", "id": snd["id"]}) == bundled


@pytest.mark.parametrize("bad", [
    None, "default", 5, [], {}, {"type": "custom"}, {"type": "custom", "id": None},
    {"type": "custom", "id": 7}, {"type": "custom", "id": "../../etc/passwd"}, {"type": "weird"},
    {"type": "default", "id": "x"},
])
def test_resolve_malformed_input_gives_default(sounds, bundled, bad):
    assert sounds.resolve(bad) == bundled


# --- header validation -------------------------------------------------------------------------------------

def codes(sounds, name, data):
    return code_of(lambda: put(sounds, name, data))


@pytest.mark.parametrize("data", [blobs.wav(), blobs.wav(tag=1, channels=8, rate=192000, bits=32),
                                  blobs.wav(tag=1, channels=2, rate=44100, bits=8), blobs.wav(tag=1, bits=24),
                                  blobs.wav(tag=0x55, bits=0), blobs.wav(tag=2, bits=4),                 # compressed tags
                                  blobs.wav(tag=3, bits=32),
                                  blobs.wav(before=b"LIST" + (4).to_bytes(4, "little") + b"abcd")])        # fmt after a chunk
def test_valid_wav_headers_are_accepted(sounds, data):
    assert put(sounds, "a.wav", data)["size"] == len(data)


@pytest.mark.parametrize("data", [blobs.wav(channels=0), blobs.wav(channels=9), blobs.wav(rate=0), blobs.wav(rate=192001),
                                  blobs.wav(tag=1, bits=12), blobs.wav(tag=1, bits=0)])
def test_implausible_wav_formats_are_bad_audio(sounds, data):
    assert codes(sounds, "a.wav", data) == "bad_audio"


def test_wav_without_a_usable_fmt_chunk_is_bad_audio(sounds):
    good = blobs.wav()
    assert codes(sounds, "a.wav", good[:12] + b"data" + good[16:]) == "bad_audio"               # no fmt chunk
    short = good[:16] + (15).to_bytes(4, "little") + good[20:]                                     # fmt shorter than 16
    assert codes(sounds, "a.wav", short) == "bad_audio"
    far = good[:12] + b"LIST" + (1000).to_bytes(4, "little") + good[20:]                           # fmt beyond the head
    assert codes(sounds, "a.wav", far) == "bad_audio"
    assert codes(sounds, "a.wav", b"RIFF\x24\x00\x00\x00WAVE" + b"\xff" * 92) == "bad_audio"


def test_the_old_magic_only_files_are_refused(sounds):
    assert codes(sounds, "a.wav", b"RIFF\x24\x00\x00\x00WAVEfmt ") == "too_small"
    assert codes(sounds, "a.wav", b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 80) == "bad_audio"      # fmt size 0
    assert codes(sounds, "a.mp3", b"ID3") == "too_small"
    assert codes(sounds, "a.mp3", b"\xff\xfb\x90\x00") == "too_small"
    assert codes(sounds, "a.mp3", b"\xff\xfb") == "too_small"


@pytest.mark.parametrize("head", [b"\xff\xfb\x90\x00", b"\xff\xfa\x90\x00", b"\xff\xf3\x90\x00", b"\xff\xe3\x10\x00",
                                  b"\xff\xfb\xe0\x00", b"\xff\xf5\x90\x00"])
def test_valid_mp3_frame_headers(sounds, head):
    assert put(sounds, "a.mp3", blobs.pad(head))["size"] == 100


@pytest.mark.parametrize("head", [b"\xff\xeb\x90\x00",       # version 01 (reserved)
                                  b"\xff\xf9\x90\x00",       # layer 00 (reserved)
                                  b"\xff\xfb\xf0\x00",       # bitrate index 15
                                  b"\xff\xfb\x9c\x00",       # sample-rate index 3
                                  b"\xff\xe0\x00\x00"])      # nothing set
def test_invalid_mp3_frame_headers_are_bad_audio(sounds, head):
    assert codes(sounds, "a.mp3", blobs.pad(head)) == "bad_audio"


def test_mp3_with_an_id3_header_and_the_two_forms(sounds):
    assert put(sounds, "a.mp3", blobs.mp3_id3())["size"] == 100
    assert put(sounds, "b.mp3", blobs.mp3_sync())["size"] == 100


def test_the_bundled_default_sound_passes_its_own_validator():
    from pathlib import Path
    from resources.lib.sounds import validate_wav
    import resources.lib.sounds as sounds_module
    path = Path(sounds_module.__file__).resolve().parents[2] / "resources" / "sounds" / "default_alarm.wav"
    validate_wav(path.read_bytes()[:64])


def test_sound_validation_leaves_nothing_behind(sounds, data_dir):
    codes(sounds, "a.wav", blobs.wav(channels=0))
    codes(sounds, "a.mp3", b"ID3")
    assert [e for e in os.listdir(os.path.join(data_dir, "sounds")) if e != "index.json"] == []


# --- WAV files from real editors: other chunks come before `fmt ` -------------------------------------------------

def chunk(chunk_id, payload):
    return chunk_id + len(payload).to_bytes(4, "little") + payload + (b"\0" if len(payload) & 1 else b"")


def wav_with(before, size=100):
    """A valid WAV whose `fmt ` chunk follows the given chunks."""
    base = blobs.wav(size=44)
    body = base[8:12] + before + base[12:]                         # "WAVE" + before + fmt + data header
    return blobs.pad(b"RIFF" + len(body).to_bytes(4, "little") + body, size)


@pytest.mark.parametrize("before", [chunk(b"JUNK", b"\0" * 28), chunk(b"bext", b"b" * 700),
                                    chunk(b"LIST", b"INFOISFT" + (5).to_bytes(4, "little") + b"Lavf\0"),
                                    chunk(b"JUNK", b"j" * 60000), chunk(b"JUNK", b"x" * 10) + chunk(b"bext", b"y" * 602)])
def test_real_world_wav_with_chunks_before_fmt_is_accepted(sounds, before):
    data = wav_with(before)
    assert put(sounds, "a.wav", data)["size"] == len(data)


def test_fmt_beyond_64k_or_data_before_fmt_is_bad_audio(sounds):
    assert codes(sounds, "a.wav", wav_with(chunk(b"JUNK", b"j" * 70000))) == "bad_audio"
    assert codes(sounds, "a.wav", wav_with(chunk(b"data", b"d" * 20))) == "bad_audio"
    assert codes(sounds, "a.wav", wav_with(b"JUNK" + (0xFFFFFFF0).to_bytes(4, "little"))) == "bad_audio"
    no_fmt = b"RIFF" + (24004).to_bytes(4, "little") + b"WAVE" + b"JUNK\0\0\0\0" * 3000
    assert codes(sounds, "a.wav", no_fmt) == "bad_audio"                                              # a long walk, no fmt
    assert codes(sounds, "a.wav", blobs.wav(channels=0)) == "bad_audio"                               # limits unchanged
