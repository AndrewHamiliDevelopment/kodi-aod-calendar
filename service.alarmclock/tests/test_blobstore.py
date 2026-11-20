from __future__ import annotations

import io
import json
import os
import threading

import pytest

from resources.lib.blobstore import Blob, BlobError, BlobStore

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 40
MP3_ID3 = b"ID3\x04\x00" + b"\0" * 40
MP3_SYNC = b"\xff\xfb\x90\x00" + b"\0" * 40


def wav_check(b: bytes) -> bool:
    return len(b) >= 12 and b[0:4] == b"RIFF" and b[8:12] == b"WAVE"


def mp3_check(b: bytes) -> bool:
    return b[:3] == b"ID3" or (len(b) >= 2 and b[0] == 0xFF and b[1] & 0xE0 == 0xE0)


KINDS = {".wav": wav_check, ".mp3": mp3_check}


class ExplodingStream:
    def __init__(self):
        self.read_called = False

    def read(self, n=-1):
        self.read_called = True
        raise AssertionError("stream must not be read")


class DroppingStream(io.BytesIO):
    """Raises ConnectionResetError once `limit` bytes have been handed out."""

    def __init__(self, data, limit):
        super().__init__(data)
        self.limit = limit
        self.handed = 0

    def read(self, n=-1):
        if self.handed >= self.limit:
            raise ConnectionResetError("peer went away")
        if n is None or n < 0 or self.handed + n > self.limit:
            n = self.limit - self.handed
        chunk = super().read(n)
        self.handed += len(chunk)
        return chunk


class CountingStream(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.total = 0

    def read(self, n=-1):
        chunk = super().read(n)
        self.total += len(chunk)
        return chunk


def code_of(fn):
    with pytest.raises(BlobError) as info:
        fn()
    return info.value.code


@pytest.fixture
def d(tmp_path):
    return str(tmp_path / "blobs")


@pytest.fixture
def s(d):
    return BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=5000)


def save(store, name, data=WAV):
    return store.save(name, io.BytesIO(data), len(data))


def listing(d):
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def test_blob_error_is_value_error_with_code():
    e = BlobError("quota", "full")
    assert isinstance(e, ValueError) and e.code == "quota" and str(e) == "full"


def test_accepts_valid_wav_and_both_mp3_forms(s):
    b1 = save(s, "a.wav")
    b2 = save(s, "b.mp3", MP3_ID3)
    b3 = save(s, "c.mp3", MP3_SYNC)
    assert isinstance(b1, Blob)
    assert (b1.display_name, b1.ext, b1.size) == ("a.wav", ".wav", len(WAV))
    assert (b2.display_name, b2.ext, b2.size) == ("b.mp3", ".mp3", len(MP3_ID3))
    assert (b3.display_name, b3.ext, b3.size) == ("c.mp3", ".mp3", len(MP3_SYNC))
    assert len({b1.id, b2.id, b3.id}) == 3


def test_upper_case_extension_accepted_and_stored_lower_case(s):
    b = save(s, "LOUD.WAV")
    assert b.ext == ".wav" and b.display_name == "LOUD.WAV"
    assert s.path(b.id).endswith(b.id + ".wav")


@pytest.mark.parametrize("name", ["a.exe", "noext", "a.wav.exe", ".hidden", "a.", "a.wav.", "wav", "dir.wav/noext"])
def test_rejects_bad_extension(s, name):
    assert code_of(lambda: save(s, name)) == "bad_extension"


def test_extension_is_taken_from_the_sanitized_name(s):
    b = save(s, "song.wav \t")
    assert (b.display_name, b.ext) == ("song.wav", ".wav")
    assert save(s, "song.mp3\x00", MP3_ID3).ext == ".mp3"


def test_rejects_spoofed_magic(s):
    assert code_of(lambda: save(s, "a.wav", MP3_ID3)) == "bad_magic"
    assert code_of(lambda: save(s, "a.mp3", WAV)) == "bad_magic"
    assert code_of(lambda: save(s, "a.wav", b"\x01\x02\x03" * 20)) == "bad_magic"


def test_magic_failure_does_not_consume_the_rest(s):
    stream = CountingStream(b"junk" * 200)
    assert code_of(lambda: s.save("a.wav", stream, 800)) == "bad_magic"
    assert stream.total == 16


def test_short_declared_length_checks_magic_over_what_exists(s):
    # length smaller than 16: only that many bytes are read, and the check fails cleanly
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV), 5)) == "bad_magic"


@pytest.mark.parametrize("length", [0, -1, -100])
def test_rejects_non_positive_length(s, length):
    stream = ExplodingStream()
    assert code_of(lambda: s.save("a.wav", stream, length)) == "bad_length"
    assert not stream.read_called


def test_rejects_bool_and_non_int_length(s):
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV), True)) == "bad_length"
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV), "44")) == "bad_length"
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV), 44.0)) == "bad_length"
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV), None)) == "bad_length"


def test_rejects_oversize_before_reading(s):
    stream = ExplodingStream()
    assert code_of(lambda: s.save("a.wav", stream, 1001)) == "too_large"
    assert not stream.read_called


def test_exactly_max_file_bytes_is_allowed(s):
    data = WAV + b"\0" * (1000 - len(WAV))
    assert save(s, "a.wav", data).size == 1000


def test_enforces_total_quota(d):
    s = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=100)
    save(s, "a.wav")  # 52 bytes
    stream = ExplodingStream()
    assert code_of(lambda: s.save("b.wav", stream, len(WAV))) == "quota"
    assert not stream.read_called
    assert [b.display_name for b in s.list()] == ["a.wav"]


def test_quota_counts_existing_blobs_exactly(d):
    s = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=2 * len(WAV))
    save(s, "a.wav")
    save(s, "b.wav")  # exactly fills the quota
    assert code_of(lambda: save(s, "c.wav")) == "quota"


def test_deleting_frees_quota(d):
    s = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=len(WAV))
    b = save(s, "a.wav")
    assert code_of(lambda: save(s, "b.wav")) == "quota"
    assert s.delete(b.id)
    assert save(s, "b.wav").display_name == "b.wav"


def test_check_order_extension_beats_size_and_size_beats_quota(d):
    s = BlobStore(d, KINDS, max_file_bytes=100, max_total_bytes=50)
    stream = ExplodingStream()
    assert code_of(lambda: s.save("a.exe", stream, 10**9)) == "bad_extension"
    assert code_of(lambda: s.save("a.wav", stream, 0)) == "bad_length"
    assert code_of(lambda: s.save("a.wav", stream, 101)) == "too_large"  # also over quota
    assert code_of(lambda: s.save("a.wav", stream, 60)) == "quota"
    assert not stream.read_called


def test_reads_only_declared_length(s):
    stream = io.BytesIO(WAV + b"EXTRA")
    b = s.save("a.wav", stream, len(WAV))
    assert b.size == len(WAV)
    assert os.path.getsize(s.path(b.id)) == len(WAV)
    assert stream.read() == b"EXTRA"


def test_large_upload_is_streamed_in_chunks(d):
    s = BlobStore(d, KINDS, max_file_bytes=500_000, max_total_bytes=500_000)
    data = WAV + b"\x07" * (200_000 - len(WAV))
    b = save(s, "big.wav", data)
    with open(s.path(b.id), "rb") as fh:
        assert fh.read() == data


def test_truncated_stream_leaves_no_files(s, d):
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV[:20]), len(WAV))) == "incomplete"
    assert listing(d) == [] or listing(d) == ["index.json"]
    assert s.list() == []


def test_dropped_connection_mid_upload_is_incomplete_and_leaves_nothing(s, d):
    data = WAV + b"\0" * 500
    stream = DroppingStream(data, limit=100)
    assert code_of(lambda: s.save("a.wav", stream, len(data))) == "incomplete"
    assert listing(d) in ([], ["index.json"])
    assert s.list() == []


def test_failure_paths_leave_no_part_files(s, d):
    save(s, "ok.wav")
    code_of(lambda: s.save("a.wav", io.BytesIO(MP3_ID3), len(MP3_ID3)))
    code_of(lambda: s.save("a.wav", io.BytesIO(WAV[:20]), len(WAV)))
    code_of(lambda: s.save("a.wav", DroppingStream(WAV, 30), len(WAV)))
    code_of(lambda: s.save("a.exe", io.BytesIO(WAV), len(WAV)))
    code_of(lambda: s.save("a.wav", io.BytesIO(WAV), 5000))
    assert not [n for n in os.listdir(d) if n.endswith(".part")]
    assert len(os.listdir(d)) == 2  # index.json + the one good blob
    assert len(s.list()) == 1


def test_unexpected_error_while_writing_cleans_up(s, d, monkeypatch):
    def boom(src, dst):
        raise OSError("disk gone")

    monkeypatch.setattr("resources.lib.blobstore.os.replace", boom)
    with pytest.raises(OSError):
        save(s, "a.wav")
    assert not [n for n in os.listdir(d) if n.endswith(".part")]
    assert s.list() == []


def test_path_tricks_are_neutralized(s, d):
    b = save(s, "../../etc/passwd.wav")
    assert b.display_name == "passwd.wav"
    p = s.path(b.id)
    assert os.path.dirname(p) == d and ".." not in os.path.basename(p)
    assert listing(os.path.dirname(d)) == ["blobs"]


def test_path_and_get_reject_malformed_ids(s):
    b = save(s, "a.wav")
    for bad in ["../x", "a" * 32 + "/..", b.id.upper(), b.id[:-1], b.id + "0", "", "default", "x" * 32,
                b.id + ".wav", None, 123]:
        assert s.path(bad) is None
        assert s.get(bad) is None
    assert s.path(b.id) is not None and s.get(b.id) == b


def test_path_none_when_file_missing_on_disk(s):
    b = save(s, "a.wav")
    os.remove(s.path(b.id))
    assert s.path(b.id) is None


def test_get_and_list_skip_entry_whose_file_is_gone(s):
    b1 = save(s, "a.wav")
    b2 = save(s, "b.wav")
    os.remove(s.path(b1.id))
    assert s.list() == [b2]
    assert s.get(b1.id) is None
    assert s.get(b2.id) == b2


def test_used_bytes_ignores_missing_files(d):
    s = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=2 * len(WAV))
    b = save(s, "a.wav")
    save(s, "b.wav")
    os.remove(s.path(b.id))
    assert save(s, "c.wav").display_name == "c.wav"  # the vanished blob no longer counts


def test_list_is_in_save_order(s):
    names = ["c.wav", "a.wav", "b.wav"]
    for n in names:
        save(s, n)
    assert [b.display_name for b in s.list()] == names


def test_index_persists_across_instances(s, d):
    b = save(s, "a.wav")
    s2 = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=5000)
    assert s2.list() == [b]
    assert s2.get(b.id) == b
    with open(os.path.join(d, "index.json"), encoding="utf-8") as fh:
        raw = json.load(fh)
    assert raw == {"blobs": [{"id": b.id, "display_name": "a.wav", "ext": ".wav", "size": len(WAV)}]}


def test_directory_created_on_first_use(s, d):
    assert s.list() == []
    assert os.path.isdir(d)


def test_corrupt_index_fails_soft(d):
    os.makedirs(d)
    with open(os.path.join(d, "index.json"), "w") as fh:
        fh.write("{not json")
    s = BlobStore(d, KINDS, 1000, 5000)
    assert s.list() == []
    assert save(s, "a.wav").display_name == "a.wav"
    assert len(s.list()) == 1


@pytest.mark.parametrize("raw", [
    [], "x", {"blobs": "no"}, {"blobs": [1, "a", None]}, {"nope": []},
    {"blobs": [{"id": "x"}]}, {"blobs": [{"id": "a" * 32, "display_name": "a", "ext": ".wav", "size": "big"}]},
])
def test_wrongly_shaped_index_fails_soft(d, raw):
    os.makedirs(d)
    with open(os.path.join(d, "index.json"), "w") as fh:
        json.dump(raw, fh)
    s = BlobStore(d, KINDS, 1000, 5000)
    assert s.list() == []
    assert save(s, "a.wav").display_name == "a.wav"


def test_index_entry_with_unsafe_id_is_dropped(d):
    os.makedirs(d)
    entry = {"id": "../../evil", "display_name": "x", "ext": ".wav", "size": 3}
    with open(os.path.join(d, "index.json"), "w") as fh:
        json.dump({"blobs": [entry]}, fh)
    s = BlobStore(d, KINDS, 1000, 5000)
    assert s.list() == []


def test_delete_removes_file_and_entry(s):
    b = save(s, "a.wav")
    p = s.path(b.id)
    assert s.delete(b.id) is True
    assert not os.path.exists(p)
    assert s.list() == [] and s.get(b.id) is None


def test_delete_unknown_or_malformed_returns_false(s, d):
    assert s.delete("a" * 32) is False
    assert s.delete("../x") is False
    assert s.delete(None) is False
    assert listing(os.path.dirname(d)) == ["blobs"]


def test_delete_with_file_already_missing_is_true(s):
    b = save(s, "a.wav")
    os.remove(s.path(b.id))
    assert s.delete(b.id) is True
    assert s.delete(b.id) is False


def test_rename_delete_list(s):
    b1 = save(s, "a.wav")
    b2 = save(s, "b.mp3", MP3_ID3)
    r = s.rename(b1.id, "Morning birds")
    assert r == Blob(b1.id, "Morning birds", ".wav", len(WAV))
    assert s.get(b1.id) == r
    assert [b.display_name for b in s.list()] == ["Morning birds", "b.mp3"]
    assert s.delete(b2.id) is True
    assert s.list() == [r]
    assert BlobStore(os.path.dirname(s.path(b1.id)), KINDS, 1000, 5000).list() == [r]


# --- display names ---------------------------------------------------------------------

def test_display_name_backslash_separators(s):
    assert save(s, "C:\\Users\\me\\song.wav").display_name == "song.wav"
    assert save(s, "..\\..\\x/y\\z.wav").display_name == "z.wav"


def test_display_name_control_chars_stripped_unicode_kept(s):
    b = save(s, "  \x00a\x07l\u202eam\u200b\n\u00e9\u4e2d\u6587 \U0001F514.wav\t ")
    assert b.display_name == "alam\u00e9\u4e2d\u6587 \U0001F514.wav"


def test_display_name_capped_at_100_preserving_extension(s):
    b = save(s, "x" * 300 + ".wav")
    assert len(b.display_name) == 100 and b.display_name.endswith(".wav")
    assert b.display_name == "x" * 96 + ".wav"
    b = save(s, "\u4e2d" * 150 + ".MP3", MP3_ID3)
    assert len(b.display_name) == 100 and b.display_name.endswith(".MP3")


def test_display_name_exactly_100_untouched(s):
    name = "y" * 96 + ".wav"
    assert save(s, name).display_name == name


def test_display_name_with_empty_stem_becomes_unnamed(s):
    assert save(s, "\x00\x01.wav").display_name == "unnamed.wav"
    assert save(s, "\u200b \u200b.MP3", MP3_ID3).display_name == "unnamed.MP3"
    assert save(s, "some/dir/.wav").display_name == "unnamed.wav"
    assert save(s, ".wav").display_name == "unnamed.wav"


def test_rename_sanitizes_and_caps_without_forcing_extension(s):
    b = save(s, "a.wav")
    assert s.rename(b.id, " ../../New\x00 name ").display_name == "New name"
    assert s.rename(b.id, "z" * 150).display_name == "z" * 100
    assert s.rename(b.id, "C:\\a\\b").display_name == "b"
    assert s.rename(b.id, "\u00fcber \U0001F3B5").display_name == "\u00fcber \U0001F3B5"


def test_rename_bad_name_and_not_found(s):
    b = save(s, "a.wav")
    for empty in ["", "   ", "\x00\x01", "a/", "\\", "../"]:
        assert code_of(lambda: s.rename(b.id, empty)) == "bad_name"
    assert s.get(b.id).display_name == "a.wav"
    assert code_of(lambda: s.rename("a" * 32, "x")) == "not_found"
    assert code_of(lambda: s.rename("../x", "x")) == "not_found"


# --- concurrency -----------------------------------------------------------------------

def test_concurrent_saves_cannot_both_exceed_quota(d):
    s = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=len(WAV) + 10)
    gate = threading.Barrier(2)
    results = []

    class GatedStream(io.BytesIO):
        def read(self, n=-1):
            try:
                gate.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass
            return super().read(n)

    def worker(name):
        try:
            s.save(name, GatedStream(WAV), len(WAV))
            results.append("ok")
        except BlobError as e:
            results.append(e.code)

    threads = [threading.Thread(target=worker, args=("t%d.wav" % i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(results) == ["ok", "quota"]
    assert len(s.list()) == 1
    assert not [n for n in os.listdir(d) if n.endswith(".part")]


# --- short reads (a socket-backed stream returns what one receive gave) ---------------------------------------

class TrickleStream(io.RawIOBase):
    """Hands out at most `step` bytes per read, like BodyReader over a slow TCP connection."""

    def __init__(self, data, step=1):
        self._data, self._pos, self._step = data, 0, step
        self.sizes = []

    def readable(self):
        return True

    def read(self, n=-1):
        self.sizes.append(n)
        chunk = self._data[self._pos:self._pos + min(n, self._step)]
        self._pos += len(chunk)
        return chunk


@pytest.mark.parametrize("step", [1, 2, 5, 15, 16, 17, 100])
def test_short_reads_do_not_fail_the_magic_check_or_corrupt_the_file(s, step):
    data = WAV + bytes(range(200))
    b = s.save("a.wav", TrickleStream(data, step), len(data))
    with open(s.path(b.id), "rb") as fh:
        assert fh.read() == data
    assert b.size == len(data)


def test_short_reads_with_a_validator_window(d):
    seen = []

    def validator(head):
        seen.append(bytes(head))

    store = BlobStore(d, KINDS, 1000, 5000, validators={".wav": validator}, head_bytes=64)
    data = WAV + bytes(range(100))
    store.save("a.wav", TrickleStream(data, 3), len(data))
    assert seen == [data[:64]]                                     # the validator sees the complete window, once


def test_a_head_cut_short_by_the_end_of_the_stream_is_incomplete_not_bad_magic(s):
    assert code_of(lambda: s.save("a.wav", TrickleStream(WAV[:5], 1), len(WAV))) == "incomplete"
    assert code_of(lambda: s.save("a.wav", TrickleStream(b"", 1), len(WAV))) == "incomplete"
    assert [e for e in os.listdir(s._dir) if e != "index.json"] == []


def test_a_validator_window_cut_short_is_incomplete(d):
    store = BlobStore(d, KINDS, 1000, 5000, validators={".wav": lambda head: None}, head_bytes=64)
    assert code_of(lambda: store.save("a.wav", TrickleStream(WAV[:30], 4), len(WAV) + 100)) == "incomplete"


def test_a_validator_refusal_commits_nothing(d):
    def refuse(head):
        raise BlobError("bad_audio", "no")

    store = BlobStore(d, KINDS, 1000, 5000, validators={".wav": refuse}, head_bytes=64)
    assert code_of(lambda: store.save("a.wav", io.BytesIO(WAV + b"\0" * 100), len(WAV) + 100)) == "bad_audio"
    assert [e for e in os.listdir(d) if e != "index.json"] == [] and store.list() == []


def test_min_file_bytes(d):
    store = BlobStore(d, KINDS, 1000, 5000, min_file_bytes=64)
    assert code_of(lambda: store.save("a.wav", io.BytesIO(WAV[:40]), 40)) == "too_small"
    assert store.save("a.wav", io.BytesIO(WAV + b"\0" * 30), len(WAV) + 30)


# --- a damaged or missing index is recovered from the files on disk, never swept ---------------------------------------

def fresh(d):
    return BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=5000)


def write_index(d, text):
    with open(os.path.join(d, "index.json"), "w", encoding="utf-8") as fh:
        fh.write(text)


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def corrupt_names(d):
    return sorted(n for n in os.listdir(d) if ".corrupt" in n)


def capture_warnings(monkeypatch):
    messages = []
    monkeypatch.setattr("resources.lib.blobstore.log.warning", lambda fmt, *a: messages.append(fmt % a))
    return messages


def three_blobs(d):
    """Three stored blobs with distinct, increasing file times (the recovered order is oldest first)."""
    store = fresh(d)
    blobs = [save(store, "n%d.wav" % i, WAV + bytes([i]) * i) for i in range(3)]
    for i, blob in enumerate(blobs):
        stamp = 1_700_000_000 + i * 100
        os.utime(os.path.join(d, blob.id + ".wav"), (stamp, stamp))
    return blobs


def test_a_corrupt_index_with_three_blobs_loses_none_over_a_restart_cycle(d, monkeypatch):
    blobs = three_blobs(d)
    write_index(d, "{not json")
    messages = capture_warnings(monkeypatch)

    first = fresh(d)
    listed = first.list()
    assert [b.id for b in listed] == [b.id for b in blobs]
    assert [b.display_name for b in listed] == ["Recovered " + b.id[:8] for b in blobs]
    assert [b.size for b in listed] == [len(WAV) + i for i in range(3)]
    assert [b.ext for b in listed] == [".wav"] * 3
    assert read_text(os.path.join(d, "index.json.corrupt")) == "{not json"
    assert len(messages) == 1 and "recovered 3" in messages[0]

    added = save(first, "new.wav")                         # the upload that used to make the next sweep eat the rest
    assert len(first.list()) == 4
    for _ in range(2):                                     # two more restarts
        again = fresh(d)
        assert [b.id for b in again.list()] == [b.id for b in blobs] + [added.id]
        for blob in blobs:
            assert os.path.isfile(os.path.join(d, blob.id + ".wav"))
    assert len(messages) == 1                              # later loads see a healthy index: no more warnings


def test_the_recovered_index_is_written_to_disk_as_a_valid_index(d):
    blobs = three_blobs(d)
    write_index(d, "")
    fresh(d).list()
    with open(os.path.join(d, "index.json"), encoding="utf-8") as fh:
        raw = json.load(fh)
    assert [e["id"] for e in raw["blobs"]] == [b.id for b in blobs]
    assert all(e["ext"] == ".wav" and e["display_name"].startswith("Recovered ") for e in raw["blobs"])


@pytest.mark.parametrize("damage", ["", "   ", "\x00\x01garbage", "{", "[]", "null", '"text"', "42", '{"blobs": 5}',
                                    '{"nope": []}', '{"blobs": {"a": 1}}'])
def test_every_kind_of_damaged_index_is_recovered_and_nothing_is_swept_in_that_process(d, monkeypatch, damage):
    blobs = three_blobs(d)
    with open(os.path.join(d, "9" * 32 + ".wav"), "wb") as fh:    # an unindexed, unrecoverable file of an allowed type
        fh.write(b"junk")
    write_index(d, damage)
    messages = capture_warnings(monkeypatch)
    store = fresh(d)
    assert [b.id for b in store.list()] == [b.id for b in blobs]
    assert os.path.exists(os.path.join(d, "9" * 32 + ".wav"))     # not swept by the process that found the damage
    assert len(messages) == 1 and "1 file(s) unrecoverable" in messages[0]
    assert read_text(os.path.join(d, "index.json.corrupt")) == damage
    fresh(d).list()                                         # the next start loads the provisional index: junk goes now
    assert not os.path.exists(os.path.join(d, "9" * 32 + ".wav"))
    assert all(os.path.isfile(os.path.join(d, b.id + ".wav")) for b in blobs)


def test_a_missing_index_without_blobs_is_a_fresh_store(d, monkeypatch):
    os.makedirs(d)
    messages = capture_warnings(monkeypatch)
    assert fresh(d).list() == []
    assert messages == [] and os.listdir(d) == []           # nothing recovered, nothing written, nothing renamed


def test_a_missing_index_with_blobs_is_treated_like_a_corrupt_one(d, monkeypatch):
    blobs = three_blobs(d)
    os.remove(os.path.join(d, "index.json"))
    messages = capture_warnings(monkeypatch)
    store = fresh(d)
    assert [b.id for b in store.list()] == [b.id for b in blobs]
    assert len(messages) == 1 and "missing" in messages[0] and "recovered 3" in messages[0]
    assert corrupt_names(d) == []                           # there was no file to set aside
    assert [b.id for b in fresh(d).list()] == [b.id for b in blobs]


def test_only_files_named_like_a_stored_blob_with_the_right_content_are_recovered(d):
    os.makedirs(d)
    good = "a" * 32
    names = {
        good + ".wav": WAV,
        "b" * 32 + ".wav": b"not a wav file at all",            # bad magic
        "c" * 32 + ".txt": WAV,                                 # not an allowed type
        "notes.wav": WAV,                                       # not an id
        "D" * 32 + ".wav": WAV,                                 # id regex is lower-case hex
        "e" * 32 + ".WAV": WAV,                                 # the store only writes lower-case extensions
    }
    for name, data in names.items():
        with open(os.path.join(d, name), "wb") as fh:
            fh.write(data)
    os.mkdir(os.path.join(d, "f" * 32 + ".wav"))                # a directory
    os.symlink(os.path.join(d, good + ".wav"), os.path.join(d, "1" * 32 + ".wav"))   # a symlink is never a blob
    write_index(d, "garbage")
    store = fresh(d)
    assert [b.id for b in store.list()] == [good]
    assert store.get(good).display_name == "Recovered aaaaaaaa"
    assert store.path(good) == os.path.join(d, good + ".wav")


def test_a_file_under_the_minimum_size_is_not_recovered(d):
    os.makedirs(d)
    with open(os.path.join(d, "a" * 32 + ".wav"), "wb") as fh:
        fh.write(WAV)
    write_index(d, "{")
    store = BlobStore(d, KINDS, max_file_bytes=1000, max_total_bytes=5000, min_file_bytes=len(WAV) + 1)
    assert store.list() == []


def test_corrupt_copies_are_rotated_and_only_the_three_newest_are_kept(d):
    os.makedirs(d)
    with open(os.path.join(d, "index.json.corrupt.7"), "w") as fh:
        fh.write("ancient")
    for n in range(1, 6):
        write_index(d, "damage-%d" % n)
        fresh(d).list()
    assert corrupt_names(d) == ["index.json.corrupt", "index.json.corrupt.1", "index.json.corrupt.2"]
    contents = [read_text(os.path.join(d, name)) for name in corrupt_names(d)]
    assert contents == ["damage-5", "damage-4", "damage-3"]
    assert json.loads(read_text(os.path.join(d, "index.json"))) == {"blobs": []}


def test_a_partly_malformed_index_keeps_its_valid_entries_and_recovers_the_rest(d, monkeypatch):
    blobs = three_blobs(d)
    with open(os.path.join(d, "index.json"), encoding="utf-8") as fh:
        raw = json.load(fh)
    raw["blobs"] = [dict(raw["blobs"][0], display_name="Kept name"), "junk", {"id": "x"}]   # entries 1 and 2 are gone
    write_index(d, json.dumps(raw))
    messages = capture_warnings(monkeypatch)
    store = fresh(d)
    assert [(b.id, b.display_name) for b in store.list()] == [
        (blobs[0].id, "Kept name"), (blobs[1].id, "Recovered " + blobs[1].id[:8]), (blobs[2].id, "Recovered " + blobs[2].id[:8])]
    assert len(messages) == 1 and "2 malformed entries" in messages[0]
    assert os.path.exists(os.path.join(d, "index.json.corrupt"))
    assert [b.id for b in fresh(d).list()] == [b.id for b in blobs]


def test_a_healthy_index_still_sweeps_its_orphans(d):
    blobs = three_blobs(d)
    orphan = os.path.join(d, "9" * 32 + ".wav")
    with open(orphan, "wb") as fh:
        fh.write(WAV)
    assert [b.id for b in fresh(d).list()] == [b.id for b in blobs]
    assert not os.path.exists(orphan)
    assert corrupt_names(d) == []


def test_part_files_follow_their_age_rule_during_a_recovery(d):
    three_blobs(d)
    fresh_part, old_part = os.path.join(d, "fresh.part"), os.path.join(d, "old.part")
    for path in (fresh_part, old_part):
        with open(path, "wb") as fh:
            fh.write(b"in flight")
    os.utime(old_part, (1, 1))
    write_index(d, "{")
    fresh(d).list()
    assert os.path.exists(fresh_part) and not os.path.exists(old_part)


def test_a_failed_recovery_write_leaves_the_damaged_index_and_the_blobs_alone_and_the_next_start_retries(d, monkeypatch):
    import resources.lib.blobstore as blobstore_module
    blobs = three_blobs(d)
    write_index(d, "{not json")
    strays = os.path.join(d, "9" * 32 + ".wav")
    with open(strays, "wb") as fh:                          # unindexed junk: must not be swept by the failing process either
        fh.write(b"junk")
    real = blobstore_module.atomic_write_json

    def disk_full(path, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(blobstore_module, "atomic_write_json", disk_full)
    messages = capture_warnings(monkeypatch)
    store = fresh(d)
    assert [b.id for b in store.list()] == [b.id for b in blobs]         # still served from memory
    assert read_text(os.path.join(d, "index.json")) == "{not json"         # the damaged index is untouched
    assert corrupt_names(d) == [] and not os.path.exists(os.path.join(d, "index.json.recovered"))
    assert os.path.exists(strays) and all(os.path.isfile(os.path.join(d, b.id + ".wav")) for b in blobs)
    assert len(messages) == 1 and "could not write the recovered index" in messages[0] and "OSError" in messages[0]

    monkeypatch.setattr(blobstore_module, "atomic_write_json", real)       # the disk works again at the next start
    messages[:] = []
    again = fresh(d)
    assert [b.id for b in again.list()] == [b.id for b in blobs]
    assert read_text(os.path.join(d, "index.json.corrupt")) == "{not json"
    assert len(messages) == 1 and "recovered 3" in messages[0]
    assert [b.id for b in fresh(d).list()] == [b.id for b in blobs]
    assert not os.path.exists(strays)                                       # the healthy start finally sweeps the junk


def test_a_failed_recovery_write_for_a_missing_index_changes_nothing_on_disk(d, monkeypatch):
    import resources.lib.blobstore as blobstore_module
    blobs = three_blobs(d)
    os.remove(os.path.join(d, "index.json"))

    def disk_full(path, data):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(blobstore_module, "atomic_write_json", disk_full)
    assert [b.id for b in fresh(d).list()] == [b.id for b in blobs]
    assert not os.path.exists(os.path.join(d, "index.json"))
    assert sorted(n for n in os.listdir(d) if n.endswith(".wav")) == sorted(b.id + ".wav" for b in blobs)
