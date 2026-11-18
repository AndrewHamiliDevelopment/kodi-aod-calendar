"""PlaybackReader.playing_kind and now_playing (read-only; the AOD music band, Task 24b)."""
from __future__ import annotations

import pytest

from resources.lib import playback
from resources.lib.playback import NowPlaying, Playback, PlaybackReader, KodiRpcError
from tests.fakes import FakeKodi

AUDIO = dict(type="audio", file="/m/a.mp3", position_s=1.0, paused=False, playlist_id=0, playlist_position=0)
VIDEO = dict(type="video", file="/m/a.mkv", position_s=1.0, paused=False, playlist_id=1, playlist_position=0)


def reader(media=AUDIO, **info):
    kodi = FakeKodi(media)
    kodi.info.update(info)
    return PlaybackReader(kodi), kodi


def test_kind_is_none_audio_or_video():
    assert reader(None)[0].playing_kind() is None
    assert reader(AUDIO)[0].playing_kind() == "audio"
    assert reader(VIDEO)[0].playing_kind() == "video"


def test_kind_uses_one_active_players_call_and_nothing_else():
    r, kodi = reader(AUDIO)
    r.playing_kind()
    assert kodi.calls == [("Player.GetActivePlayers", {})]


@pytest.mark.parametrize("players,kind", [
    ([{"playerid": 2, "type": "picture"}], "video"),                       # a slideshow: the AOD yields
    ([{"playerid": 0, "type": "audio"}, {"playerid": 2, "type": "picture"}], "video"),
    ([{"playerid": 0, "type": "audio"}, {"playerid": 1, "type": "video"}], "video"),
    ([{"playerid": 9, "type": "teleport"}], "video"),                      # unknown type: the safe direction
    ([{"playerid": 9}], "video"),
    ([{"playerid": 9, "type": None}], "video"),
    ([{"playerid": 0, "type": "audio"}, {"playerid": 3, "type": "audio"}], "audio"),
    ([], None),
])
def test_kind_classification_of_active_players(players, kind):
    r, kodi = reader(AUDIO)
    kodi.players_override = players
    assert r.playing_kind() == kind


def test_kind_and_is_playing_agree():
    for players in ([], [{"playerid": 0, "type": "audio"}], [{"playerid": 2, "type": "picture"}]):
        r, kodi = reader(AUDIO)
        kodi.players_override = players
        assert (r.playing_kind() is not None) == r.is_playing()


def test_kind_failure_propagates_like_is_playing():
    r, kodi = reader(AUDIO)
    kodi.fail_rpc.add("Player.GetActivePlayers")
    with pytest.raises(KodiRpcError):
        r.playing_kind()


def test_now_playing_reads_info_labels():
    r, kodi = reader(AUDIO, **{"MusicPlayer.Title": "Song", "MusicPlayer.Artist": "Band",
                               "MusicPlayer.Album": "Record", "Player.Art(thumb)": "image://x/"})
    assert r.now_playing() == NowPlaying("Song", "Band", "Record", "image://x/")
    assert all(c[0] in ("Player.GetActivePlayers", "info_label") for c in kodi.calls)
    assert kodi.mutating_calls == []


def test_now_playing_dataclass_is_frozen():
    with pytest.raises(Exception):
        NowPlaying("a", "b", "c", "d").title = "x"  # type: ignore[misc]


@pytest.mark.parametrize("media", [None, VIDEO])
def test_now_playing_is_none_unless_audio_plays_and_reads_no_labels(media):
    r, kodi = reader(media, **{"MusicPlayer.Title": "Song"})
    assert r.now_playing() is None
    assert not [c for c in kodi.calls if c[0] == "info_label"]


def test_now_playing_without_any_metadata_is_none():
    assert reader(AUDIO)[0].now_playing() is None


def test_now_playing_art_only_is_kept():
    r, _ = reader(AUDIO, **{"Player.Art(thumb)": "image://x/"})
    assert r.now_playing() == NowPlaying("", "", "", "image://x/")


def test_art_falls_back_to_the_music_cover_label():
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "MusicPlayer.Cover": "special://x.jpg"})
    assert r.now_playing().art == "special://x.jpg"


def test_art_prefers_the_player_thumb():
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "Player.Art(thumb)": "a.png", "MusicPlayer.Cover": "b.png"})
    assert r.now_playing().art == "a.png"


def test_text_is_stripped_clipped_and_control_characters_removed():
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "  Hello\x00\x07 World\n\tAgain \x7f‮ ",
                            "MusicPlayer.Artist": "x" * 500, "MusicPlayer.Album": 12345})
    np = r.now_playing()
    assert np.title == "Hello World Again"
    assert np.artist == "x" * 120
    assert np.album == ""                                # not a string


@pytest.mark.parametrize("art,ok", [
    ("image://music@x/", True), ("a" * 2048, True), ("a" * 2049, False), ("bad\x00path", False),
    ("bad\npath", False), ("", False), ("   ", False), (None, False), (5, False)])
def test_art_must_be_a_plausible_path(art, ok):
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "Player.Art(thumb)": art})
    assert (r.now_playing().art != "") is ok


def test_art_is_stripped():
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "Player.Art(thumb)": "  a.png \n"})
    assert r.now_playing().art == "a.png"


def test_now_playing_never_raises():
    r, kodi = reader(AUDIO, **{"MusicPlayer.Title": "S"})
    kodi.fail_info = True
    assert r.now_playing() is None
    kodi.fail_info = False
    kodi.fail_rpc.add("Player.GetActivePlayers")
    assert r.now_playing() is None


def test_now_playing_survives_a_label_reader_that_returns_garbage():
    r, kodi = reader(AUDIO)
    kodi.info_label = lambda label: object()
    assert r.now_playing() is None


def test_the_full_playback_object_has_the_same_read_methods_and_no_mutation():
    kodi = FakeKodi(AUDIO)
    kodi.info["MusicPlayer.Title"] = "S"
    p = Playback(kodi)
    assert p.playing_kind() == "audio" and p.now_playing().title == "S"
    assert kodi.mutating_calls == []


def test_the_real_port_exposes_info_label_through_xbmc(monkeypatch):
    seen = []
    monkeypatch.setattr(playback.xbmc, "getInfoLabel", lambda label: seen.append(label) or "v")
    assert playback.RealKodi().info_label("MusicPlayer.Title") == "v"
    assert seen == ["MusicPlayer.Title"]


# --- fix round 1: art and text sanitising ---------------------------------------------------------------

@pytest.mark.parametrize("art", [
    "DefaultAlbumCover.png", "defaultalbumcover.png", "special://skin/DefaultMusicSongs.png",
    "/usr/share/kodi/addons/skin.estuary/media/DefaultAlbumCover.png", "C:\\skin\\DefaultAlbumCover.png",
    "DEFAULTFOLDER.PNG", "cover.xml", "special://skin/x/Cover.XML", "skin/DefaultVideo.xml",
    "image://$INFO[Window.Property(x)]", "a$b.png", "a[b].png", "a[b.png", "a]b.png"])
def test_art_that_is_a_skin_default_icon_or_label_syntax_is_rejected(art):
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "Player.Art(thumb)": art})
    assert r.now_playing().art == ""


@pytest.mark.parametrize("art", [
    "image://music@smb%3a%2f%2fnas%2fa%2fcover.jpg/", "/storage/music/cover.jpg", "special://thumbnails/ab/abc.jpg",
    "http://host/art/Defaults.png/x.jpg", "my_default.png", "image://AB%24C/"])
def test_ordinary_art_paths_are_kept(art):
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "Player.Art(thumb)": art})
    assert r.now_playing().art == art


def test_a_rejected_thumb_falls_through_to_the_cover_label_and_a_default_cover_is_rejected_too():
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "Player.Art(thumb)": "DefaultAlbumCover.png",
                            "MusicPlayer.Cover": "/storage/c.jpg"})
    assert r.now_playing().art == "/storage/c.jpg"
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": "S", "MusicPlayer.Cover": "DefaultAlbumCover.png"})
    assert r.now_playing().art == ""


@pytest.mark.parametrize("raw,want", [
    ("AC\u00a0DC", "AC DC"), ("A\u3000B", "A B"), ("A\u2028B", "A B"), ("A\u2029B", "A B"),
    ("A\u2003\u2009B", "A B"), ("  A \u00a0 \u00a0 B  ", "A B"), ("A\tB\nC", "A B C"), ("AC DC", "AC DC"),
    ("\u00a0\u3000", ""), ("A\u202eB", "AB"), ("A\u200bB", "AB"), ("A\u0085B", "A B"), ("A\x00B", "A B")])
def test_separators_become_one_space_and_format_characters_are_dropped(raw, want):
    r, _ = reader(AUDIO, **{"MusicPlayer.Title": raw, "MusicPlayer.Artist": "x"})
    assert r.now_playing().title == want
