"""Config version 3: the top-level `claude_bridge` section, its migration, validation, preservation and secrecy."""
from __future__ import annotations

import copy
import json
import os

import pytest
import xbmc

from resources.lib import config as config_mod
from resources.lib.config import (
    DEFAULT_CONFIG, ConfigError, ConfigStore, migrate, normalize_bridge_token, normalize_bridge_url, read_config, validate,
    validate_claude_bridge,
)
from tests.helpers import make_alarm

TOKEN = "TOK-s3cret-0123456789abcdef"
URL = "http://192.168.1.20:8787"
POSIX = os.name != "nt"


def bridge(**over):
    section = {"enabled": True, "url": URL, "token": TOKEN, "poll_seconds": 5, "stale_after_seconds": 30}
    section.update(over)
    return section


def cfg_with(section=None):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["claude_bridge"] = section if section is not None else bridge()
    return cfg


@pytest.fixture
def lines(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append(msg))
    return seen


# --- defaults and the version -----------------------------------------------------------------------------

def test_the_current_version_is_3_and_the_section_is_off_by_default():
    assert config_mod.CURRENT_VERSION == 3 and DEFAULT_CONFIG["version"] == 3
    assert DEFAULT_CONFIG["claude_bridge"] == {"enabled": False, "url": "", "token": "", "poll_seconds": 5,
                                               "stale_after_seconds": 30}
    assert validate({})["claude_bridge"] == DEFAULT_CONFIG["claude_bridge"]


def test_the_section_is_a_top_level_key_and_not_part_of_aod():
    assert "claude_bridge" in DEFAULT_CONFIG and "claude_bridge" not in DEFAULT_CONFIG["aod"]
    out = validate(cfg_with())
    assert out["claude_bridge"] == bridge() and "claude_bridge" not in out["aod"]


def test_a_valid_section_round_trips_unchanged():
    assert validate(cfg_with()) == cfg_with()
    assert validate(validate(cfg_with())) == validate(cfg_with())


def test_unknown_keys_of_the_section_and_the_file_are_dropped():
    cfg = cfg_with(dict(bridge(), extra=1, nested={"a": 1}))
    cfg["top_level"] = 1
    assert validate(cfg)["claude_bridge"] == bridge()
    assert "top_level" not in validate(cfg)


def test_a_missing_key_falls_back_to_its_default():
    section = {"enabled": True, "url": URL, "token": TOKEN}
    assert validate(cfg_with(section))["claude_bridge"] == bridge()


def test_a_newer_version_is_still_rejected():
    with pytest.raises(ConfigError, match="newer version"):
        validate(dict(DEFAULT_CONFIG, version=config_mod.CURRENT_VERSION + 1))


# --- migration v2 -> v3 -----------------------------------------------------------------------------------

def test_the_v2_to_v3_migration_adds_the_disabled_section_and_keeps_the_rest():
    old = {"version": 2, "alarms": [{"id": "x"}], "extra": 1}
    out = migrate(old)
    assert out["version"] == 3 and out["claude_bridge"] == DEFAULT_CONFIG["claude_bridge"]
    assert out["alarms"] == [{"id": "x"}] and out["extra"] == 1
    assert "claude_bridge" not in old and old["version"] == 2                        # the input is untouched


def test_the_migration_gives_every_file_its_own_copy_of_the_defaults():
    first, second = migrate({"version": 2}), migrate({"version": 2})
    first["claude_bridge"]["url"] = "http://x"
    assert second["claude_bridge"]["url"] == "" and DEFAULT_CONFIG["claude_bridge"]["url"] == ""


def test_a_section_already_in_a_v2_file_is_kept_by_the_migration():
    assert migrate({"version": 2, "claude_bridge": bridge()})["claude_bridge"] == bridge()


@pytest.mark.parametrize("version", [None, 0, 1, 2])
def test_older_files_reach_version_3(version):
    old = {} if version is None else {"version": version}
    assert migrate(old)["version"] == 3 and validate(old)["claude_bridge"] == DEFAULT_CONFIG["claude_bridge"]


def test_a_stored_v2_file_is_written_back_as_v3_with_the_section_off(tmp_path):
    path = tmp_path / "config.json"
    v2 = copy.deepcopy(DEFAULT_CONFIG)
    v2["version"] = 2
    del v2["claude_bridge"]
    path.write_text(json.dumps(v2))
    store = ConfigStore(str(path))
    loaded = store.load()
    assert loaded["version"] == 3 and loaded["claude_bridge"] == DEFAULT_CONFIG["claude_bridge"]
    assert json.loads(path.read_text()) == loaded
    assert json.loads((tmp_path / "config.json.last_good").read_text()) == loaded
    assert store.last_error is None and not store.using_last_good


# --- URL --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,stored", [
    ("http://192.168.1.20:8787", "http://192.168.1.20:8787"),
    ("  http://192.168.1.20:8787  ", "http://192.168.1.20:8787"),
    ("HTTP://Agents.LAN:8787", "http://agents.lan:8787"),
    ("http://agents.lan:8787/", "http://agents.lan:8787"),
    ("https://bridge.example.com", "https://bridge.example.com"),
    ("http://bridge", "http://bridge"),
    ("http://[::1]:8787", "http://[::1]:8787"),
    ("http://[fd00::20]", "http://[fd00::20]"),
    ("http://nas_1.lan:80", "http://nas_1.lan:80"),        # an explicit default port stays: it is what the Host header carries
    ("", ""),
    ("   ", ""),
])
def test_valid_bridge_urls_are_stored_as_scheme_host_port(text, stored):
    assert normalize_bridge_url(text) == stored
    assert validate(cfg_with(bridge(url=text)))["claude_bridge"]["url"] == stored


@pytest.mark.parametrize("text", [
    "ftp://192.168.1.20/", "file:///etc/passwd", "ws://h:1", "javascript:alert(1)", "//h:1", "h:8787", "192.168.1.20:8787",
    "http:h", "http:/h", "http://", "http:///x",
    "http://user@h:1", "http://user:%s@h:1" % "hunter2", "http://h:1@evil", "http://good\\@evil",
    "http://h:1/v1/status", "http://h:1/x", "http://h:1//",
    "http://h:1?token=abc", "http://h:1/?x=1", "http://h:1#frag", "http://h:1/#frag",
    "http://h:0", "http://h:65536", "http://h:99999", "http://h:abc", "http://h:-1",
    "http://h name", "http://h\tx", "http://h\nx", "http://h\x00", "http://hé", "http://テスト",
    "http://-h", "http://h.", "http://h..x", "http://h!", "http://h%41", "http://h:1:2",
    "http://[::1", "http://[zz]", "http://[fe80::1%25eth0]", "http://[fe80::1%eth0]:1",
    "http://" + "a" * 64, "http://" + ".".join(["a" * 63] * 4 + ["a"]), "x" * 201,
])
def test_invalid_bridge_urls_are_refused(text):
    with pytest.raises(ValueError):
        normalize_bridge_url(text)
    with pytest.raises(ConfigError, match=r"^claude_bridge\.url: "):
        validate(cfg_with(bridge(url=text)))


@pytest.mark.parametrize("value", [None, 5, 1.5, True, [], {}])
def test_a_bridge_url_must_be_a_string(value):
    with pytest.raises(ConfigError, match=r"^claude_bridge\.url: must be a string"):
        validate(cfg_with(bridge(url=value)))


@pytest.mark.parametrize("text", ["http://user:hunter2@192.168.1.20:8787", "ftp://h:1/SECRETPATH?token=SECRETQ",
                                  "http://h:1/SECRETPATH", "http://h:1?token=SECRETQ", "http://h:1#SECRETF"])
def test_a_url_error_never_contains_the_url_or_its_secret_parts(text):
    with pytest.raises(ValueError) as direct:
        normalize_bridge_url(text)
    with pytest.raises(ConfigError) as wrapped:
        validate(cfg_with(bridge(url=text)))
    for exc in (direct.value, wrapped.value):
        for secret in ("hunter2", "SECRETPATH", "SECRETQ", "SECRETF", "192.168.1.20", "h:1"):
            assert secret not in str(exc)


def test_the_longest_url_is_accepted_and_one_more_is_not():
    host = ".".join(["a" * 63] * 3 + ["a"])                                  # labels of at most 63 characters, as a real name has
    assert len(host) + len("http://") == config_mod.MAX_BRIDGE_URL
    assert normalize_bridge_url("http://" + host) == "http://" + host
    with pytest.raises(ValueError, match="at most"):
        normalize_bridge_url("http://" + host + "b")


# --- token ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,stored", [
    (TOKEN, TOKEN), ("  " + TOKEN + "\n", TOKEN), ("a", "a"), ("", ""), ("   ", ""),
    ("!~" * 256, "!~" * 256),                                               # 512 printable ASCII characters
])
def test_valid_tokens_are_trimmed_and_kept_as_they_are(text, stored):
    assert normalize_bridge_token(text) == stored
    assert validate(cfg_with(bridge(token=text)))["claude_bridge"]["token"] == stored


@pytest.mark.parametrize("text", ["has space", "tab\tin", "new\nline", "café", "テ", "x" * 513, "\x00", "a\x7f"])
def test_invalid_tokens_are_refused_without_echoing_them(text):
    with pytest.raises(ValueError) as direct:
        normalize_bridge_token(text)
    with pytest.raises(ConfigError, match=r"^claude_bridge\.token: ") as wrapped:
        validate(cfg_with(bridge(token=text)))
    assert text.strip() not in str(direct.value) and text.strip() not in str(wrapped.value)


@pytest.mark.parametrize("value", [None, 5, True, ["x"], {}])
def test_a_token_must_be_a_string(value):
    with pytest.raises(ConfigError, match=r"^claude_bridge\.token: must be a string"):
        validate(cfg_with(bridge(token=value)))


# --- numbers, flags and the cross rule ----------------------------------------------------------------------

@pytest.mark.parametrize("poll,stale", [(2, 10), (2, 300), (60, 120), (60, 300), (5, 30), (5, 10), (30, 60)])
def test_the_limits_are_inclusive(poll, stale):
    out = validate_claude_bridge(bridge(poll_seconds=poll, stale_after_seconds=stale))
    assert (out["poll_seconds"], out["stale_after_seconds"]) == (poll, stale)


@pytest.mark.parametrize("key,value", [
    ("poll_seconds", 1), ("poll_seconds", 0), ("poll_seconds", -5), ("poll_seconds", 61), ("poll_seconds", "5"),
    ("poll_seconds", 5.0), ("poll_seconds", True), ("poll_seconds", None),
    ("stale_after_seconds", 9), ("stale_after_seconds", 301), ("stale_after_seconds", "30"), ("stale_after_seconds", 30.0),
    ("stale_after_seconds", False), ("enabled", "yes"), ("enabled", 1), ("enabled", None),
])
def test_out_of_range_or_mistyped_values_name_their_field(key, value):
    with pytest.raises(ConfigError, match=r"^claude_bridge\.%s: " % key):
        validate(cfg_with(bridge(**{key: value})))


def test_the_stale_window_must_be_at_least_twice_the_poll_interval():
    with pytest.raises(ConfigError, match=r"^claude_bridge\.stale_after_seconds: must be at least twice poll_seconds \(31\)"):
        validate(cfg_with(bridge(poll_seconds=31, stale_after_seconds=61)))
    assert validate(cfg_with(bridge(poll_seconds=31, stale_after_seconds=62)))["claude_bridge"]["poll_seconds"] == 31


@pytest.mark.parametrize("bad", [None, [], "x", 5])
def test_the_section_must_be_an_object(bad):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["claude_bridge"] = bad
    with pytest.raises(ConfigError, match=r"^claude_bridge: must be an object"):
        validate(cfg)


def test_an_enabled_section_without_url_or_token_is_valid_so_a_hand_edit_cannot_invalidate_the_alarms():
    out = validate(cfg_with(bridge(url="", token="")))
    assert out["claude_bridge"]["enabled"] is True and out["claude_bridge"]["url"] == "" and out["claude_bridge"]["token"] == ""


def test_validation_never_changes_its_input_or_the_defaults():
    section = bridge(url="  HTTP://H:1/  ")
    snapshot = copy.deepcopy(section)
    validate_claude_bridge(section)
    assert section == snapshot
    validate({})["claude_bridge"]["url"] = "http://x"
    assert DEFAULT_CONFIG["claude_bridge"]["url"] == ""


# --- the store: persistence, secrecy of the file, other writers ------------------------------------------------

def store_with_bridge(tmp_path, section=None):
    store = ConfigStore(str(tmp_path / "config.json"))
    store.load()
    store.update(lambda cfg: cfg.__setitem__("claude_bridge", section if section is not None else bridge()))
    return store


def test_the_section_is_saved_and_reloaded_with_the_token_as_plain_text_like_other_secrets(tmp_path):
    store = store_with_bridge(tmp_path)
    on_disk = json.loads((tmp_path / "config.json").read_text())
    assert on_disk["claude_bridge"] == bridge() and on_disk["version"] == 3
    again = ConfigStore(str(tmp_path / "config.json"))
    assert again.load()["claude_bridge"] == bridge() == store.get()["claude_bridge"]
    assert read_config(str(tmp_path / "config.json"))["claude_bridge"] == bridge()


@pytest.mark.skipif(not POSIX, reason="POSIX file modes")
def test_config_and_last_good_are_owner_only_files(tmp_path):
    store_with_bridge(tmp_path)
    for name in ("config.json", "config.json.last_good"):
        assert os.stat(str(tmp_path / name)).st_mode & 0o777 == 0o600


@pytest.mark.skipif(not POSIX, reason="POSIX file modes")
def test_the_backup_of_a_corrupt_file_is_owner_only_too(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"claude_bridge": {"token": "%s"} not json' % TOKEN)
    corrupt = tmp_path / "config.json.corrupt"
    corrupt.write_text("older")
    os.chmod(str(corrupt), 0o644)                                 # an old backup with loose rights is tightened as well
    store = ConfigStore(str(path))
    store.load()
    store.update(lambda cfg: cfg["alarms"].append(make_alarm()))
    assert TOKEN in corrupt.read_text() and os.stat(str(corrupt)).st_mode & 0o777 == 0o600


def test_last_good_keeps_the_section_and_runs_the_service_when_the_main_file_breaks(tmp_path):
    store_with_bridge(tmp_path)
    (tmp_path / "config.json").write_text("{broken")
    fresh = ConfigStore(str(tmp_path / "config.json"))
    got = fresh.load()
    assert fresh.using_last_good and got["claude_bridge"] == bridge()


def test_a_hand_edit_of_the_section_is_picked_up_and_a_bad_one_keeps_the_last_good(tmp_path):
    store = store_with_bridge(tmp_path)
    path = tmp_path / "config.json"
    cfg = store.get()
    cfg["claude_bridge"]["poll_seconds"] = 7
    path.write_text(json.dumps(cfg))
    st = os.stat(str(path))
    os.utime(str(path), ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 10))
    assert store.reload_if_changed() is True and store.get()["claude_bridge"]["poll_seconds"] == 7
    cfg["claude_bridge"]["url"] = "ftp://nope"
    path.write_text(json.dumps(cfg))
    os.utime(str(path), ns=(st.st_atime_ns, st.st_mtime_ns + 2 * 10 ** 10))
    assert store.reload_if_changed() is False
    assert store.get()["claude_bridge"]["poll_seconds"] == 7 and store.get()["claude_bridge"]["token"] == TOKEN


def test_other_writers_of_the_config_leave_the_section_alone(tmp_path):
    store = store_with_bridge(tmp_path)
    store.update(lambda cfg: cfg["alarms"].append(make_alarm()))
    store.update(lambda cfg: cfg["alarms"].clear())
    store.update(lambda cfg: cfg.__setitem__("playback", dict(cfg["playback"], grace_minutes=9)))
    store.update(lambda cfg: cfg["aod"].__setitem__("mode", "analog"))
    store.update(lambda cfg: cfg["aod"]["calendar"]["feeds"].append({"name": "Work", "url": "https://c.example/a.ics"}))
    assert store.get()["claude_bridge"] == bridge()
    assert json.loads((tmp_path / "config.json").read_text())["claude_bridge"] == bridge()


def test_config_errors_and_log_lines_never_contain_the_token(tmp_path, lines):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg_with(bridge(poll_seconds=500))))             # invalid, and it holds a token
    store = ConfigStore(str(path))
    store.load()
    assert store.last_error and "claude_bridge.poll_seconds" in store.last_error and TOKEN not in store.last_error
    assert lines and not any(TOKEN in line for line in lines)                  # something was logged, none of it the token
    store.update(lambda cfg: cfg.__setitem__("claude_bridge", bridge()))
    path.write_text(json.dumps(dict(cfg_with(), alarms="x")))                   # a hand edit that breaks a good file
    st = os.stat(str(path))
    os.utime(str(path), ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 10))
    assert store.reload_if_changed() is False and store.last_error
    assert TOKEN not in store.last_error and not any(TOKEN in line for line in lines)
