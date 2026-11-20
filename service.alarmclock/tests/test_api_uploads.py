"""Task 20: sound and media upload routes on a real ApiServer (port 0), a real Sounds and a real Media in a temp dir."""
from __future__ import annotations

import http.client
import io
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

import resources.lib.api_uploads as uploads_module
from tests import blobs
from resources.lib.api_uploads import register_upload_routes
from resources.lib.blobstore import BlobError
from resources.lib.httpcore import Headers, Request
from resources.lib.media import MAX_IMAGE_BYTES, Media
from resources.lib.server import ApiServer, Router
from resources.lib.sounds import DEFAULT_ID, MAX_SOUND_BYTES, Sounds
from tests.test_api import PW, Resp
from tests.test_server_core import raw_exchange, status_of

BUNDLED = str(Path(uploads_module.__file__).resolve().parents[2] / "resources" / "sounds" / "default_alarm.wav")
WAV, MP3_ID3, PNG, JPG = blobs.wav(), blobs.mp3_id3(), blobs.png(), blobs.jpeg()
WEBP = blobs.webp_vp8()


class Rig:
    def __init__(self, tmp_path, **server_kw):
        self.tmp = tmp_path
        self.sounds = Sounds(str(tmp_path), BUNDLED)
        self.media = Media(str(tmp_path))
        self.sounds_dir = str(tmp_path / "sounds")
        self.media_dir = str(tmp_path / "media")
        router = Router()
        register_upload_routes(router, self.sounds, self.media)
        self.router = router
        self.server = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path),
                                router=router, poll_interval=0.01, **server_kw)
        self.server.start()

    @property
    def port(self):
        return self.server.port

    def request(self, method, path, body=None, auth=True, headers=None, ctype=None):
        hdrs = dict(headers or {})
        if ctype is not None:
            hdrs["Content-Type"] = ctype
        if body is not None and not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        if auth:
            hdrs["Authorization"] = "Bearer " + PW
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=hdrs)
            r = conn.getresponse()
            return Resp(r.status, r.msg, r.read())
        finally:
            conn.close()

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def put(self, path, data, ctype="audio/wav", **kw):
        return self.request("PUT", path, body=data, ctype=ctype, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)

    def patch(self, path, body, **kw):
        return self.request("PATCH", path, body=body, **kw)

    def head(self, length, path="/api/sounds/a.wav", ctype="audio/wav", extra=b""):
        return ("PUT %s HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n%s\r\n"
                % (path, PW, ctype, length, extra.decode())).encode()

    def hold(self, data=None, length=1000, path="/api/sounds/held.wav"):
        """An upload that has started and is still open: the headers and part of the body, then nothing."""
        image = "/media/" in path
        data = data if data is not None else (PNG[:20] if image else WAV[:20])
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(self.head(length, path, "image/png" if image else "audio/wav") + data)
        return s

    def store_files(self, directory):
        return sorted(os.listdir(directory)) if os.path.isdir(directory) else []


@pytest.fixture
def rig(tmp_path):
    before = set(threading.enumerate())
    r = Rig(tmp_path)
    yield r
    r.server.stop()
    deadline = time.time() + 3
    while time.time() < deadline:
        leaked = [t for t in threading.enumerate() if t not in before and t.is_alive()]
        if not leaked:
            break
        time.sleep(0.02)
    assert not leaked, "leaked threads: %r" % leaked


def wait_until(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# ---------------------------------------------------------------- the brief's sketches

def test_upload_wav_then_list_stream_rename_delete(rig):
    r = rig.put("/api/sounds/Morning%20birds.wav", WAV)
    assert r.status == 201
    sound = r.json()
    assert set(sound) == {"id", "name", "size", "builtin", "type"}
    assert sound["name"] == "Morning birds" and sound["size"] == len(WAV) and sound["builtin"] is False
    assert sound["type"] == "audio/wav"
    listed = rig.get("/api/sounds").json()
    assert listed[0]["id"] == DEFAULT_ID and listed[0]["builtin"] is True
    assert sound in listed
    f = rig.get("/api/sounds/%s/file" % sound["id"])
    assert f.status == 200 and f.body == WAV
    p = rig.patch("/api/sounds/" + sound["id"], {"name": "Birdsong"})
    assert p.status == 200 and p.json()["name"] == "Birdsong" and p.json()["id"] == sound["id"]
    assert [s["name"] for s in rig.get("/api/sounds").json()][-1] == "Birdsong"
    d = rig.delete("/api/sounds/" + sound["id"])
    assert d.status == 204 and d.body == b""
    assert rig.get("/api/sounds/%s/file" % sound["id"]).status == 404
    assert [s["id"] for s in rig.get("/api/sounds").json()] == [DEFAULT_ID]


def test_upload_requires_content_length_and_known_type(rig):
    # A chunked upload: the server answers 411 from the headers alone and may close before the body is sent, so read the
    # status line first and tolerate a reset / broken pipe on the body send.
    s = socket.create_connection(("127.0.0.1", rig.port), timeout=5)
    try:
        s.settimeout(5)
        s.sendall(("PUT /api/sounds/a.wav HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: audio/wav\r\n"
                   "Authorization: Bearer %s\r\nTransfer-Encoding: chunked\r\n\r\n" % PW).encode())
        raw = b""
        try:
            while b"\r\n" not in raw:
                chunk = s.recv(4096)
                if not chunk:
                    break
                raw += chunk
        except ConnectionResetError:
            pass
        try:
            s.sendall(b"%x\r\n" % len(WAV) + WAV + b"\r\n0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass
    finally:
        s.close()
    assert raw.startswith(b"HTTP/1.1 411"), raw
    assert rig.put("/api/sounds/a.wav", WAV, ctype="text/plain").status == 415
    assert rig.put("/api/sounds/a.wav", WAV, ctype=None).status == 415
    assert rig.put("/api/sounds/a.wav", WAV, ctype="image/png").status == 415
    assert rig.put("/api/media/a.png", PNG, ctype="audio/wav").status == 415
    assert rig.put("/api/media/a.png", PNG, ctype="image/gif").status == 415
    assert rig.store_files(rig.sounds_dir) in ([], ["index.json"])


@pytest.mark.parametrize("ctype", ["audio/wav", "AUDIO/WAV", "audio/wav; charset=x", "audio/x-wav", "audio/wave",
                                   "audio/mpeg", "Audio/MP3 ;foo=bar"])
def test_content_type_is_case_insensitive_and_ignores_parameters(rig, ctype):
    assert rig.put("/api/sounds/a.wav", WAV, ctype=ctype).status == 201


def test_spoofed_and_bad_extension_422(rig):
    assert rig.put("/api/sounds/a.wav", MP3_ID3).status == 422
    assert rig.put("/api/sounds/a.mp3", WAV).status == 422
    assert rig.put("/api/sounds/a.exe", WAV).status == 422
    assert rig.put("/api/sounds/a.wav.exe", WAV).status == 422
    assert rig.put("/api/sounds/noextension", WAV).status == 422
    assert rig.put("/api/sounds/.wav.", WAV).status == 422
    assert rig.put("/api/sounds/a.wav", b"").status == 422
    assert [e for e in rig.store_files(rig.sounds_dir) if e != "index.json"] == []


def test_uppercase_extension_is_accepted_and_the_stored_extension_is_lowercase(rig):
    r = rig.put("/api/sounds/LOUD.WAV", WAV)
    assert r.status == 201 and r.json()["name"] == "LOUD"
    assert os.path.isfile(os.path.join(rig.sounds_dir, r.json()["id"] + ".wav"))
    assert rig.get("/api/sounds/%s/file" % r.json()["id"]).headers["Content-Type"] == "audio/wav"


def test_oversize_declared_length_413_without_reading(rig):
    for path, limit in (("/api/sounds/a.wav", MAX_SOUND_BYTES), ("/api/media/a.png", MAX_IMAGE_BYTES)):
        ctype = "audio/wav" if "sounds" in path else "image/png"
        started = time.time()
        raw = raw_exchange(rig.port, rig.head(limit + 1, path, ctype), read_timeout=3.0)  # the body is never sent
        assert status_of(raw) == 413, raw
        assert b"connection: close" in raw.lower()
        assert time.time() - started < 2.5               # answered and closed at once, not after a timeout
    assert rig.store_files(rig.sounds_dir) in ([], ["index.json"])


def test_the_limit_itself_is_accepted_by_the_route_but_not_by_a_bad_body(rig):
    # exactly at the limit the route reads the body (it is not a 413); a short body then is an incomplete upload
    s = socket.create_connection(("127.0.0.1", rig.port), timeout=5)
    s.sendall(rig.head(MAX_SOUND_BYTES) + WAV)
    s.close()
    assert wait_until(lambda: rig.put("/api/sounds/ok.wav", WAV).status == 201)


def test_traversal_filenames_never_reach_the_file_system(rig):
    r = rig.put("/api/sounds/..%2f..%2fx.wav", WAV)           # an encoded slash never matches a route
    assert r.status == 404
    r = rig.put("/api/sounds/..%5c..%5cx.wav", WAV)            # a backslash is just part of the name
    assert r.status == 201 and r.json()["name"] == "x"
    assert sorted(os.listdir(rig.sounds_dir)) == sorted([r.json()["id"] + ".wav", "index.json"])
    assert not (rig.tmp / "x.wav").exists()
    assert rig.put("/api/sounds/ev%00il.wav", WAV).status == 404
    assert rig.put("/api/sounds/..", WAV).status == 404


def test_names_are_sanitised(rig):
    r = rig.put("/api/sounds/a%0d%0aSet-Cookie%3A%20pwn%3D1%E2%80%AEgnp%09%20%20%20b.wav", WAV)
    assert r.status == 201
    name = r.json()["name"]
    assert name == "a Set-Cookie: pwn=1gnp b"
    assert "\r" not in name and "\n" not in name and "‮" not in name
    for key in r.headers.keys():
        assert "\r" not in r.headers[key] and "\n" not in r.headers[key]
    assert rig.get("/api/sounds").json()[-1]["name"] == name


def test_a_5000_character_filename_is_clipped(rig):
    r = rig.put("/api/sounds/%s.wav" % ("a" * 5000), WAV)
    assert r.status == 201 and r.json()["name"] == "a" * 100


def test_a_name_of_only_control_characters_or_blank_is_rejected_or_unnamed(rig):
    assert rig.put("/api/sounds/%E2%80%AE.wav", WAV).json()["name"] == "unnamed"
    assert rig.put("/api/sounds/%20%20", WAV).status == 422


def test_a_shorter_body_than_declared_leaves_nothing_behind(rig):
    done = threading.Event()
    real = rig.sounds.save

    def spy(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        finally:
            done.set()

    rig.sounds.save = spy
    s = socket.create_connection(("127.0.0.1", rig.port), timeout=5)
    s.sendall(rig.head(1000) + WAV[:40])
    s.close()
    assert done.wait(3), "the handler never finished"
    assert [e for e in rig.store_files(rig.sounds_dir) if e != "index.json"] == []
    assert rig.get("/api/sounds").json()[-1]["id"] == DEFAULT_ID and len(rig.get("/api/sounds").json()) == 1
    rig.sounds.save = real
    assert rig.put("/api/sounds/ok.wav", WAV).status == 201      # the server still serves


def test_a_dripping_client_is_cut_off_by_the_body_deadline_and_leaves_nothing(tmp_path):
    r = Rig(tmp_path, body_deadline=0.4)
    try:
        s = r.hold()
        s.settimeout(3)
        started = time.time()
        while True:                                  # the server answers and closes once the deadline has passed
            try:
                if not s.recv(4096):
                    break
            except OSError:
                break
        assert time.time() - started < 2.5
        s.close()
        assert wait_until(lambda: [e for e in r.store_files(r.sounds_dir) if e != "index.json"] == [])
        assert r.put("/api/sounds/ok.wav", WAV).status == 201
    finally:
        r.server.stop()


def test_the_handler_never_reads_the_whole_body_at_once(rig):
    """Streaming: every read has a size (never `read()` / `read(-1`) and is at most 64 KiB."""
    sizes = []

    class Spy(io.BytesIO):
        def read(self, n=-1):
            sizes.append(n)
            return super().read(n)

    data = WAV + b"\0" * 300000
    match = rig.server.router.resolve("PUT", "/api/sounds/big.wav")
    req = Request("PUT", "/api/sounds/big.wav", {}, Headers({"Content-Type": "audio/wav"}), len(data), Spy(data),
                  match.params, "127.0.0.1", match.route.max_body)
    resp = match.route.handler(req)
    assert resp.status == 201
    assert sizes and all(isinstance(n, int) and 0 < n <= 64 * 1024 for n in sizes), sizes
    assert sum(1 for n in sizes if n > 16) >= 4


def test_quota_exceeded_is_413_quota_exceeded(rig):
    rig.sounds._store._max_total = len(WAV) * 2 + 1
    assert rig.put("/api/sounds/a.wav", WAV).status == 201
    assert rig.put("/api/sounds/b.wav", WAV).status == 201
    r = rig.put("/api/sounds/c.wav", WAV)
    assert r.status == 413 and r.code() == "quota_exceeded"
    rig.media._max_total = len(PNG) - 1
    r = rig.put("/api/media/a.png", PNG, ctype="image/png")
    assert r.status == 413 and r.code() == "quota_exceeded"


def test_blob_too_large_maps_to_413_too_large(rig, monkeypatch):
    def refuse(*a, **k):
        raise BlobError("too_large", "x")

    monkeypatch.setattr(rig.sounds, "save", refuse)
    r = rig.put("/api/sounds/a.wav", WAV)
    assert r.status == 413 and r.code() == "too_large"


def test_unexpected_blob_errors_are_4xx_and_release_the_capacity(rig, monkeypatch):
    def weird(*a, **k):
        raise BlobError("something_new", "x")

    def worse(*a, **k):
        raise ValueError("also new")

    monkeypatch.setattr(rig.sounds, "save", weird)
    assert [rig.put("/api/sounds/a.wav", WAV).status for _ in range(5)] == [422] * 5      # never 429: nothing leaked
    monkeypatch.setattr(rig.sounds, "save", worse)
    assert [rig.put("/api/sounds/a.wav", WAV).status for _ in range(5)] == [422] * 5
    monkeypatch.setattr(rig.sounds, "save", lambda *a, **k: 1 / 0)
    assert [rig.put("/api/sounds/a.wav", WAV).status for _ in range(3)] == [500] * 3
    monkeypatch.undo()
    assert rig.put("/api/sounds/a.wav", WAV).status == 201


# ---------------------------------------------------------------- concurrency

def test_the_third_concurrent_upload_is_429_busy_and_capacity_is_released_afterwards(rig):
    held = [rig.hold(), rig.hold(path="/api/media/held.png")]
    time.sleep(0.3)                                             # both handlers are inside the body read
    r = rig.put("/api/sounds/third.wav", WAV)
    assert r.status == 429 and r.code() == "busy" and r.headers["Retry-After"] == "2"
    assert rig.put("/api/media/third.png", PNG, ctype="image/png").status == 429   # one budget across both routes
    for s in held:
        s.close()
    assert wait_until(lambda: rig.put("/api/sounds/ok.wav", WAV).status == 201)
    assert rig.put("/api/media/ok.png", PNG, ctype="image/png").status == 201
    again = [rig.hold(), rig.hold()]                            # the full capacity (2) is back
    time.sleep(0.3)
    assert rig.put("/api/sounds/third.wav", WAV).status == 429
    for s in again:
        s.close()
    assert wait_until(lambda: rig.put("/api/sounds/last.wav", WAV).status == 201)
    assert [e for e in rig.store_files(rig.sounds_dir) if e.endswith(".part")] == []


def test_four_simultaneous_uploads_keep_the_index_consistent(rig):
    results, errors = [], []
    barrier = threading.Barrier(4)

    def worker(i):
        try:
            barrier.wait(5)
            for _ in range(200):
                r = rig.put("/api/sounds/s%d.wav" % i, WAV + bytes([i]) * 200000)
                if r.status != 429:
                    results.append(r.status)
                    return
                time.sleep(0.02)
            errors.append("always busy")
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors and results == [201] * 4
    listed = rig.get("/api/sounds").json()
    assert sorted(s["name"] for s in listed if not s["builtin"]) == ["s0", "s1", "s2", "s3"]
    on_disk = json.loads(Path(rig.sounds_dir, "index.json").read_text())["blobs"]
    assert sorted(b["id"] for b in on_disk) == sorted(s["id"] for s in listed if not s["builtin"])
    assert sorted(os.listdir(rig.sounds_dir)) == sorted([b["id"] + ".wav" for b in on_disk] + ["index.json"])


# ---------------------------------------------------------------- serving

def test_serving_a_sound_headers_and_content_type_from_the_stored_extension(rig):
    r = rig.put("/api/sounds/a.wav", WAV, ctype="audio/mpeg")          # the client's type is never trusted
    f = rig.get("/api/sounds/%s/file" % r.json()["id"])
    assert f.status == 200 and f.body == WAV
    assert f.headers["Content-Type"] == "audio/wav"
    assert f.headers["X-Content-Type-Options"] == "nosniff"
    assert f.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert f.headers["Content-Disposition"] == "inline"
    assert f.headers["Accept-Ranges"] == "bytes"


def test_range_request_on_a_sound(rig):
    sid = rig.put("/api/sounds/a.wav", WAV).json()["id"]
    r = rig.get("/api/sounds/%s/file" % sid, headers={"Range": "bytes=4-11"})
    assert r.status == 206 and r.body == WAV[4:12]
    assert r.headers["Content-Range"] == "bytes 4-11/%d" % len(WAV)
    assert r.headers["Content-Type"] == "audio/wav"
    assert rig.get("/api/sounds/%s/file" % sid, headers={"Range": "bytes=-5"}).body == WAV[-5:]
    assert rig.get("/api/sounds/%s/file" % sid, headers={"Range": "bytes=9999-"}).status == 416


def test_the_default_sound_is_served_from_the_bundled_file(rig):
    f = rig.get("/api/sounds/default/file")
    assert f.status == 200 and f.body == Path(BUNDLED).read_bytes()
    assert f.headers["Content-Type"] == "audio/wav"
    assert rig.get("/api/sounds/default/file", headers={"Range": "bytes=0-3"}).body == b"RIFF"


def test_default_sound_cannot_be_renamed_or_deleted(rig):
    assert rig.delete("/api/sounds/default").status == 409
    assert rig.patch("/api/sounds/default", {"name": "x"}).status == 409
    assert rig.get("/api/sounds").json()[0]["name"] != "x"
    assert rig.get("/api/sounds/default/file").status == 200


def test_mp3_is_stored_and_served_as_audio_mpeg(rig):
    r = rig.put("/api/sounds/a.mp3", MP3_ID3, ctype="audio/mp3")
    assert r.status == 201 and r.json()["type"] == "audio/mpeg"
    assert rig.get("/api/sounds/%s/file" % r.json()["id"]).headers["Content-Type"] == "audio/mpeg"


@pytest.mark.parametrize("bad", ["a%20b", "x" * 65, "..%2f..%2fetc%2fpasswd", "%2e%2e", "a.b", "a%00b", "%E2%80%AE",
                                 "f" * 32, "a" * 64, "no-such-id"])
def test_ids_must_match_the_id_format_and_exist(rig, bad):
    for path in ("/api/sounds/%s/file", "/api/media/%s"):
        r = rig.get(path % bad)
        assert r.status == 404, (path, bad, r.status)
    assert rig.delete("/api/sounds/" + bad).status == 404
    assert rig.delete("/api/media/" + bad).status == 404
    assert rig.patch("/api/sounds/" + bad, {"name": "x"}).status == 404


def test_a_symlink_in_the_store_is_never_served(rig):
    outside = rig.tmp / "secret.wav"
    outside.write_bytes(WAV + b"SECRET")
    sid = rig.put("/api/sounds/a.wav", WAV).json()["id"]
    stored = Path(rig.sounds_dir, sid + ".wav")
    stored.unlink()
    stored.symlink_to(outside)
    assert rig.get("/api/sounds/%s/file" % sid).status == 404
    assert sid not in [s["id"] for s in rig.get("/api/sounds").json()]
    mid = rig.put("/api/media/a.png", PNG, ctype="image/png").json()["id"]
    image = Path(rig.media_dir, mid + ".png")
    image.unlink()
    outside_png = rig.tmp / "secret.png"
    outside_png.write_bytes(PNG)
    image.symlink_to(outside_png)
    assert rig.get("/api/media/" + mid).status == 404
    assert rig.get("/api/media").json() == []


def test_responses_never_contain_file_system_paths(rig):
    sid = rig.put("/api/sounds/a.wav", WAV).json()["id"]
    mid = rig.put("/api/media/a.png", PNG, ctype="image/png").json()["id"]
    responses = [rig.get("/api/sounds"), rig.get("/api/media"), rig.patch("/api/sounds/" + sid, {"name": "n"}),
                 rig.get("/api/sounds/%s/file" % sid), rig.get("/api/media/" + mid), rig.get("/api/media/zzzz"),
                 rig.put("/api/sounds/a.exe", WAV), rig.put("/api/sounds/a.mp3", WAV), rig.patch("/api/sounds/default", {"name": "x"})]
    for r in responses:
        blob = r.body + str(r.headers).encode()
        assert str(rig.tmp).encode() not in blob and b"default_alarm" not in blob and b'"ext"' not in blob


# ---------------------------------------------------------------- PATCH

def test_patch_validation(rig):
    sid = rig.put("/api/sounds/a.wav", WAV).json()["id"]
    path = "/api/sounds/" + sid
    for body in ({"name": 5}, {"name": ""}, {"name": "   "}, {"name": "‮\x00"}, {"name": None}, {"name": ["x"]},
                 {"name": "x" * 101}, {"name": "ok", "ext": ".mp3"}, {}, {"id": "other", "name": "ok"}):
        assert rig.patch(path, body).status == 422, body
    assert rig.patch(path, [1]).status == 400
    assert rig.request("PATCH", path, body=b"not json", ctype="application/json").status == 400
    assert rig.patch(path, {"name": "x" * 100}).json()["name"] == "x" * 100
    assert rig.patch(path, {"name": "  a \t\r\n b‮  "}).json()["name"] == "a b"
    assert rig.get("/api/sounds").json()[-1]["name"] == "a b"
    assert rig.patch("/api/sounds/" + "f" * 32, {"name": "x"}).status == 404


def test_delete_of_unknown_is_404_and_of_a_referenced_sound_is_a_plain_204(rig):
    assert rig.delete("/api/sounds/" + "f" * 32).status == 404
    sid = rig.put("/api/sounds/a.wav", WAV).json()["id"]
    r = rig.delete("/api/sounds/" + sid)           # whether an alarm references it is not checked here
    assert r.status == 204 and r.body == b""
    assert rig.delete("/api/sounds/" + sid).status == 404


# ---------------------------------------------------------------- media

def test_image_upload_validates_magic_and_size(rig):
    r = rig.put("/api/media/pic.png", PNG, ctype="image/png")
    assert r.status == 201 and r.json() == {"id": r.json()["id"], "name": "pic", "size": len(PNG), "type": "image/png"}
    assert rig.put("/api/media/pic.jpg", PNG, ctype="image/jpeg").status == 422        # png bytes named .jpg
    assert rig.put("/api/media/pic.png", JPG, ctype="image/png").status == 422
    assert rig.put("/api/media/pic.gif", PNG, ctype="image/png").status == 422
    assert rig.put("/api/media/pic.jpg", JPG, ctype="image/jpeg").json()["type"] == "image/jpeg"
    assert rig.put("/api/media/pic.JPEG", JPG, ctype="IMAGE/JPEG; q=1").status == 201
    assert rig.put("/api/media/pic.webp", WEBP, ctype="image/webp").json()["type"] == "image/webp"
    big = raw_exchange(rig.port, rig.head(6 * 1024 * 1024, "/api/media/big.png", "image/png"))   # 6 MB, never sent
    assert status_of(big) == 413
    assert [m["type"] for m in rig.get("/api/media").json()] == ["image/png", "image/jpeg", "image/jpeg", "image/webp"]


def test_media_listing_and_serving_headers(rig):
    mid = rig.put("/api/media/pic.png", PNG, ctype="image/png").json()["id"]
    assert rig.get("/api/media").json() == [{"id": mid, "name": "pic", "size": len(PNG), "type": "image/png"}]
    f = rig.get("/api/media/" + mid)
    assert f.status == 200 and f.body == PNG and f.headers["Content-Type"] == "image/png"
    assert f.headers["X-Content-Type-Options"] == "nosniff"
    assert f.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert f.headers["Content-Disposition"] == "inline"
    assert rig.get("/api/media/" + mid, headers={"Range": "bytes=0-3"}).status == 206
    assert rig.delete("/api/media/" + mid).status == 204
    assert rig.get("/api/media/" + mid).status == 404 and rig.get("/api/media").json() == []


def test_there_is_no_directory_listing_and_no_media_patch(rig):
    assert rig.get("/api/media/").status in (404, 405)
    assert rig.get("/api/sounds/").status in (404, 405)
    assert rig.get("/api/sounds/file").status == 405          # that path is the upload route's {filename}
    assert rig.request("PATCH", "/api/media/" + "a" * 32, body={"name": "x"}).status == 405


def test_media_requires_auth_and_serves_with_a_session_cookie(rig):
    mid = rig.put("/api/media/pic.png", PNG, ctype="image/png").json()["id"]
    assert rig.get("/api/media/" + mid, auth=False).status == 401
    login = rig.request("POST", "/api/login", body={"password": PW}, auth=False)
    cookie = login.headers["Set-Cookie"].split(";")[0]
    # what an <img src> sends: only the session cookie (and a same-origin Referer), no custom headers
    r = rig.get("/api/media/" + mid, auth=False, headers={"Cookie": cookie, "Accept": "image/*", "Referer": "http://x/"})
    assert r.status == 200 and r.body == PNG and r.headers["Content-Type"] == "image/png"
    sid = rig.put("/api/sounds/a.wav", WAV).json()["id"]
    assert rig.get("/api/sounds/%s/file" % sid, auth=False, headers={"Cookie": cookie}).body == WAV  # <audio src>


def test_every_upload_route_requires_auth(rig):
    routes = rig.router.routes
    assert len(routes) == 9
    for method, pattern, auth, max_body in routes:
        assert auth, (method, pattern)
        path = pattern.replace("{id}", "default").replace("{filename}", "a.wav")
        r = rig.request(method, path, body=b"x" if method in ("PUT", "PATCH") else None, auth=False,
                        ctype="audio/wav" if method == "PUT" else None)
        assert r.status == 401, (method, pattern, r.status)
    by_route = {(m, p): mb for m, p, _, mb in routes}
    assert by_route[("PUT", "/api/sounds/{filename}")] == MAX_SOUND_BYTES
    assert by_route[("PUT", "/api/media/{filename}")] == MAX_IMAGE_BYTES
    assert by_route[("PATCH", "/api/sounds/{id}")] <= 64 * 1024


def test_a_cross_origin_upload_is_refused(rig):
    r = rig.put("/api/sounds/a.wav", WAV, auth=False, headers={"Origin": "http://evil.example"})
    assert r.status == 401
    login = rig.request("POST", "/api/login", body={"password": PW}, auth=False)
    cookie = login.headers["Set-Cookie"].split(";")[0]
    r = rig.put("/api/sounds/a.wav", WAV, auth=False, headers={"Origin": "http://evil.example", "Cookie": cookie})
    assert r.status == 403 and r.code() == "bad_origin"
    assert rig.store_files(rig.sounds_dir) in ([], ["index.json"])


def test_uploads_do_not_touch_the_player_or_kodi():
    src = Path(uploads_module.__file__).read_text(encoding="utf-8")
    import resources.lib.media as media_module
    assert "xbmc" not in src and "xbmc" not in Path(media_module.__file__).read_text(encoding="utf-8")


def test_register_twice_is_an_error():
    router = Router()
    register_upload_routes(router, Sounds("/nonexistent-x", BUNDLED), Media("/nonexistent-x"))
    with pytest.raises(ValueError):
        register_upload_routes(router, Sounds("/nonexistent-x", BUNDLED), Media("/nonexistent-x"))


# ---------------------------------------------------------------- short reads over a real socket

def dribble(rig, path, ctype, data, cuts, pause=0.05, ones=0):
    """Send the request head, then the body in segments split at `cuts` with pauses; the first `ones` bytes one by one."""
    s = socket.create_connection(("127.0.0.1", rig.port), timeout=5)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.sendall(rig.head(len(data), path, ctype))
    time.sleep(pause)
    pieces, last = [], 0
    for cut in [*range(1, ones + 1), *cuts]:
        if cut > last:
            pieces.append(data[last:cut])
            last = cut
    pieces.append(data[last:])
    for piece in pieces:
        if piece:
            s.sendall(piece)
            time.sleep(pause if len(piece) > 1 else 0.003)
    out = b""
    while b"\r\n\r\n" not in out:
        out += s.recv(4096)
    s.close()
    return status_of(out)


@pytest.mark.parametrize("cuts,ones", [([5], 0), ([3], 0), ([11], 0), ([16], 0), ([20, 30], 0), ([], 64), ([7], 64)])
def test_a_body_arriving_in_tiny_segments_is_stored_exactly(rig, cuts, ones):
    cases = [("/api/sounds/slow.wav", "audio/wav", WAV + bytes(range(250)) * 3, rig.sounds_dir, ".wav"),
             ("/api/media/slow.png", "image/png", blobs.png(32, 32, size=900), rig.media_dir, ".png")]
    for path, ctype, data, directory, ext in cases:
        before = set(os.listdir(directory)) if os.path.isdir(directory) else set()
        assert dribble(rig, path, ctype, data, cuts, ones=ones) == 201, (path, cuts, ones)
        (name,) = [e for e in set(os.listdir(directory)) - before if e.endswith(ext)]
        assert Path(directory, name).read_bytes() == data


def test_headers_alone_then_a_few_bytes_then_the_rest(rig):
    data = WAV + b"\0" * 300
    s = socket.create_connection(("127.0.0.1", rig.port), timeout=5)
    s.sendall(rig.head(len(data)))
    time.sleep(0.3)
    s.sendall(data[:5])
    time.sleep(0.3)
    s.sendall(data[5:])
    assert status_of(s.recv(4096)) == 201
    s.close()


# ---------------------------------------------------------------- validation codes over HTTP

def test_header_validation_errors_are_422_with_their_codes(rig):
    big = rig.put("/api/media/big.png", blobs.png(20000, 20000), ctype="image/png")
    assert big.status == 422 and big.code() == "too_many_pixels"
    assert rig.put("/api/media/a.png", blobs.png(4000, 4000), ctype="image/png").status == 201
    assert rig.put("/api/media/a.png", blobs.png(4096, 4000), ctype="image/png").code() == "too_many_pixels"
    assert rig.put("/api/media/a.png", blobs.png(0, 4), ctype="image/png").code() == "bad_image"
    assert rig.put("/api/media/a.png", blobs.png(4097, 10), ctype="image/png").code() == "too_many_pixels"
    bad = rig.put("/api/media/a.png", PNG[:4] + b"\0" * 96, ctype="image/png")
    assert bad.status == 422 and bad.code() == "bad_image"
    tiny = rig.put("/api/media/a.png", PNG[:4], ctype="image/png")
    assert tiny.status == 422 and tiny.code() == "too_small"
    assert rig.put("/api/sounds/a.wav", blobs.wav(channels=0)).code() == "bad_audio"
    assert rig.put("/api/sounds/a.mp3", b"ID3").code() == "too_small"
    assert rig.put("/api/media/a.jpg", PNG, ctype="image/jpeg").code() == "bad_magic"
    assert len(rig.get("/api/media").json()) == 1
    animated = rig.put("/api/media/a.webp", blobs.webp_vp8x(10, 10, flags=0x02), ctype="image/webp")
    assert animated.status == 422 and animated.code() == "bad_image" and "animated WebP" in animated.message()
    big_meta = b"\xff\xd8" + (b"\xff\xe1" + (0xFFFF).to_bytes(2, "big") + b"x" * 0xFFFD) * 5 + blobs.jpeg()[2:]
    r = rig.put("/api/media/a.jpg", big_meta, ctype="image/jpeg")
    assert r.status == 422 and r.code() == "bad_image" and "re-export without embedded metadata" in r.message()
    for r in (big, bad, tiny):
        assert str(rig.tmp).encode() not in r.body


def test_a_media_upload_cut_off_mid_body_leaves_nothing_and_the_server_keeps_serving(rig):
    done = threading.Event()
    real = rig.media.save

    def spy(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        finally:
            done.set()

    rig.media.save = spy
    data = blobs.png(10, 10, size=5000)
    s = socket.create_connection(("127.0.0.1", rig.port), timeout=5)
    s.sendall(rig.head(len(data), "/api/media/a.png", "image/png") + data[:1500])
    time.sleep(0.1)
    s.close()
    assert done.wait(3), "the handler never finished"
    assert [e for e in rig.store_files(rig.media_dir) if e != "index.json"] == []     # no .part either
    assert rig.get("/api/media").json() == []
    rig.media.save = real
    assert rig.put("/api/media/ok.png", PNG, ctype="image/png").status == 201


# ---------------------------------------------------------------- 507 when the device is full (final review R2)

import errno  # noqa: E402


def enospc(*args, **kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


@pytest.mark.parametrize("code", [errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)])
def test_a_full_disk_during_a_sound_upload_is_507_storage_full(rig, monkeypatch, code):
    def failing_fsync(fd):
        raise OSError(code, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", failing_fsync)                 # the write of the temp file fails at the flush
        r = rig.put("/api/sounds/full.wav", WAV)
    assert r.status == 507 and r.json()["error"] == {"code": "storage_full",
                                                      "message": "The storage of this device is full"}
    assert [e for e in rig.store_files(rig.sounds_dir) if e != "index.json"] == []     # nothing is left behind
    assert rig.put("/api/sounds/ok.wav", WAV).status == 201                           # the server carries on


def test_a_full_disk_during_an_image_upload_is_507(rig, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", lambda fd: enospc())
        r = rig.put("/api/media/full.png", PNG, ctype="image/png")
    assert r.status == 507 and r.json()["error"]["code"] == "storage_full"


def test_a_full_disk_while_renaming_or_deleting_a_sound_is_507(rig):
    sound = rig.put("/api/sounds/a.wav", WAV).json()
    rig.sounds.rename = enospc
    r = rig.patch("/api/sounds/" + sound["id"], {"name": "new"})
    assert r.status == 507 and r.json()["error"]["code"] == "storage_full"
    rig.sounds.delete = enospc
    r = rig.delete("/api/sounds/" + sound["id"])
    assert r.status == 507 and r.json()["error"]["code"] == "storage_full"


def test_the_507_message_is_fixed_and_leaks_no_path(rig):
    rig.sounds.save = lambda *a, **k: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device", "/storage/x.part"))
    r = rig.put("/api/sounds/a.wav", WAV)
    assert r.status == 507 and "/storage" not in r.text and "Errno" not in r.text


def test_other_write_errors_stay_a_generic_500(rig):
    rig.sounds.save = lambda *a, **k: (_ for _ in ()).throw(OSError(errno.EIO, "Input/output error"))
    r = rig.put("/api/sounds/a.wav", WAV)
    assert r.status == 500 and r.json()["error"]["code"] == "internal"
