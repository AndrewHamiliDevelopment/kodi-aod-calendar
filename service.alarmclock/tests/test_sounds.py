from __future__ import annotations

import io
import os

import pytest

from resources.lib.blobstore import BlobError
from resources.lib.sounds import MAX_SOUND_BYTES, MAX_TOTAL_SOUND_BYTES, Sounds

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 40
MP3_ID3 = b"ID3\x04\x00" + b"\0" * 40
MP3_SYNC = b"\xff\xfb\x90\x00" + b"\0" * 40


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
