from __future__ import annotations

from datetime import date

import pytest
import xbmc

from resources.lib.aod import formats
from tests.helpers import T


class FrenchNames:
    def weekday_long(self, i):
        return ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"][i]

    def weekday_short(self, i):
        return ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"][i]

    def month_long(self, i):
        return ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
                "septembre", "octobre", "novembre", "decembre"][i]

    def month_short(self, i):
        return ["janv", "fevr", "mars", "avr", "mai", "juin", "juil", "aout",
                "sept", "oct", "nov", "dec"][i]


def test_format_time():
    assert formats.format_time(T(2026, 11, 16, 6, 30, 5), "24h", False) == ("06:30", "")
    assert formats.format_time(T(2026, 11, 16, 6, 30, 5), "24h", True) == ("06:30:05", "")
    assert formats.format_time(T(2026, 11, 16, 18, 5, 9), "12h", True) == ("6:05:09", "PM")
    assert formats.format_time(T(2026, 11, 16, 0, 0, 0), "12h", False) == ("12:00", "AM")
    assert formats.format_time(T(2026, 11, 16, 12, 15, 0), "12h", False) == ("12:15", "PM")


def test_format_time_edges():
    assert formats.format_time(T(2026, 11, 16, 0, 0, 0), "24h", False) == ("00:00", "")
    assert formats.format_time(T(2026, 11, 16, 12, 0, 0), "12h", True) == ("12:00:00", "PM")
    assert formats.format_time(T(2026, 11, 16, 23, 59, 59), "24h", True) == ("23:59:59", "")
    assert formats.format_time(T(2026, 11, 16, 23, 59, 59), "12h", True) == ("11:59:59", "PM")
    assert formats.format_time(T(2026, 11, 16, 0, 5, 3), "12h", True) == ("12:05:03", "AM")
    assert formats.format_time(T(2026, 11, 16, 9, 7, 1), "24h", True) == ("09:07:01", "")
    assert formats.format_time(T(2026, 11, 16, 1, 0, 0), "12h", False) == ("1:00", "AM")


def test_format_time_rejects_an_unknown_format():
    with pytest.raises(ValueError):
        formats.format_time(T(2026, 11, 16, 6, 30), "military", False)


def test_format_date_tokens():                                       # 2026-11-13 is a Friday
    d = date(2026, 11, 13)
    assert formats.format_date(d, "dddd, d MMMM", formats.ENGLISH) == "Friday, 13 November"
    assert formats.format_date(d, "ddd d MMM yyyy", formats.ENGLISH) == "Fri 13 Nov 2026"
    assert formats.format_date(date(2026, 3, 5), "dd/MM/yy", formats.ENGLISH) == "05/03/26"
    assert formats.format_date(date(2026, 3, 5), "d.M.yyyy", formats.ENGLISH) == "5.3.2026"
    assert formats.format_date(d, "d 'of' MMMM", formats.ENGLISH) == "13 of November"


def test_format_date_quotes():
    d = date(2026, 11, 13)
    assert formats.format_date(d, "d 'o''clock' MMMM", formats.ENGLISH) == "13 o'clock November"
    assert formats.format_date(d, "d 'of MMMM", formats.ENGLISH) == "13 of MMMM"     # unterminated: rest literal
    assert formats.format_date(d, "'dddd'", formats.ENGLISH) == "dddd"
    assert formats.format_date(d, "''", formats.ENGLISH) == ""


def test_format_date_adjacent_tokens_and_literals():
    d = date(2026, 3, 5)
    assert formats.format_date(d, "dMMMyy", formats.ENGLISH) == "5Mar26"
    assert formats.format_date(d, "ddMMyyyy", formats.ENGLISH) == "05032026"
    assert formats.format_date(d, "dddd ddd", formats.ENGLISH) == "Thursday Thu"
    assert formats.format_date(d, "MMMM MMM MM M", formats.ENGLISH) == "March Mar 03 3"
    assert formats.format_date(d, "m D Y h", formats.ENGLISH) == "m D Y h"           # not tokens
    assert formats.format_date(d, "", formats.ENGLISH) == ""
    assert formats.format_date(date(2026, 1, 1), "yy", formats.ENGLISH) == "26"
    assert formats.format_date(date(2005, 1, 1), "yy", formats.ENGLISH) == "05"


def test_format_date_uses_injected_names():
    assert formats.format_date(date(2026, 11, 13), "dddd d MMMM", FrenchNames()) == "vendredi 13 novembre"
    assert formats.format_date(date(2026, 11, 13), "ddd MMM", FrenchNames()) == "ven nov"


def test_english_names():
    n = formats.ENGLISH
    assert [n.weekday_long(0), n.weekday_long(6), n.weekday_short(0), n.weekday_short(6)] == \
        ["Monday", "Sunday", "Mon", "Sun"]
    assert [n.month_long(0), n.month_long(11), n.month_short(0), n.month_short(11)] == \
        ["January", "December", "Jan", "Dec"]


def test_kodi_names_use_localized_string_ids(monkeypatch):
    calls = []
    monkeypatch.setattr(xbmc, "getLocalizedString", lambda n: calls.append(n) or "x")
    k = formats.KodiNames()
    k.weekday_long(0)
    k.weekday_short(6)
    k.month_long(0)
    k.month_short(11)
    assert calls == [11, 47, 21, 62]


def test_next_alarm_text():
    assert formats.format_next_alarm(("a1", T(2026, 11, 16, 6, 30)), formats.ENGLISH) == "Alarm Mon 06:30"
    assert formats.format_next_alarm(None, formats.ENGLISH) == ""
    assert formats.format_next_alarm(("a1", T(2026, 11, 16, 18, 5)), FrenchNames()) == "Alarm lun 18:05"


def test_snooze_text():
    assert formats.format_snooze(T(2026, 11, 16, 6, 39, 10)) == "Snoozed until 06:39"
    assert formats.format_snooze(None) == ""


def test_font_for_px_thresholds():
    assert [formats.font_for_px(p) for p in (30, 37, 45, 52, 60, 70, 200)] == \
        ["font37", "font37", "font45", "font52_title", "font60", "font_clock", "font_clock"]
    assert [formats.font_for_px(p) for p in (0, 38, 46, 53, 61)] == \
        ["font37", "font45", "font52_title", "font60", "font_clock"]


# --- neutralise_label (final review R2: label markup) --------------------------------------------------------

def test_neutralise_label_turns_brackets_into_parentheses():
    assert formats.neutralise_label("[COLOR red]hi[/COLOR] $INFO[Player.Title] [B]x[/B]") == \
        "(COLOR red)hi(/COLOR) $INFO(Player.Title) (B)x(/B)"
    assert formats.neutralise_label("plain text, 12:30 - dates") == "plain text, 12:30 - dates"
    assert formats.neutralise_label("") == ""


@pytest.mark.parametrize("value", [None, 5, b"[x]", ["[x]"], {"a": 1}])
def test_neutralise_label_gives_empty_text_for_non_strings(value):
    assert formats.neutralise_label(value) == ""
