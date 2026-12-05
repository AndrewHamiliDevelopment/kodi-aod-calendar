"""The music band model (plan_band) and the controller that applies it (Task 24b)."""
from __future__ import annotations

import pytest

from resources.lib.aod import music_band
from resources.lib.aod.music_band import BandView, MusicBand, plan_band
from resources.lib.aod.music_settings import MusicSettings
from resources.lib.playback import NowPlaying

ON = MusicSettings(True, True, True)
SONG = NowPlaying("Song", "Band", "Record", "image://cover/")


# --- plan_band (pure) ------------------------------------------------------------------------------

def test_hidden_view_is_all_empty():
    assert BandView() == BandView(False, "", "", "")


def test_full_view():
    assert plan_band(ON, "audio", SONG) == BandView(True, "Song", "Band - Record", "image://cover/")


@pytest.mark.parametrize("settings", [MusicSettings(False, True, True), MusicSettings(True, False, False)])
def test_disabled_is_hidden(settings):
    assert plan_band(settings, "audio", SONG) == BandView()


@pytest.mark.parametrize("kind", ["video", None, "other"])
def test_only_audio_shows(kind):
    assert plan_band(ON, kind, SONG) == BandView()


def test_audio_without_metadata_is_hidden():
    assert plan_band(ON, "audio", None) == BandView()
    assert plan_band(ON, "audio", NowPlaying("", "", "", "")) == BandView()


def test_text_off_and_cover_on_shows_the_cover_only():
    v = plan_band(MusicSettings(True, False, True), "audio", SONG)
    assert v == BandView(True, "", "", "image://cover/")


def test_cover_off_has_no_image():
    v = plan_band(MusicSettings(True, True, False), "audio", SONG)
    assert v == BandView(True, "Song", "Band - Record", "")


def test_cover_on_but_no_art_and_text_off_is_hidden():
    assert plan_band(MusicSettings(True, False, True), "audio", NowPlaying("a", "b", "c", "")) == BandView()


def test_artist_line_pieces():
    def line(artist, album):
        return plan_band(ON, "audio", NowPlaying("T", artist, album, "")).artist_line
    assert line("A", "B") == "A - B" and line("A", "") == "A" and line("", "B") == "B" and line("", "") == ""


def test_markup_is_neutralised():
    v = plan_band(ON, "audio", NowPlaying("[B]t[/B]", "[B]a[/B] $INFO[System.Time]", "z", "x"))
    assert v.title == "(B)t(/B)"
    assert "[" not in v.artist_line and "]" not in v.artist_line


def test_normal_long_text_is_passed_whole_not_clipped():
    title = "Everybody Wants To Rule The World (Extended Remix)"
    v = plan_band(ON, "audio", NowPlaying(title, "Tears For Fears", "Songs From The Big Chair (Deluxe Edition)", ""))
    assert v.title == title and "..." not in v.title
    assert v.artist_line == "Tears For Fears - Songs From The Big Chair (Deluxe Edition)"


def test_text_is_not_cut_at_the_cap_but_above_it():
    at_cap = plan_band(ON, "audio", NowPlaying("t" * music_band.TEXT_MAX_CHARS, "a" * music_band.TEXT_MAX_CHARS, "", ""))
    assert at_cap.title == "t" * music_band.TEXT_MAX_CHARS and at_cap.artist_line == "a" * music_band.TEXT_MAX_CHARS


def test_an_absurdly_long_text_is_capped_with_an_ellipsis():
    v = plan_band(ON, "audio", NowPlaying("t" * 5000, "[x]" + "a" * 500, "z" * 500, "x"))
    assert len(v.title) == music_band.TEXT_MAX_CHARS and v.title.endswith("...")
    assert len(v.artist_line) == music_band.TEXT_MAX_CHARS and v.artist_line.endswith("...")
    assert "[" not in v.artist_line


def test_cover_path_is_passed_through_as_given():
    path = "image://music@smb%3a%2f%2fnas%2fx.jpg/"
    assert plan_band(ON, "audio", NowPlaying("t", "", "", path)).cover == path


# --- the controller ------------------------------------------------------------------------------

class Ctl:
    def __init__(self, ident):
        self.ident, self.calls = ident, []

    def setLabel(self, text):
        self.calls.append(("setLabel", text))

    def setImage(self, path):
        self.calls.append(("setImage", path))

    def setPosition(self, x, y):
        self.calls.append(("setPosition", x, y))


class Win:
    def __init__(self):
        self.controls = {i: Ctl(i) for i in (music_band.ID_COVER, music_band.ID_TITLE, music_band.ID_LINE)}
        self.props = {}
        self.prop_calls = []

    def getControl(self, cid):
        return self.controls[cid]

    def setProperty(self, key, value):
        self.prop_calls.append((key, value))
        self.props[key] = value

    @property
    def n(self):
        return len(self.prop_calls) + sum(len(c.calls) for c in self.controls.values())


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Rig:
    def __init__(self, np=SONG):
        self.win, self.clock, self.np, self.reads = Win(), Clock(), np, 0
        self.band = MusicBand(self.win, self.read, clock=self.clock)

    def read(self):
        self.reads += 1
        if isinstance(self.np, Exception):
            raise self.np
        return self.np

    def tick(self, settings=ON, kind="audio", ringing=False):
        self.band.tick(settings, kind, ringing)


def test_first_audio_tick_shows_the_band_and_writes_each_control_once():
    r = Rig()
    r.tick()
    assert r.win.props == {"music_band": "true", "music_cover": "true"}
    assert ("setLabel", "[B]Song[/B]") in r.win.controls[music_band.ID_TITLE].calls
    line = r.win.controls[music_band.ID_LINE].calls
    assert ("setLabel", "Band - Record") in line
    assert ("setPosition", music_band.TEXT_LEFT_WITH_COVER, music_band.LINE_TOP) in line
    assert r.win.controls[music_band.ID_COVER].calls == [("setImage", "image://cover/")]


def test_a_steady_tick_makes_no_control_calls():
    r = Rig()
    r.tick()
    n = r.win.n
    for _ in range(5):
        r.tick()
    assert r.win.n == n


def test_disabled_from_the_start_makes_no_calls_and_no_reads():
    r = Rig()
    for _ in range(3):
        r.tick(MusicSettings())
    assert r.win.n == 0 and r.reads == 0


def test_now_playing_is_read_at_most_every_two_seconds_and_only_for_audio():
    r = Rig()
    r.tick()
    r.clock.t = 1.9
    r.tick()
    assert r.reads == 1
    r.clock.t = 2.0
    r.tick()
    assert r.reads == 2
    r.tick(kind="video")
    r.tick(kind=None)
    assert r.reads == 2


def test_no_read_while_the_band_is_disabled_or_ringing():
    r = Rig()
    r.tick(MusicSettings(True, False, False))
    r.tick(ringing=True)
    assert r.reads == 0


def test_a_track_change_updates_only_what_changed():
    r = Rig()
    r.tick()
    r.win.prop_calls.clear()
    for c in r.win.controls.values():
        c.calls.clear()
    r.np = NowPlaying("Next", "Band", "Record", "image://cover/")
    r.clock.t = 2.5
    r.tick()
    assert r.win.controls[music_band.ID_TITLE].calls == [("setLabel", "[B]Next[/B]")]
    assert r.win.controls[music_band.ID_LINE].calls == [] and r.win.controls[music_band.ID_COVER].calls == []
    assert r.win.prop_calls == []


def test_leaving_audio_hides_with_one_property_write_and_return_shows_again():
    r = Rig()
    r.tick()
    r.win.prop_calls.clear()
    r.tick(kind="video")
    assert r.win.prop_calls == [("music_band", "")]
    r.tick(kind="video")
    assert r.win.prop_calls == [("music_band", "")]
    r.tick()                                   # audio again: read at once (the cache was dropped)
    assert r.win.props["music_band"] == "true" and r.reads == 2


def test_cover_off_hides_the_image_and_moves_the_text_left():
    r = Rig()
    r.tick(MusicSettings(True, True, False))
    assert r.win.props["music_cover"] == ""
    assert ("setPosition", music_band.TEXT_LEFT, music_band.TITLE_TOP) in r.win.controls[music_band.ID_TITLE].calls
    assert r.win.controls[music_band.ID_COVER].calls == []


def test_cover_only_blanks_the_text():
    r = Rig()
    r.tick(MusicSettings(True, False, True))
    assert r.win.props["music_band"] == "true" and r.win.props["music_cover"] == "true"
    assert r.win.controls[music_band.ID_TITLE].calls[0] == ("setLabel", "")


def test_ringing_hides_and_the_band_returns_after_it():
    r = Rig()
    r.tick()
    r.tick(ringing=True)
    assert r.win.props["music_band"] == ""
    r.tick()
    assert r.win.props["music_band"] == "true"


def test_a_failing_read_is_hidden_and_never_raises():
    r = Rig(np=RuntimeError("boom"))
    r.tick()
    assert r.win.n == 0


def test_a_failing_control_write_is_retried_and_logged_once(monkeypatch):
    errors = []
    monkeypatch.setattr(music_band.log, "error", lambda *a: errors.append(a))
    r = Rig()
    cover = r.win.controls[music_band.ID_COVER]
    boom = {"on": True}
    real = cover.setImage

    def flaky(path):
        if boom["on"]:
            raise RuntimeError("no image control")
        real(path)

    cover.setImage = flaky
    r.tick()
    r.tick()
    r.tick()
    assert len(errors) == 1
    assert r.win.props["music_band"] == "true"        # the rest still applied
    boom["on"] = False
    r.tick()
    assert cover.calls == [("setImage", "image://cover/")]


def test_reset_forces_a_full_reapply_of_the_last_view():
    r = Rig()
    r.tick()
    for c in r.win.controls.values():
        c.calls.clear()
    r.win.prop_calls.clear()
    r.band.reset()
    assert ("music_band", "true") in r.win.prop_calls
    assert r.win.controls[music_band.ID_COVER].calls == [("setImage", "image://cover/")]
    n = r.win.n
    r.tick()
    assert r.win.n == n


def test_reset_with_nothing_shown_just_clears_the_property():
    r = Rig()
    r.band.reset()
    assert r.win.prop_calls == [("music_band", "")]




# --- fix round 1: no title ----------------------------------------------------------------------------------

def test_without_a_title_the_artist_moves_to_the_first_line_and_the_album_to_the_second():
    v = plan_band(ON, "audio", NowPlaying("", "Band", "Record", ""))
    assert v == BandView(True, "Band", "Record", "")


def test_without_a_title_and_an_album_the_artist_is_the_first_line_alone():
    assert plan_band(ON, "audio", NowPlaying("", "Band", "", "")) == BandView(True, "Band", "", "")


def test_without_a_title_and_an_artist_the_album_is_the_first_line():
    assert plan_band(ON, "audio", NowPlaying("", "", "Record", "")) == BandView(True, "Record", "", "")


def test_with_a_title_the_second_line_is_still_artist_and_album():
    assert plan_band(ON, "audio", NowPlaying("T", "Band", "Record", "")).artist_line == "Band - Record"


def test_promoted_lines_are_cleaned_and_only_capped_when_absurd():
    v = plan_band(ON, "audio", NowPlaying("", "[x]" + "a" * 100, "b" * 100, ""))
    assert v.title == "(x)" + "a" * 100 and v.artist_line == "b" * 100
    v = plan_band(ON, "audio", NowPlaying("", "a" * 500, "b" * 500, ""))
    assert len(v.title) == music_band.TEXT_MAX_CHARS and len(v.artist_line) == music_band.TEXT_MAX_CHARS


def test_the_safety_cap_is_generous():
    assert music_band.TEXT_MAX_CHARS == 200


def test_a_long_title_is_written_once_and_a_steady_tick_does_not_restart_its_scroll():
    long_np = NowPlaying("Everybody Wants To Rule The World (Extended Remix)", "Tears For Fears", "Songs From The Big Chair", "")
    r = Rig(long_np)
    r.tick()
    title, line = r.win.controls[music_band.ID_TITLE], r.win.controls[music_band.ID_LINE]
    def labels(c):                                      # setPosition from move() is not a label write
        return [x for x in c.calls if x[0] == "setLabel"]
    assert labels(title) == [("setLabel", "[B]Everybody Wants To Rule The World (Extended Remix)[/B]")]
    assert labels(line) == [("setLabel", "Tears For Fears - Songs From The Big Chair")]
    for _ in range(5):                                  # several ticks and re-reads of the same track
        r.clock.t += music_band.READ_SECONDS + 1
        r.tick()
    assert len(labels(title)) == 1 and len(labels(line)) == 1
    r.np = NowPlaying("Another Very Long Title Than The Last One Was", "Tears For Fears", "Songs From The Big Chair", "")
    r.clock.t += music_band.READ_SECONDS + 1
    r.tick()
    assert len(labels(title)) == 2 and len(labels(line)) == 1       # only the changed label is set again
