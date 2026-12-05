"""aod.calendar view and feeds: validation, normalisation, palette and the v1 -> v2 migration."""
from __future__ import annotations

import copy
import json

import pytest

from resources.lib import config as config_mod
from resources.lib.config import (
    DEFAULT_CONFIG, FEED_PALETTE, MAX_FEEDS, RESERVED_COLOR, ConfigError, ConfigStore, migrate,
    next_palette_color, normalize_feed_url, read_config, validate)


def feed(**over):
    base = {"name": "Work", "url": "https://calendar.example.com/ical/work.ics"}
    base.update(over)
    return base


def cfg_with_feeds(*feeds, **calendar):
    """The default config with these feeds (and any other aod.calendar keys, e.g. view=...) set."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["aod"]["calendar"]["feeds"] = list(feeds)
    cfg["aod"]["calendar"].update(calendar)
    return cfg


def feeds_of(cfg):
    return validate(cfg)["aod"]["calendar"]["feeds"]


def error_of(cfg):
    with pytest.raises(ConfigError) as exc:
        validate(cfg)
    return str(exc.value)


# --- defaults and view -------------------------------------------------------------------

def test_defaults_have_day_view_and_no_feeds():
    cal = validate({})["aod"]["calendar"]
    assert cal["view"] == "day" and cal["feeds"] == []
    # the pre-existing keys are untouched
    assert (cal["first_day"], cal["week_numbers"], cal["mark_alarm_days"], cal["time_format"]) == ("mon", False, True, "24h")


@pytest.mark.parametrize("value", ["day", "week", "month"])
def test_view_accepts_day_week_and_month(value):
    assert validate(cfg_with_feeds(view=value))["aod"]["calendar"]["view"] == value


@pytest.mark.parametrize("value", ["year", "", None, 1, True])
def test_view_rejects_anything_else(value):
    assert error_of(cfg_with_feeds(view=value)).startswith("aod.calendar.view:")


# --- a feed: defaults, ids, normalisation ----------------------------------------------------

def test_feed_gets_server_side_defaults():
    [f] = feeds_of(cfg_with_feeds(feed()))
    assert f["enabled"] is True and f["poll_minutes"] == 30
    assert f["color"] == FEED_PALETTE[0]
    assert f["id"] and len(f["id"]) <= 64
    assert set(f) == {"id", "name", "url", "color", "enabled", "poll_minutes"}


def test_missing_ids_are_generated_and_distinct():
    a, b = feeds_of(cfg_with_feeds(feed(), feed(name="Home")))
    assert a["id"] != b["id"]


def test_client_ids_are_kept_and_validated():
    [f] = feeds_of(cfg_with_feeds(feed(id="work_1-A")))
    assert f["id"] == "work_1-A"
    for bad in ("a/b", "x" * 65, "has space", 7, ["a"]):
        assert error_of(cfg_with_feeds(feed(id=bad))).startswith("aod.calendar.feeds[0].id:")


def test_duplicate_ids_are_rejected_with_the_path_of_the_second():
    msg = error_of(cfg_with_feeds(feed(id="same"), feed(id="same", name="B")))
    assert msg.startswith("aod.calendar.feeds[1].id:")


def test_unknown_feed_keys_are_dropped():
    [f] = feeds_of(cfg_with_feeds(feed(junk=1)))
    assert "junk" not in f


def test_validation_is_idempotent_once_ids_exist():
    first = validate(cfg_with_feeds(feed(), feed(name="Two")))
    assert validate(first) == first


# --- name ----------------------------------------------------------------------------------------

def test_name_is_trimmed_and_limited():
    assert feeds_of(cfg_with_feeds(feed(name="  Work  ")))[0]["name"] == "Work"
    assert feeds_of(cfg_with_feeds(feed(name="x" * 60)))[0]["name"] == "x" * 60
    assert error_of(cfg_with_feeds(feed(name="x" * 61))).startswith("aod.calendar.feeds[0].name:")


@pytest.mark.parametrize("name", ["", "   ", 5, None, ["a"]])
def test_name_must_be_a_non_empty_string(name):
    assert error_of(cfg_with_feeds(feed(name=name))).startswith("aod.calendar.feeds[0].name:")


def test_name_and_url_are_required():
    assert error_of(cfg_with_feeds({"url": "https://a.example/x.ics"})) == "aod.calendar.feeds[0].name: is required"
    assert error_of(cfg_with_feeds({"name": "x"})) == "aod.calendar.feeds[0].url: is required"


# --- url -------------------------------------------------------------------------------------------

def test_webcal_is_normalised_to_https_and_keeps_the_rest():
    url = "webcal://cal.example.com:8443/p/a%40b/private-TOKEN/basic.ics?x=1#frag"
    assert feeds_of(cfg_with_feeds(feed(url=url)))[0]["url"] == \
        "https://cal.example.com:8443/p/a%40b/private-TOKEN/basic.ics?x=1#frag"
    assert normalize_feed_url("WEBCAL://Host/x.ics") == "https://Host/x.ics"
    assert normalize_feed_url("HTTP://host/x.ics") == "http://host/x.ics"


@pytest.mark.parametrize("url", ["http://192.168.1.5:5232/cal.ics", "https://calendar.google.com/calendar/ical/a/basic.ics",
                                 "http://nas.local/cal.ics", "http://[fe80::1]/cal.ics"])
def test_http_https_and_lan_hosts_are_accepted(url):
    assert feeds_of(cfg_with_feeds(feed(url=url)))[0]["url"] == url


@pytest.mark.parametrize("url", ["ftp://x.example/a.ics", "file:///etc/passwd", "javascript:alert(1)", "//host/a.ics",
                                 "host.example/a.ics", "https:///nohost", "https://", "https://host:99999/a.ics",
                                 "https://host/a b.ics", "https://host/é.ics", "https://host/a\n.ics", "", "   ", 5,
                                 None])
def test_bad_urls_are_rejected(url):
    assert error_of(cfg_with_feeds(feed(url=url))).startswith("aod.calendar.feeds[0].url:")


def test_url_length_limit_is_2048():
    ok = "https://h.example/" + "a" * (2048 - len("https://h.example/"))
    assert len(feeds_of(cfg_with_feeds(feed(url=ok)))[0]["url"]) == 2048
    assert error_of(cfg_with_feeds(feed(url=ok + "a"))).startswith("aod.calendar.feeds[0].url:")


def test_a_validation_error_never_echoes_the_url():
    secret = "SECRET-TOKEN-123"
    msg = error_of(cfg_with_feeds(feed(url="ftp://h.example/%s.ics" % secret)))
    assert secret not in msg


# --- poll_minutes ------------------------------------------------------------------------------

@pytest.mark.parametrize("minutes", [15, 30, 1440, 60])
def test_poll_minutes_in_range(minutes):
    assert feeds_of(cfg_with_feeds(feed(poll_minutes=minutes)))[0]["poll_minutes"] == minutes


@pytest.mark.parametrize("minutes", [0, 1, 14, 1441, -15, "30", 30.0, True, None, [30]])
def test_poll_minutes_minimum_15_and_maximum_1440_are_enforced(minutes):
    assert error_of(cfg_with_feeds(feed(poll_minutes=minutes))).startswith("aod.calendar.feeds[0].poll_minutes:")


def test_error_path_names_the_feed_index():
    msg = error_of(cfg_with_feeds(feed(), feed(name="B", poll_minutes=5)))
    assert msg == "aod.calendar.feeds[1].poll_minutes: must be between 15 and 1440"


def test_enabled_must_be_a_boolean():
    assert feeds_of(cfg_with_feeds(feed(enabled=False)))[0]["enabled"] is False
    assert error_of(cfg_with_feeds(feed(enabled="yes"))).startswith("aod.calendar.feeds[0].enabled:")


# --- how many ---------------------------------------------------------------------------------------

def test_at_most_eight_feeds():
    eight = [feed(name="F%d" % i) for i in range(MAX_FEEDS)]
    assert len(feeds_of(cfg_with_feeds(*eight))) == 8
    msg = error_of(cfg_with_feeds(*eight, feed(name="ninth")))
    assert msg.startswith("aod.calendar.feeds:") and "8" in msg


def test_feeds_must_be_a_list_of_objects():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["aod"]["calendar"]["feeds"] = {"a": 1}
    assert error_of(cfg).startswith("aod.calendar.feeds:")
    assert error_of(cfg_with_feeds("nope")).startswith("aod.calendar.feeds[0]:")


# --- colors ------------------------------------------------------------------------------------------

def test_any_hex_color_is_accepted_and_uppercased():
    assert feeds_of(cfg_with_feeds(feed(color="#12abEF")))[0]["color"] == "#12ABEF"


@pytest.mark.parametrize("color", ["#FFB000", "#ffb000", "#FfB000"])
def test_the_alarm_marker_amber_is_reserved(color):
    msg = error_of(cfg_with_feeds(feed(color=color)))
    assert msg.startswith("aod.calendar.feeds[0].color:") and "reserved" in msg


@pytest.mark.parametrize("color", ["red", "#FFF", "FFB001", "#GGGGGG", 5])
def test_malformed_colors_are_rejected(color):
    assert error_of(cfg_with_feeds(feed(color=color))).startswith("aod.calendar.feeds[0].color:")


def test_a_near_amber_is_allowed():
    assert feeds_of(cfg_with_feeds(feed(color="#FFB001")))[0]["color"] == "#FFB001"


def test_duplicate_colors_are_allowed():
    a, b = feeds_of(cfg_with_feeds(feed(color="#112233"), feed(name="B", color="#112233")))
    assert a["color"] == b["color"] == "#112233"


def test_omitted_colors_take_the_next_unused_palette_colors_in_order():
    colors = [f["color"] for f in feeds_of(cfg_with_feeds(*[feed(name="F%d" % i) for i in range(8)]))]
    assert colors == list(FEED_PALETTE)


def test_omitted_color_skips_palette_colors_used_by_later_explicit_feeds():
    a, b = feeds_of(cfg_with_feeds(feed(), feed(name="B", color=FEED_PALETTE[0])))
    assert b["color"] == FEED_PALETTE[0] and a["color"] == FEED_PALETTE[1]


# --- palette ----------------------------------------------------------------------------------------

def _luminance(color):
    channels = []
    for i in (1, 3, 5):
        c = int(color[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def test_palette_has_eight_distinct_valid_colors_without_the_reserved_one():
    assert len(FEED_PALETTE) == len(set(FEED_PALETTE)) == 8
    assert RESERVED_COLOR not in FEED_PALETTE
    for color in FEED_PALETTE:
        assert len(color) == 7 and color == color.upper()
        validate(cfg_with_feeds(feed(color=color)))


def test_palette_colors_are_readable_on_black_and_keep_away_from_the_amber():
    for color in FEED_PALETTE:
        assert (_luminance(color) + 0.05) / 0.05 >= 4.5, color            # WCAG AA contrast against #000000
        assert sum(abs(int(color[i:i + 2], 16) - int(RESERVED_COLOR[i:i + 2], 16)) for i in (1, 3, 5)) > 120, color


def test_next_palette_color_is_the_first_unused_one():
    assert next_palette_color([]) == FEED_PALETTE[0]
    assert next_palette_color([FEED_PALETTE[0]]) == FEED_PALETTE[1]
    assert next_palette_color([FEED_PALETTE[1]]) == FEED_PALETTE[0]
    assert next_palette_color([c.lower() for c in FEED_PALETTE[:3]]) == FEED_PALETTE[3]
    assert next_palette_color(["#123456", None, 7]) == FEED_PALETTE[0]


def test_next_palette_color_spreads_evenly_when_all_are_used():
    assert next_palette_color(list(FEED_PALETTE)) == FEED_PALETTE[0]
    assert next_palette_color(list(FEED_PALETTE) + [FEED_PALETTE[0]]) == FEED_PALETTE[1]
    assert next_palette_color([FEED_PALETTE[0]] * 3 + list(FEED_PALETTE[1:])) == FEED_PALETTE[1]


# --- migration v1 -> v2 -------------------------------------------------------------------------------

def test_current_version_is_3():
    assert config_mod.CURRENT_VERSION == 3 and DEFAULT_CONFIG["version"] == 3


def test_migration_adds_view_and_feeds_and_keeps_existing_calendar_keys():
    old = {"version": 1, "alarms": [], "aod": {"calendar": {"first_day": "sun", "week_numbers": True}}}
    out = migrate(old)
    assert out["version"] == config_mod.CURRENT_VERSION
    assert out["aod"]["calendar"] == {"first_day": "sun", "week_numbers": True, "view": "day", "feeds": []}
    assert "view" not in old["aod"]["calendar"]                       # the input is untouched


def test_migration_keeps_values_that_are_already_there():
    old = {"version": 1, "aod": {"calendar": {"view": "month", "feeds": [feed()]}}}
    assert migrate(old)["aod"]["calendar"]["view"] == "month"
    assert len(migrate(old)["aod"]["calendar"]["feeds"]) == 1


@pytest.mark.parametrize("old", [{"version": 1}, {"version": 1, "aod": None}, {"version": 1, "aod": {"calendar": 5}},
                                 {"version": 0}])
def test_migration_tolerates_missing_or_odd_sections(old):
    assert migrate(old)["version"] == config_mod.CURRENT_VERSION


def test_a_stored_v1_file_loads_as_the_current_version_without_feeds(tmp_path):
    path = tmp_path / "config.json"
    v1 = copy.deepcopy(DEFAULT_CONFIG)
    v1["version"] = 1
    del v1["aod"]["calendar"]["view"], v1["aod"]["calendar"]["feeds"], v1["claude_bridge"]
    path.write_text(json.dumps(v1), encoding="utf-8")
    loaded = ConfigStore(str(path)).load()
    assert loaded["version"] == config_mod.CURRENT_VERSION
    assert loaded["aod"]["calendar"]["view"] == "day" and loaded["aod"]["calendar"]["feeds"] == []
    assert read_config(str(path)) == loaded


def test_store_update_round_trips_feeds_and_assigns_ids_once(tmp_path):
    store = ConfigStore(str(tmp_path / "config.json"))
    store.load()
    saved = store.update(lambda c: c["aod"]["calendar"]["feeds"].append(feed()))["aod"]["calendar"]["feeds"]
    on_disk = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["aod"]["calendar"]["feeds"]
    assert on_disk == saved and saved[0]["id"]
    assert read_config(str(tmp_path / "config.json"))["aod"]["calendar"]["feeds"] == saved


# --- aod.calendar.show_seconds ---------------------------------------------------------------

def test_calendar_show_seconds_defaults_true():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    del cfg["aod"]["calendar"]["show_seconds"]
    assert validate(cfg)["aod"]["calendar"]["show_seconds"] is True
    assert DEFAULT_CONFIG["aod"]["calendar"]["show_seconds"] is True


def test_calendar_show_seconds_accepts_false():
    assert validate(cfg_with_feeds(show_seconds=False))["aod"]["calendar"]["show_seconds"] is False


@pytest.mark.parametrize("bad", ["false", 0, 1, None])
def test_calendar_show_seconds_rejects_non_bool(bad):
    with pytest.raises(ConfigError):
        validate(cfg_with_feeds(show_seconds=bad))
