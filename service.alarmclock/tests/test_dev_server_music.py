"""tools/dev_server.py serves /api/music from an in-memory settings port (Task 24b)."""
from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_tool():
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        spec = importlib.util.spec_from_file_location("dev_server_under_test", ROOT / "tools" / "dev_server.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(ROOT / "tests"))


def test_the_dev_server_answers_the_music_routes(tmp_path):
    tool = load_tool()
    server, _, _ = tool.build(argparse.Namespace(seed=False, host="127.0.0.1", port=0, password="dev"), str(tmp_path))
    server.start()
    try:
        def call(method, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
            try:
                conn.request(method, "/api/music", body=None if body is None else json.dumps(body),
                             headers={"Authorization": "Bearer dev", "Content-Type": "application/json"})
                r = conn.getresponse()
                return r.status, json.loads(r.read())
            finally:
                conn.close()

        assert call("GET") == (200, {"aod_during_music": False, "music_show_now_playing": True,
                                     "music_show_cover_art": False})
        new = {"aod_during_music": True, "music_show_now_playing": False, "music_show_cover_art": True}
        assert call("PUT", new) == (200, new)
        assert call("GET") == (200, new)
    finally:
        server.stop()
