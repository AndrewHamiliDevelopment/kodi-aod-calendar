from __future__ import annotations

import pytest

from resources.lib.playback import (
    Playback, PlaybackReader, PlaybackReasonError, Snapshot, VolumeRamp,
)
from tests.fakes import FakeKodi

VIDEO = dict(type="video", file="/m/a.mkv", position_s=123.4, paused=True,
             playlist_id=1, playlist_position=2)
RAMP = VolumeRamp(20, 80, 60)
SNAP = Snapshot("video", "/m/a.mkv", 123.4, True, 1, 2, 55, True)


def take_over(p, **kw):
    args = dict(reason="scheduled", sound_path="s.wav", fallback_path="d.wav", ramp=RAMP,
                override_mute=False)
    args.update(kw)
    return p.take_over(**args)


def restore_all(p, snap, **kw):
    args = dict(reason="scheduled", resume_media=True, restore_volume=True, restore_mute=True)
    args.update(kw)
    p.restore(snap, **args)


@pytest.mark.parametrize("bad", ["", None, "config", "preview", "SCHEDULED"])
def test_gated_calls_reject_bad_reason(bad):
    k = FakeKodi(VIDEO)
    p = Playback(k)
    with pytest.raises(PlaybackReasonError):
        take_over(p, reason=bad)
    with pytest.raises(PlaybackReasonError):
        p.stop_alarm_sound(reason=bad)
    with pytest.raises(PlaybackReasonError):
        p.restore(SNAP, reason=bad, resume_media=True, restore_volume=True, restore_mute=True)
    assert k.calls == []


def test_reads_never_mutate():
    k = FakeKodi(VIDEO)
    p = Playback(k)
    p.is_playing()
    p.snapshot()
    assert k.mutating_calls == []


def test_reader_exposes_no_gated_methods():  # rule 3: the AOD/web side cannot reach the player
    r = PlaybackReader(FakeKodi(VIDEO))
    assert r.is_playing() and r.snapshot().has_media
    assert not any(hasattr(r, n) for n in
                   ("take_over", "stop_alarm_sound", "restore", "tick", "on_playback_ended"))


def test_snapshot_captures_state():
    k = FakeKodi(VIDEO, volume=55, muted=True)
    assert Playback(k).snapshot() == Snapshot("video", "/m/a.mkv", 123.4, True, 1, 2, 55, True)


def test_snapshot_when_idle_has_no_media():
    snap = Playback(FakeKodi(volume=40, muted=True)).snapshot()
    assert not snap.has_media
    assert snap == Snapshot(None, None, 0.0, False, None, None, 40, True)


def test_is_playing_follows_player_state():
    k = FakeKodi()
    assert not Playback(k).is_playing()
    k.start_playing(VIDEO)
    assert Playback(k).is_playing()


def test_take_over_stops_media_then_plays_alone():
    k = FakeKodi(VIDEO)
    p = Playback(k)
    assert take_over(p)
    names = [c[0] for c in k.mutating_calls]
    assert names.index("Player.Stop") < names.index("play_file")
    assert k.now_playing["file"] == "s.wav"  # never both
    assert k.volume == RAMP.start


def test_take_over_falls_back_when_sound_fails():
    k = FakeKodi()
    k.fail_play = {"s.wav"}
    assert take_over(Playback(k))
    assert k.now_playing["file"] == "d.wav"
    assert ("play_file", "s.wav") in k.calls and ("play_file", "d.wav") in k.calls


def test_take_over_returns_false_when_nothing_plays():
    k = FakeKodi(volume=33, fail_sfx=True)
    k.fail_play = {"s.wav", "d.wav"}
    assert not take_over(Playback(k))
    assert k.now_playing is None and k.volume == 33


def test_stop_alarm_sound_stops_players():
    k = FakeKodi(VIDEO)
    Playback(k).stop_alarm_sound(reason="test")
    assert k.now_playing is None and ("Player.Stop", {"playerid": 1}) in k.calls


def test_restore_playlist_item_resumes_position_and_pause():
    k = FakeKodi(VIDEO)
    p = Playback(k)
    snap = p.snapshot()
    take_over(p, reason="test")
    p.stop_alarm_sound(reason="test")
    p.restore(snap, reason="test", resume_media=True, restore_volume=True, restore_mute=True)
    assert k.now_playing["playlist_position"] == 2
    assert abs(k.now_playing["position_s"] - 123.4) < 1
    assert k.now_playing["paused"]


def test_restore_file_without_playlist_opens_file():  # snapshot with playlist_position=None
    k = FakeKodi()
    snap = Snapshot("audio", "/m/b.mp3", 10.0, False, None, None, 50, False)
    restore_all(Playback(k), snap)
    assert k.now_playing["file"] == "/m/b.mp3"
    assert abs(k.now_playing["position_s"] - 10.0) < 1 and not k.now_playing["paused"]


@pytest.mark.parametrize("f", ["pvr://channels/tv/1.pvr", "http://x/stream", "rtsp://x/y",
                               "rtp://127.0.0.1:23432", "mms://x/y"])
def test_restore_live_or_stream_never_seeks(f):
    k = FakeKodi()
    snap = Snapshot("video", f, 99.0, False, None, None, 50, False)
    restore_all(Playback(k), snap)
    assert "Player.Seek" not in [c[0] for c in k.calls]
    assert k.now_playing["file"] == f


def test_restore_failure_is_silent():
    k = FakeKodi()
    k.fail_rpc = {"Player.Open"}
    snap = Snapshot("audio", "/m/b.mp3", 10.0, False, None, None, 30, False)
    restore_all(Playback(k), snap)  # no exception, no waiting
    assert k.now_playing is None and k.volume == 30


def test_restore_waits_for_player_with_polling(monkeypatch):
    k = FakeKodi()
    sleeps = []
    polls = {"n": 0}
    real_rpc = k.rpc

    def slow_rpc(method, params=None):
        if method == "Player.GetActivePlayers":
            polls["n"] += 1
            if polls["n"] <= 2:  # nothing active yet on the first polls
                k.calls.append((method, params or {}))
                return {"result": []}
        return real_rpc(method, params)

    monkeypatch.setattr(k, "rpc", slow_rpc)
    monkeypatch.setattr("resources.lib.playback.time.sleep", sleeps.append)
    snap = Snapshot("audio", "/m/b.mp3", 0.0, False, None, None, 50, False)
    restore_all(Playback(k), snap)
    assert sleeps == [0.2, 0.2]


def test_restore_gives_up_waiting_after_ten_seconds(monkeypatch):
    k = FakeKodi()
    sleeps = []
    monkeypatch.setattr(k, "rpc", lambda m, p=None: {"result": []} if m == "Player.GetActivePlayers"
                        else FakeKodi.rpc(k, m, p))
    monkeypatch.setattr("resources.lib.playback.time.sleep", sleeps.append)
    snap = Snapshot("audio", "/m/b.mp3", 5.0, True, None, None, 50, False)
    restore_all(Playback(k), snap)  # must terminate, without seeking or pausing
    assert abs(sum(sleeps) - 10.0) < 0.5
    assert "Player.Seek" not in [c[0] for c in k.calls]


def test_restore_volume_and_mute_only():
    k = FakeKodi(volume=80, muted=True)
    snap = Snapshot(None, None, 0.0, False, None, None, 30, False)
    restore_all(Playback(k), snap)
    assert (k.volume, k.muted) == (30, False)
    assert "Player.Open" not in [c[0] for c in k.calls]


def test_restore_respects_flags():
    k = FakeKodi(VIDEO)
    restore_all(Playback(k), SNAP, resume_media=False, restore_volume=False, restore_mute=False)
    assert k.mutating_calls == []


def test_restore_volume_without_mute():
    k = FakeKodi(volume=80, muted=True)
    restore_all(Playback(k), SNAP, resume_media=False, restore_mute=False)
    assert k.volume == 55 and k.muted is True


def test_snapshot_requests_file_property_from_get_item():
    k = FakeKodi(VIDEO)
    Playback(k).snapshot()
    get_item = [c for c in k.calls if c[0] == "Player.GetItem"]
    assert get_item and all("file" in c[1]["properties"] for c in get_item)


def test_snapshot_item_without_file_is_not_resumable_media(monkeypatch):
    k = FakeKodi(VIDEO)
    monkeypatch.setattr(k, "_rpc_Player_GetItem",
                        lambda params: {"item": {"label": "x", "type": "song"}}, raising=False)
    snap = Playback(k).snapshot()  # must not raise
    assert snap.file is None and not snap.has_media and snap.media_type == "video"


def test_restore_by_playlist_position_when_playlist_survives():
    k = FakeKodi(VIDEO, playlist_survives_open=True)
    p = Playback(k)
    snap = p.snapshot()
    take_over(p)
    p.stop_alarm_sound(reason="scheduled")
    restore_all(p, snap)
    opens = [c[1]["item"] for c in k.calls if c[0] == "Player.Open"]
    assert opens == [{"playlistid": 1, "position": 2}]
    assert ("Playlist.GetItems", {"playlistid": 1, "properties": ["file"]}) in k.calls
    assert k.now_playing["playlist_position"] == 2


def test_restore_falls_back_to_file_when_playlist_was_cleared():
    k = FakeKodi(VIDEO, playlist_survives_open=False)
    p = Playback(k)
    snap = p.snapshot()
    take_over(p)
    p.stop_alarm_sound(reason="scheduled")
    restore_all(p, snap)
    opens = [c[1]["item"] for c in k.calls if c[0] == "Player.Open"]
    assert opens == [{"file": "/m/a.mkv"}]
    assert k.now_playing["file"] == "/m/a.mkv"
    assert abs(k.now_playing["position_s"] - 123.4) < 1 and k.now_playing["paused"]


def test_restore_falls_back_to_file_on_playlist_mismatch_or_rpc_error():
    for mutate in ("mismatch", "error"):
        k = FakeKodi(VIDEO)
        snap = Playback(k).snapshot()
        if mutate == "mismatch":
            k._playlists[(1, 2)] = ("video", "/m/other.mkv")
        else:
            k.fail_rpc = {"Playlist.GetItems"}
        restore_all(Playback(k), snap, restore_volume=False, restore_mute=False)
        opens = [c[1]["item"] for c in k.calls if c[0] == "Player.Open"]
        assert opens == [{"file": "/m/a.mkv"}], mutate


# --- restore order and verification (device finding: Kodi ignored the volume restore) ---------

def _names(k):
    return [c[0] for c in k.calls]


def _sleeps(monkeypatch):
    sleeps = []
    monkeypatch.setattr("resources.lib.playback.time.sleep", sleeps.append)
    return sleeps


def test_restore_sets_volume_and_mute_before_resuming_media(monkeypatch):
    sleeps = _sleeps(monkeypatch)
    k = FakeKodi(volume=25, muted=False)
    snap = Snapshot("video", "/m/a.mkv", 10.0, False, None, None, 15, True)
    restore_all(Playback(k), snap)
    names = _names(k)
    assert names.index("Application.SetVolume") < names.index("Player.Open")
    assert names.index("Application.SetMute") < names.index("Player.Open")
    assert (k.volume, k.muted) == (15, True) and sleeps == []


def test_restore_retries_once_when_kodi_ignores_the_first_set_volume(monkeypatch):
    sleeps = _sleeps(monkeypatch)
    k = FakeKodi(volume=25, ignore_set_volume=1)
    snap = Snapshot(None, None, 0.0, False, None, None, 15, False)
    restore_all(Playback(k), snap)
    assert k.volume == 15
    assert sleeps == [0.3]
    assert _names(k).count("Application.SetVolume") == 2


def test_restore_retry_also_covers_media_resume(monkeypatch):
    sleeps = _sleeps(monkeypatch)
    k = FakeKodi(volume=25, ignore_set_volume=1)
    snap = Snapshot("video", "/m/a.mkv", 10.0, False, None, None, 15, False)
    restore_all(Playback(k), snap)
    names = _names(k)
    assert k.volume == 15 and sleeps == [0.3]
    # verified after the media step: the verification read comes after Player.Open
    assert names.index("Application.GetProperties", names.index("Player.Open")) > names.index("Player.Open")


def test_restore_gives_up_after_three_retries_and_warns(monkeypatch):
    sleeps = _sleeps(monkeypatch)
    warnings = []
    monkeypatch.setattr("resources.lib.playback.log.warning", lambda m, *a: warnings.append(m % a))
    k = FakeKodi(volume=25, ignore_set_volume=10)
    snap = Snapshot(None, None, 0.0, False, None, None, 15, False)
    restore_all(Playback(k), snap, restore_mute=False)  # must not raise or loop forever
    assert k.volume == 25
    assert sleeps == [0.3, 0.3, 0.3]
    assert _names(k).count("Application.SetVolume") == 4
    assert any("volume" in w.lower() for w in warnings)


def test_restore_verifies_mute_and_reapplies_it(monkeypatch):
    sleeps = _sleeps(monkeypatch)
    k = FakeKodi(volume=15, muted=False)
    real_rpc = k.rpc
    state = {"ignored": False}

    def rpc(method, params=None):
        if method == "Application.SetMute" and not state["ignored"]:
            state["ignored"] = True
            k.calls.append((method, params or {}))
            return {"result": "OK"}
        return real_rpc(method, params)

    monkeypatch.setattr(k, "rpc", rpc)
    snap = Snapshot(None, None, 0.0, False, None, None, 15, True)
    restore_all(Playback(k), snap)
    assert k.muted is True and sleeps == [0.3]


def test_restore_does_not_sleep_when_first_read_matches(monkeypatch):
    sleeps = _sleeps(monkeypatch)
    k = FakeKodi(volume=25)
    restore_all(Playback(k), Snapshot(None, None, 0.0, False, None, None, 15, False),
                restore_mute=False)
    assert sleeps == [] and k.volume == 15
    assert _names(k).count("Application.GetProperties") == 1


def test_restore_with_all_flags_false_makes_no_calls_and_no_verification_read():
    k = FakeKodi(VIDEO)
    restore_all(Playback(k), SNAP, resume_media=False, restore_volume=False, restore_mute=False)
    assert k.mutating_calls == []
    assert "Application.GetProperties" not in _names(k)


def test_restore_logs_diagnostics_at_info(monkeypatch):
    _sleeps(monkeypatch)
    lines = []
    monkeypatch.setattr("resources.lib.playback.log.info", lambda m, *a: lines.append(m % a))
    k = FakeKodi(volume=25, ignore_set_volume=1)
    restore_all(Playback(k), Snapshot(None, None, 0.0, False, None, None, 15, False))
    text = "\n".join(lines)
    assert "restore" in text and "wanted" in text and "got" in text and "retry" in text


# --- the "recovery" reason (restore and stop only) -----------------------------------------

def test_recovery_reason_is_accepted_for_restore_and_stop_but_never_for_take_over():
    k = FakeKodi(VIDEO, volume=80)
    p = Playback(k)
    with pytest.raises(PlaybackReasonError):
        take_over(p, reason="recovery")
    assert k.calls == []
    p.stop_alarm_sound(reason="recovery")
    p.restore(Snapshot(None, None, 0.0, False, None, None, 33, False), reason="recovery", resume_media=False,
              restore_volume=True, restore_mute=True)
    assert k.volume == 33


def test_stop_if_playing_stops_only_the_addons_own_sound():
    k = FakeKodi(dict(type="audio", file="/a/default_alarm.wav", position_s=1.0, paused=False,
                      playlist_id=None, playlist_position=None))
    p = Playback(k)
    assert p.stop_if_playing(["/a/other.wav", "/a/./default_alarm.wav"], reason="recovery") is True
    assert k.now_playing is None


def test_stop_if_playing_leaves_other_media_and_silence_alone():
    k = FakeKodi(VIDEO)
    p = Playback(k)
    assert p.stop_if_playing(["/a/default_alarm.wav"], reason="recovery") is False
    assert k.now_playing is not None
    idle = FakeKodi()
    assert Playback(idle).stop_if_playing(["/a/default_alarm.wav"], reason="recovery") is False
    assert idle.mutating_calls == []


def test_stop_if_playing_survives_a_failing_player_read_and_checks_the_reason():
    k = FakeKodi(VIDEO)
    k.fail_rpc.add("Player.GetItem")
    p = Playback(k)
    assert p.stop_if_playing(["/m/a.mkv"], reason="recovery") is False
    with pytest.raises(PlaybackReasonError):
        p.stop_if_playing([], reason="config")


# --- a failing media read keeps volume and mute (final review R1 m7) ---------------------------------------

@pytest.mark.parametrize("method", ["Player.GetItem", "Player.GetProperties", "Player.GetActivePlayers"])
def test_snapshot_keeps_volume_and_mute_when_the_media_read_fails(method):
    k = FakeKodi(VIDEO, volume=55, muted=True)
    k.fail_rpc.add(method)
    snap = Playback(k).snapshot()
    assert (snap.volume, snap.muted) == (55, True)
    assert snap.file is None and not snap.has_media and snap.media_type is None


def test_snapshot_of_a_pictures_player_keeps_volume_and_mute():
    k = FakeKodi(volume=35, muted=True)          # nothing for Player.GetProperties to read
    k.players_override = [{"playerid": 2, "playertype": "internal", "type": "picture"}]
    snap = Playback(k).snapshot()
    assert (snap.volume, snap.muted) == (35, True) and not snap.has_media


def test_snapshot_still_raises_when_the_volume_cannot_be_read():
    k = FakeKodi(VIDEO)
    k.fail_rpc.add("Application.GetProperties")
    with pytest.raises(Exception):
        Playback(k).snapshot()


def test_resume_seeks_the_player_of_the_snapshot_media_type():
    k = FakeKodi(VIDEO)
    p = Playback(k)
    snap = p.snapshot()
    take_over(p)
    p.stop_alarm_sound(reason="scheduled")
    k.players_override = [{"playerid": 2, "playertype": "internal", "type": "picture"},
                         {"playerid": 1, "playertype": "internal", "type": "video"}]
    restore_all(p, snap, restore_volume=False, restore_mute=False)
    seeks = [c[1] for c in k.calls if c[0] == "Player.Seek"]
    pauses = [c[1] for c in k.calls if c[0] == "Player.PlayPause"]
    assert [s["playerid"] for s in seeks] == [1] and [s["playerid"] for s in pauses] == [1]


def test_resume_falls_back_to_the_first_player_when_no_type_matches():
    k = FakeKodi(VIDEO)
    p = Playback(k)
    snap = p.snapshot()
    take_over(p)
    p.stop_alarm_sound(reason="scheduled")
    k.players_override = [{"playerid": 7, "playertype": "internal", "type": "audio"}]
    restore_all(p, snap, restore_volume=False, restore_mute=False)
    assert [c[1]["playerid"] for c in k.calls if c[0] == "Player.Seek"] == [7]
