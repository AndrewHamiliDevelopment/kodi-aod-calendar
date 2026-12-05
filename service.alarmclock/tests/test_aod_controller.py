"""AodController: pure tick decisions for the AOD window."""
from __future__ import annotations

import copy
from datetime import timedelta

import pytest

from resources.lib import config
from resources.lib.aod import policy
from resources.lib.aod.controller import AodController, TickResult, view_textures
from tests.helpers import T


class Clock:
    def __init__(self, value=T(2026, 11, 16, 6, 0, 0)):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value = self.value + timedelta(seconds=seconds)


class Ports:
    """Recording fakes: the controller may call ONLY is_playing and read_ringing."""

    def __init__(self, playing=False, ringing=False, cfg=None):
        self.playing = playing
        self.ringing = ringing
        self.cfg = cfg if cfg is not None else copy.deepcopy(config.DEFAULT_CONFIG)
        self.calls = []
        self.clock = Clock()
        self.config_error = None

    def is_playing(self):
        self.calls.append("is_playing")
        return self.playing

    def read_ringing(self):
        self.calls.append("read_ringing")
        return {"alarm_id": "a1"} if self.ringing else None

    def read_config(self):
        self.calls.append("read_config")
        if self.config_error is not None:
            raise self.config_error
        return copy.deepcopy(self.cfg)

    def controller(self, auto_opened=False):
        return AodController(auto_opened=auto_opened, is_playing=self.is_playing,
                             read_ringing=self.read_ringing, read_config=self.read_config,
                             now=self.clock)


def test_tick_result_is_frozen():
    r = TickResult(False, None, False, False)
    with pytest.raises(Exception):
        r.close = True  # type: ignore[misc]


def test_auto_opened_closes_when_playback_starts():
    p = Ports(playing=False)
    c = p.controller(auto_opened=True)
    assert c.tick().close is False
    p.playing = True
    assert c.tick().close is True


def test_manually_opened_never_closes_on_playback():
    p = Ports(playing=True)
    assert p.controller(auto_opened=False).tick().close is False


def test_yield_disabled_never_closes():
    p = Ports(playing=True)
    p.cfg["playback"]["yield_aod_to_playback"] = False
    assert p.controller(auto_opened=True).tick().close is False


def test_never_closes_while_ringing():
    p = Ports(playing=True, ringing=True)
    assert p.controller(auto_opened=True).tick().close is False


def test_reset_screensaver_first_tick_then_every_20_seconds():
    p = Ports()
    c = p.controller()
    assert c.tick().reset_screensaver is True
    p.clock.advance(1)
    assert c.tick().reset_screensaver is False
    p.clock.advance(18)  # 19 s since the last True
    assert c.tick().reset_screensaver is False
    p.clock.advance(1)  # 20 s
    assert c.tick().reset_screensaver is True
    p.clock.advance(5)
    assert c.tick().reset_screensaver is False


def test_reset_screensaver_never_while_playing_without_ringing():
    p = Ports(playing=True)
    c = p.controller()
    for _ in range(3):
        assert c.tick().reset_screensaver is False
        p.clock.advance(30)


def test_reset_screensaver_true_again_while_ringing():
    p = Ports(playing=True)
    c = p.controller()
    assert c.tick().reset_screensaver is False
    p.ringing = True
    p.clock.advance(1)
    r = c.tick()
    assert r.reset_screensaver is True
    assert r.ringing is True


def test_reset_screensaver_survives_a_clock_step_back():
    p = Ports()
    c = p.controller()
    assert c.tick().reset_screensaver is True
    p.clock.advance(-3600)
    assert c.tick().reset_screensaver is True


def test_offset_only_when_the_minute_changes():
    p = Ports()
    c = p.controller()
    first = c.tick()
    assert first.offset == policy.burn_in_offset(6 * 60)
    p.clock.advance(30)
    assert c.tick().offset is None
    p.clock.advance(30)  # 06:01:00
    assert c.tick().offset == policy.burn_in_offset(6 * 60 + 1)
    p.clock.advance(1)
    assert c.tick().offset is None


def test_offset_none_when_burn_in_is_off_from_the_start():
    p = Ports()
    p.cfg["aod"]["common"]["burn_in_shift"] = False
    c = p.controller()
    assert c.tick().offset is None
    p.clock.advance(60)
    assert c.tick().offset is None


def test_burn_in_switched_off_returns_to_origin_once():
    p = Ports()
    c = p.controller()
    assert c.tick().offset is not None
    p.cfg["aod"]["common"]["burn_in_shift"] = False
    c.reload()
    assert c.tick().offset == (0, 0)
    p.clock.advance(60)
    assert c.tick().offset is None


def test_burn_in_switched_back_on_shifts_again():
    p = Ports()
    c = p.controller()
    c.tick()
    p.cfg["aod"]["common"]["burn_in_shift"] = False
    c.reload()
    c.tick()
    p.cfg["aod"]["common"]["burn_in_shift"] = True
    c.reload()
    assert c.tick().offset == policy.burn_in_offset(6 * 60)


def test_current_offset_tracks_the_last_returned_offset():
    p = Ports()
    c = p.controller()
    assert c.current_offset() == (0, 0)
    first = c.tick().offset
    assert c.current_offset() == first
    p.clock.advance(1)
    assert c.tick().offset is None
    assert c.current_offset() == first
    p.cfg["aod"]["common"]["burn_in_shift"] = False
    c.reload()
    assert c.tick().offset == (0, 0)
    assert c.current_offset() == (0, 0)


def test_config_is_cached_until_reload():
    p = Ports()
    c = p.controller()
    c.tick()
    c.tick()
    assert p.calls.count("read_config") == 1
    c.reload()
    assert p.calls.count("read_config") == 2


def test_reload_picks_up_new_dim_and_background():
    p = Ports()
    c = p.controller()
    assert {k: c.view()[k] for k in ("background", "dim_level")} == {
        "background": {"type": "solid", "value": "#000000"}, "dim_level": 0.6}
    p.cfg["aod"]["common"]["dim_level"] = 0.25
    p.cfg["aod"]["common"]["background"] = {"type": "solid", "value": "#112233"}
    c.reload()
    assert {k: c.view()[k] for k in ("background", "dim_level")} == {
        "background": {"type": "solid", "value": "#112233"}, "dim_level": 0.25}


def test_reload_survives_a_failing_read_and_keeps_the_previous_config():
    p = Ports()
    p.cfg["aod"]["common"]["dim_level"] = 0.3
    c = p.controller()
    p.config_error = RuntimeError("disk gone")
    c.reload()  # must not raise
    assert c.view()["dim_level"] == 0.3
    c.tick()


def test_failing_first_read_falls_back_to_defaults():
    p = Ports()
    p.config_error = RuntimeError("disk gone")
    c = p.controller()
    assert c.view()["dim_level"] == config.DEFAULT_CONFIG["aod"]["common"]["dim_level"]
    assert c.tick().close is False


def test_malformed_config_dict_does_not_crash():
    p = Ports(cfg={"aod": "nope", "playback": None})
    c = p.controller(auto_opened=True)
    p.playing = True
    assert c.tick().close is True  # yield_aod_to_playback falls back to its default (True)
    assert c.view()["dim_level"] == 0.6


def test_view_shape():
    v = Ports().controller().view()
    assert set(v) == {"background", "dim_level", "mode", "analog", "calendar", "alarms", "digital", "custom",
                      "show_next_alarm"}
    assert isinstance(v["dim_level"], float)
    assert set(v["background"]) == {"type", "value"}


def test_view_carries_the_mode_and_the_analog_section():
    v = Ports().controller().view()
    assert v["mode"] == "digital"
    assert v["analog"] == config.DEFAULT_CONFIG["aod"]["analog"]
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "analog"
    cfg["aod"]["analog"].update(face="bold", smooth_seconds=True)
    v = Ports(cfg=cfg).controller().view()
    assert v["mode"] == "analog"
    assert v["analog"]["face"] == "bold" and v["analog"]["smooth_seconds"] is True


def test_view_analog_survives_a_malformed_config():
    v = Ports(cfg={"aod": {"mode": None, "analog": {"face": None, "show_date": False}}}).controller().view()
    assert v["mode"] == "digital"
    assert v["analog"]["face"] == "classic" and v["analog"]["show_date"] is False


def test_view_analog_is_a_copy_not_the_live_config():
    c = Ports().controller()
    c.view()["analog"]["face"] = "bold"
    assert c.view()["analog"]["face"] == "classic"


def test_controller_calls_only_is_playing_and_read_ringing():
    p = Ports(playing=True, ringing=True)
    c = p.controller(auto_opened=True)
    c.tick()
    c.tick()
    assert set(p.calls) <= {"is_playing", "read_ringing", "read_config"}
    assert p.calls.count("is_playing") == 2 and p.calls.count("read_ringing") == 2


def test_ringing_flag_follows_the_ringing_property():
    p = Ports()
    c = p.controller()
    assert c.tick().ringing is False
    p.ringing = True
    assert c.tick().ringing is True


# --- view_textures: what the window feeds to setImage / setColorDiffuse ------------------

MEDIA = "/addon/resources/media"


def test_view_textures_solid_background_and_dim():
    t = view_textures({"background": {"type": "solid", "value": "#1A2B3C"}, "dim_level": 0.6}, MEDIA)
    assert t["background_image"].replace("\\", "/") == MEDIA + "/white.png"
    assert t["background_color"] == "FF1A2B3C"
    assert t["dim_image"].replace("\\", "/") == MEDIA + "/black.png"
    assert t["dim_color"] == "99000000"  # round(0.6 * 255) = 153 = 0x99


@pytest.mark.parametrize("level,expected", [(0.0, "00000000"), (1.0, "FF000000"), (0.5, "80000000")])
def test_view_textures_dim_levels(level, expected):
    t = view_textures({"background": {"type": "solid", "value": "#000000"}, "dim_level": level}, MEDIA)
    assert t["dim_color"] == expected


def test_view_textures_image_background_uses_resolver():
    view = {"background": {"type": "image", "value": "m1"}, "dim_level": 0.0}
    t = view_textures(view, MEDIA, resolve_media=lambda mid: "/data/media/" + mid + ".jpg")
    assert t["background_image"] == "/data/media/m1.jpg"
    assert t["background_color"] == "FFFFFFFF"


def test_view_textures_unresolvable_image_falls_back_to_black():
    view = {"background": {"type": "image", "value": "m1"}, "dim_level": 0.0}
    t = view_textures(view, MEDIA)
    assert t["background_image"].replace("\\", "/") == MEDIA + "/white.png"
    assert t["background_color"] == "FF000000"
    t = view_textures(view, MEDIA, resolve_media=lambda mid: None)
    assert t["background_color"] == "FF000000"


def test_view_carries_the_calendar_section_and_the_alarms():
    v = Ports().controller().view()
    assert v["calendar"] == config.DEFAULT_CONFIG["aod"]["calendar"]
    assert v["alarms"] == []
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "calendar"
    cfg["aod"]["calendar"].update(first_day="sun", week_numbers=True)
    cfg["alarms"] = [{"id": "a1", "enabled": True, "time": "06:30", "days": [1]}]
    v = Ports(cfg=cfg).controller().view()
    assert v["mode"] == "calendar"
    assert v["calendar"]["first_day"] == "sun" and v["calendar"]["week_numbers"] is True
    assert v["alarms"] == cfg["alarms"]


def test_view_calendar_and_alarms_survive_a_malformed_config():
    v = Ports(cfg={"aod": {"calendar": {"first_day": None, "week_numbers": True}}, "alarms": "oops"}).controller().view()
    assert v["calendar"]["first_day"] == "mon" and v["calendar"]["week_numbers"] is True
    assert v["alarms"] == []


def test_view_calendar_and_alarms_are_copies_not_the_live_config():
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["alarms"] = [{"id": "a1", "days": [1]}]
    c = Ports(cfg=cfg).controller()
    c.view()["calendar"]["first_day"] = "sat"
    c.view()["alarms"][0]["days"].append(2)
    assert c.view()["calendar"]["first_day"] == "mon"
    assert c.view()["alarms"][0]["days"] == [1]


def test_view_carries_the_digital_and_custom_sections_and_the_next_alarm_flag():
    v = Ports().controller().view()
    assert v["digital"] == config.DEFAULT_CONFIG["aod"]["digital"]
    assert v["custom"] == config.DEFAULT_CONFIG["aod"]["custom"]
    assert v["show_next_alarm"] is True
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["mode"] = "custom"
    cfg["aod"]["common"]["show_next_alarm"] = False
    cfg["aod"]["digital"].update(style="bold", size="s", show_seconds=True)
    cfg["aod"]["custom"].update(template="freeform", layers=[{"id": "t", "type": "text"}])
    v = Ports(cfg=cfg).controller().view()
    assert v["mode"] == "custom" and v["show_next_alarm"] is False
    assert (v["digital"]["style"], v["digital"]["size"], v["digital"]["show_seconds"]) == ("bold", "s", True)
    assert v["custom"]["template"] == "freeform" and v["custom"]["layers"] == [{"id": "t", "type": "text"}]


def test_view_digital_and_custom_survive_a_malformed_config():
    cfg = {"aod": {"digital": {"style": None, "size": "l"}, "custom": "oops", "common": {"show_next_alarm": None}}}
    v = Ports(cfg=cfg).controller().view()
    assert v["digital"]["style"] == config.DEFAULT_CONFIG["aod"]["digital"]["style"] and v["digital"]["size"] == "l"
    assert v["custom"] == config.DEFAULT_CONFIG["aod"]["custom"]
    assert v["show_next_alarm"] is True


def test_view_digital_and_custom_are_deep_copies_not_the_live_config():
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["custom"].update(template="freeform", params={"k": {"n": 1}}, layers=[{"id": "t", "w": [1]}])
    c = Ports(cfg=cfg).controller()
    view = c.view()
    view["digital"]["size"] = "s"
    view["custom"]["layers"][0]["id"] = "changed"
    view["custom"]["layers"].append({})
    view["custom"]["params"]["k"]["n"] = 2
    again = c.view()
    assert again["digital"]["size"] == config.DEFAULT_CONFIG["aod"]["digital"]["size"]
    assert again["custom"]["layers"] == [{"id": "t", "w": [1]}] and again["custom"]["params"] == {"k": {"n": 1}}
    assert config.DEFAULT_CONFIG["aod"]["custom"]["layers"] == [] and config.DEFAULT_CONFIG["aod"]["custom"]["params"] == {}


# --- preview override (Task 17) --------------------------------------------------------------------

def preview_controller(ports, preview):
    state = {"preview": preview}
    c = AodController(auto_opened=False, is_playing=ports.is_playing, read_ringing=ports.read_ringing,
                      read_config=ports.read_config, now=ports.clock, read_preview=lambda: state["preview"])
    return c, state


def test_a_preview_overrides_the_aod_config_until_cleared():
    p = Ports()
    c, state = preview_controller(p, {"mode": "analog", "common": {"dim_level": 0.2}})
    assert c.view()["mode"] == "analog" and c.view()["dim_level"] == 0.2
    state["preview"] = None
    c.reload()
    assert c.view()["mode"] == "digital" and c.view()["dim_level"] == 0.6


def test_a_preview_merges_sections_over_the_saved_config():
    p = Ports()
    p.cfg["aod"]["common"]["show_next_alarm"] = False
    c, _ = preview_controller(p, {"common": {"dim_level": 0.1}, "calendar": {"week_numbers": True}})
    view = c.view()
    assert view["dim_level"] == 0.1 and view["show_next_alarm"] is False      # untouched keys survive
    assert view["calendar"]["week_numbers"] is True
    assert view["mode"] == "digital"                                         # no mode in the preview


def test_the_preview_never_mutates_the_saved_config():
    p = Ports()
    c, _ = preview_controller(p, {"mode": "calendar"})
    c.view()
    assert p.cfg["aod"]["mode"] == "digital"


def test_a_preview_applies_to_the_first_load_and_on_reload():
    p = Ports()
    c, state = preview_controller(p, {"mode": "calendar"})
    assert c.view()["mode"] == "calendar"
    state["preview"] = {"mode": "analog"}
    assert c.view()["mode"] == "calendar"               # a view is only re-read on reload()
    c.reload()
    assert c.view()["mode"] == "analog"


@pytest.mark.parametrize("junk", ["text", 7, [1], {"mode": None}, {"common": "x"}, {"aod": 1}])
def test_a_junk_preview_cannot_break_the_view(junk):
    p = Ports()
    c, _ = preview_controller(p, junk)
    view = c.view()
    assert view["mode"] in ("digital", "analog", "calendar", "custom")
    assert view["dim_level"] == 0.6 or view["dim_level"] == 0.0 or isinstance(view["dim_level"], float)


def test_a_failing_preview_reader_is_ignored():
    p = Ports()

    def boom():
        raise RuntimeError("no window")

    c = AodController(auto_opened=False, is_playing=p.is_playing, read_ringing=p.read_ringing,
                      read_config=p.read_config, now=p.clock, read_preview=boom)
    assert c.view()["mode"] == "digital"


def test_a_failing_config_read_keeps_the_saved_config_not_the_preview():
    p = Ports()
    c, state = preview_controller(p, {"mode": "analog"})
    p.config_error = OSError("disk")
    c.reload()
    assert c.view()["mode"] == "analog"                 # still previewing
    state["preview"] = None
    c.reload()
    assert c.view()["mode"] == "digital"                # the saved config, not the old preview


def test_no_preview_reader_means_no_preview():
    p = Ports()
    assert p.controller().view()["mode"] == "digital"


# --- the alarm-opened window (auto_opened) -------------------------------------------------------------

def test_an_auto_opened_window_survives_ringing_and_yields_when_media_resumes():
    p = Ports()
    c = p.controller(auto_opened=True)
    p.ringing, p.playing = True, True                    # the alarm sound itself is playing
    assert c.tick().close is False
    p.ringing = False                                    # dismissed; nothing resumed yet
    p.playing = False
    assert c.tick().close is False
    p.playing = True                                     # the resumed media starts
    assert c.tick().close is True


def test_a_manually_opened_window_stays_after_dismiss_and_resume():
    p = Ports()
    c = p.controller(auto_opened=False)
    for ringing, playing in ((True, True), (False, False), (False, True)):
        p.ringing, p.playing = ringing, playing
        assert c.tick().close is False


# --- preview expiry (Task 22a) -----------------------------------------------------------------------

def counting_controller(ports, preview):
    state = {"preview": preview, "reads": 0}

    def read():
        state["reads"] += 1
        return state["preview"]

    c = AodController(auto_opened=False, is_playing=ports.is_playing, read_ringing=ports.read_ringing,
                      read_config=ports.read_config, now=ports.clock, read_preview=read)
    return c, state


def test_a_vanished_preview_is_reported_expired_until_a_reload_drops_it():
    p = Ports()
    c, state = counting_controller(p, {"mode": "analog"})
    assert c.view()["mode"] == "analog" and not c.preview_expired()
    state["preview"] = None                              # the published preview lapsed
    assert c.preview_expired() is True
    assert c.view()["mode"] == "analog"                  # nothing changes until the window reloads
    c.reload()
    assert c.view()["mode"] == "digital" and c.preview_expired() is False


def test_a_refreshed_preview_is_not_expired():
    p = Ports()
    c, state = counting_controller(p, {"mode": "analog"})
    state["preview"] = {"mode": "analog"}                # re-published with a later expiry
    assert c.preview_expired() is False


def test_no_preview_applied_means_no_read_when_checking_expiry():
    p = Ports()
    c, state = counting_controller(p, None)
    reads = state["reads"]
    assert c.preview_expired() is False and c.preview_expired() is False
    assert state["reads"] == reads


def test_expiry_check_without_a_reader_or_with_a_failing_one_is_false():
    p = Ports()
    plain = AodController(auto_opened=False, is_playing=p.is_playing, read_ringing=p.read_ringing,
                          read_config=p.read_config, now=p.clock)
    assert plain.preview_expired() is False
    c, state = preview_controller(p, {"mode": "analog"})

    def boom():
        raise RuntimeError("gone")

    c._read_preview = boom
    assert c.preview_expired() is False


# --- AOD during music (Task 24b) ------------------------------------------------------------------------

from resources.lib.aod.music_settings import MusicSettings  # noqa: E402


class MusicPorts(Ports):
    def __init__(self, kind=None, flag=True, **kw):
        super().__init__(**kw)
        self.kind = kind
        self.flag = flag
        self.music_error = None

    def playing_kind(self):
        self.calls.append("playing_kind")
        return self.kind

    def read_music(self):
        self.calls.append("read_music")
        if self.music_error:
            raise self.music_error
        return MusicSettings(aod_during_music=self.flag)

    def controller(self, auto_opened=False):
        return AodController(auto_opened=auto_opened, is_playing=self.is_playing,
                             read_ringing=self.read_ringing, read_config=self.read_config, now=self.clock,
                             playing_kind=self.playing_kind, read_music=self.read_music)


def test_audio_with_the_flag_on_does_not_close_an_auto_opened_window():
    p = MusicPorts(kind="audio", flag=True)
    r = p.controller(auto_opened=True).tick()
    assert r.close is False and r.playing_kind == "audio" and r.music.aod_during_music is True


def test_audio_with_the_flag_off_closes_as_before_and_reads_is_playing_only():
    p = MusicPorts(kind="audio", flag=False, playing=True)
    r = p.controller(auto_opened=True).tick()
    assert r.close is True
    assert "is_playing" in p.calls and "playing_kind" not in p.calls
    assert r.playing_kind is None


def test_video_closes_even_with_the_flag_on():
    p = MusicPorts(kind="video", flag=True)
    assert p.controller(auto_opened=True).tick().close is True


def test_flag_on_makes_one_player_read_per_tick_and_it_is_the_kind():
    p = MusicPorts(kind="audio", flag=True)
    p.controller().tick()
    assert p.calls.count("playing_kind") == 1 and "is_playing" not in p.calls


def test_audio_playing_with_the_flag_holds_the_screensaver_off_on_the_20_second_cadence():
    p = MusicPorts(kind="audio", flag=True)
    c = p.controller()
    assert c.tick().reset_screensaver is True
    p.clock.advance(19)
    assert c.tick().reset_screensaver is False
    p.clock.advance(1)
    assert c.tick().reset_screensaver is True


def test_audio_playing_with_the_flag_off_does_not_hold_the_screensaver():
    p = MusicPorts(kind="audio", flag=False, playing=True)
    assert p.controller().tick().reset_screensaver is False


def test_video_playing_never_holds_the_screensaver_even_with_the_flag():
    p = MusicPorts(kind="video", flag=True)
    assert p.controller().tick().reset_screensaver is False


def test_ringing_over_music_still_holds_the_screensaver():
    p = MusicPorts(kind="audio", flag=False, playing=True, ringing=True)
    assert p.controller().tick().reset_screensaver is True


def test_nothing_playing_with_the_flag_on_still_inhibits():
    p = MusicPorts(kind=None, flag=True)
    assert p.controller().tick().reset_screensaver is True


def test_a_failing_music_reader_acts_like_the_flag_off():
    p = MusicPorts(kind="audio", flag=True, playing=True)
    p.music_error = RuntimeError("x")
    r = p.controller(auto_opened=True).tick()
    assert r.close is True and r.music == MusicSettings()


def test_without_music_ports_the_controller_is_unchanged():
    p = Ports(playing=True)
    r = p.controller(auto_opened=True).tick()
    assert r.close is True and r.music == MusicSettings() and r.playing_kind is None


def test_ringing_with_audio_never_closes():
    p = MusicPorts(kind="audio", flag=False, ringing=True)
    assert p.controller(auto_opened=True).tick().close is False


# --- screensaver mode (screensaver.py): the window is Kodi's screensaver ------------------------------

def _saver(p, **extra):
    return AodController(auto_opened=True, is_playing=p.is_playing, read_ringing=p.read_ringing,
                         read_config=p.read_config, now=p.clock, screensaver=True, **extra)


@pytest.mark.parametrize("playing", [False, True])
@pytest.mark.parametrize("ringing", [False, True])
def test_screensaver_mode_never_requests_reset_screensaver(playing, ringing):
    p = Ports(playing=playing, ringing=ringing)
    c = _saver(p)
    for _ in range(4):
        assert c.tick().reset_screensaver is False
        p.clock.advance(30)


@pytest.mark.parametrize("kind,flag", [(None, True), ("audio", True), ("audio", False), ("video", True)])
@pytest.mark.parametrize("ringing", [False, True])
def test_screensaver_mode_never_resets_during_music_either(kind, flag, ringing):
    p = MusicPorts(kind=kind, flag=flag, playing=kind is not None, ringing=ringing)
    c = _saver(p, playing_kind=p.playing_kind, read_music=p.read_music)
    for _ in range(3):
        assert c.tick().reset_screensaver is False
        p.clock.advance(30)


def test_screensaver_mode_closes_on_video_but_not_while_ringing_and_reports_ringing():
    p = Ports(playing=True)
    c = _saver(p)
    assert c.tick().close is True                  # auto-opened semantics: playback ends the screensaver window
    p.ringing = True
    r = c.tick()
    assert r.close is False and r.ringing is True and r.reset_screensaver is False


def test_screensaver_default_is_off_so_the_normal_cadence_is_unchanged():
    p = Ports()
    assert p.controller(auto_opened=True).tick().reset_screensaver is True


def test_preview_active_follows_the_preview_laid_over_the_saved_config():
    p = Ports()
    c, state = preview_controller(p, {"mode": "calendar"})
    assert c.preview_active() is True
    state["preview"] = None
    assert c.preview_active() is True                   # as of the last load: a reload (or the expiry check) updates it
    c.reload()
    assert c.preview_active() is False
    state["preview"] = {}
    c.reload()
    assert c.preview_active() is False                  # an empty preview is none
    state["preview"] = {"calendar": {"view": "week"}}
    c.reload()
    assert c.preview_active() is True


def test_preview_active_is_false_without_a_preview_reader():
    p = Ports()
    c = AodController(auto_opened=False, is_playing=p.is_playing, read_ringing=p.read_ringing,
                      read_config=p.read_config, now=p.clock)
    assert c.preview_active() is False
