"""Rule 2 (spec section 2): player and volume code lives only in resources/lib/playback.py."""
import re
from pathlib import Path

import pytest

ADDON_ROOT = Path(__file__).resolve().parents[1]
PLAYBACK = Path("resources/lib/playback.py")

FORBIDDEN = [
    re.compile(r"xbmc\.Player\b"),
    re.compile(r"from\s+xbmc\s+import[^\n]*\bPlayer\b"),
    re.compile(r"Player\.(Open|Stop|PlayPause|Seek|GoTo|SetRepeat|SetShuffle|GetActivePlayers|GetProperties|GetItem)"),
    re.compile(r"Application\.(SetVolume|SetMute|GetProperties)"),
    re.compile(r"playSFX"),
    re.compile(r"stopSFX"),
    # the read-only info labels about what plays (Task 24b): only PlaybackReader may read them
    re.compile(r"\b(Music|Video)Player\."),
    re.compile(r"Player\.Art\b"),
    re.compile(r"\bgetInfoLabel\b"),
    re.compile(r"\bgetCondVisibility\b"),
    # any other bare Player.<Name> info label or JSON-RPC method (Player.Volume, Player.Muted, Player.HasMedia, ...)
    re.compile(r"\bPlayer\.[A-Z]"),
    # the JSON-RPC entry point itself: any method name could be built at run time (final review R1 m1)
    re.compile(r"\bexecuteJSONRPC\b", re.I),
    # Kodi builtins that control the player or the volume, case-insensitive like Kodi's own parser
    re.compile(r"\b(PlayerControl|PlayMedia|PlayWith|PlayDisc|SetVolume|ToggleMute)\s*\(", re.I),
    re.compile(r"\bAction\(\s*(Stop|Play|Pause|PlayPause|Mute|Volume\w*|FastForward|Rewind|SkipNext|SkipPrevious|"
               r"NextTrack|PreviousTrack|Step\w+|BigStep\w+|PlayerProcessInfo)\b", re.I),
    # a player or application method name built by concatenation or formatting
    re.compile(r"""['"](Player|Application)\.['"]?\s*[+%]"""),
    re.compile(r"""['"](Player|Application)['"]\s*\+\s*['"]\."""),
    re.compile(r"""['"](Player|Application)\.(%s|\{|\$)"""),
    re.compile(r"""\bgetattr\([^)]*['"]Player['"]"""),
    # ways to reach xbmc under another name or in bulk, which would hide the patterns above (final re-review M6)
    re.compile(r"\bimport\s+xbmc\s+as\b"),
    re.compile(r"\bfrom\s+xbmc\s+import\s+\*"),
    re.compile(r"""__import__\(\s*['"]xbmc['"]"""),
    # the Mute builtin (a run-script builtin string, or as a skin action on its own)
    re.compile(r"""executebuiltin\(\s*['"]\s*Mute\b""", re.I),
    re.compile(r"(?:^|,)\s*Mute\s*(?:\([^)]*\))?\s*$", re.I),
    # the player adapter and its play methods belong to playback.py (tests may use them through the fake)
    re.compile(r"\._kodi\b"),
    re.compile(r"\bplay_(file|sfx)\b"),
]

# the elements and attributes of a skin that run an action (builtin): <onclick>, <onload>, ..., onclick="..."
SKIN_ACTION_ELEMENT = re.compile(r"<(on\w+)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)
SKIN_ACTION_ATTRIBUTE = re.compile(r"""\bon\w+\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)


def find_violations(root: Path) -> list:
    """Return 'path:line: text' for every forbidden player/volume reference outside playback.py and tests/."""
    hits = []
    for path in sorted(Path(root).rglob("*.py")):
        rel = path.relative_to(root)
        if rel == PLAYBACK or rel.parts[0] == "tests":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if any(p.search(line) for p in FORBIDDEN):
                hits.append("%s:%d: %s" % (rel, number, line.strip()))
    return hits


def find_skin_violations(root: Path) -> list:
    """Return 'path:line: text' for every skin action (onclick, onload, ... element or attribute) under
    resources/skins that invokes a player or volume builtin."""
    hits = []
    for path in sorted(Path(root).glob("resources/skins/**/*.xml")):
        text = path.read_text(encoding="utf-8")
        actions = [(m.start(2), m.group(2)) for m in SKIN_ACTION_ELEMENT.finditer(text)]
        for m in SKIN_ACTION_ATTRIBUTE.finditer(text):
            actions.append((m.start(), m.group(1) if m.group(1) is not None else m.group(2)))
        for offset, action in actions:
            if any(p.search(action) for p in FORBIDDEN):
                number = text.count("\n", 0, offset) + 1
                hits.append("%s:%d: %s" % (path.relative_to(root), number, " ".join(action.split())))
    return hits


@pytest.mark.parametrize("src", [
    "import xbmc\nxbmc.Player().play('a')\n",
    "from xbmc import Player\n",
    "from xbmc import Monitor, Player\n",
    "rpc('Player.Stop')\n",
    "rpc('Application.SetVolume')\n",
    "xbmc.playSFX('a.wav')\n",
    "xbmc.stopSFX()\n",
    "xbmc.getInfoLabel('MusicPlayer.Title')\n",
    "label = 'MusicPlayer.Artist'\n",
    "label = 'VideoPlayer.Title'\n",
    "label = 'Player.Art(thumb)'\n",
    "from xbmc import getInfoLabel\n",
    "xbmc.getCondVisibility('Player.HasMedia')\n",
    "xbmc.getCondVisibility('System.Platform.Linux')\n",
    "label = 'Player.Volume'\n",
    "label = 'Player.Muted'\n",
    "label = 'Player.HasMedia'\n",
    "label = 'Player.Playing'\n",
    "label = 'Player.Seeking'\n",
    # executeJSONRPC outside playback.py, in any spelling
    "xbmc.executeJSONRPC(request)\n",
    "from xbmc import executeJSONRPC\n",
    "call = getattr(xbmc, 'executejsonrpc')\n",
    # player builtins in strings
    "xbmc.executebuiltin('PlayerControl(Stop)')\n",
    "xbmc.executebuiltin('playercontrol(stop)')\n",
    "xbmc.executebuiltin('PlayMedia(/a.wav)')\n",
    "xbmc.executebuiltin('SetVolume(50)')\n",
    "xbmc.executebuiltin('SetVolume (50)')\n",
    "xbmc.executebuiltin('PlayWith(video)')\n",
    "xbmc.executebuiltin('Action(Stop)')\n",
    "xbmc.executebuiltin('Action(Mute)')\n",
    "xbmc.executebuiltin('Action(VolumeUp)')\n",
    "xbmc.executebuiltin('Action( Pause )')\n",
    "xbmc.executebuiltin('Action(Play)')\n",
    # method names built at run time
    "method = 'Player.' + name\n",
    "method = \"Player.\" + name\n",
    "method = 'Player' + '.Stop'\n",
    "method = 'Application.' + name\n",
    "method = 'Player.%s' % name\n",
    "method = 'Player.{}'.format(name)\n",
    "method = 'Application.%s' % name\n",
    "cls = getattr(xbmc, 'Player')\n",
    # other ways in (final re-review M6)
    "import xbmc as x\n",
    "import xbmc  as x\n",
    "from xbmc import *\n",
    "x = __import__('xbmc')\n",
    "x = __import__(\"xbmc\")\n",
    "xbmc.executebuiltin('Mute')\n",
    "xbmc.executebuiltin( \"mute\" )\n",
    "xbmc.executebuiltin('Mute()')\n",
    "pb._kodi.rpc('x')\n",
    "playback._kodi = fake\n",
    "kodi.play_file('a.wav')\n",
    "self.port.play_sfx(path)\n",
])
def test_guard_flags_violation(tmp_path, src):  # the guard itself works
    (tmp_path / "x.py").write_text(src)
    assert find_violations(tmp_path)


@pytest.mark.parametrize("src", [
    "xbmc.executebuiltin('NotifyAll(service.alarmclock,command,{})')\n",
    "xbmc.executebuiltin('RunScript(service.alarmclock,aod)')\n",
    "xbmc.executebuiltin('ResetScreensaver')\n",
    "xbmc.executebuiltin('WakeUp')\n",
    "def onAction(self, action):\n    pass\n",
    "win.onAction(Act(7))\n",
    "label = 'Playback'\n",
    "name = 'player' + 'x'\n",
    "import xbmc\n",
    "import xbmcgui as gui\n",
    "import xbmcaddon as addon\n",
    "from xbmc import Monitor, executebuiltin\n",
    "xbmc.executebuiltin('Muted()')\n",
    "restore_mute = True\n",
    "mute_flag = 'unmute'\n",
    "self._kodi_port = None\n",
    "def play_files(self):\n    pass\n",
])
def test_guard_does_not_flag_what_the_addon_legitimately_uses(tmp_path, src):
    (tmp_path / "x.py").write_text(src)
    assert find_violations(tmp_path) == []


def test_guard_ignores_playback_module_and_tests(tmp_path):
    (tmp_path / "resources" / "lib").mkdir(parents=True)
    (tmp_path / "resources" / "lib" / "playback.py").write_text("import xbmc\nxbmc.Player()\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("xbmc.Player()\n")
    assert find_violations(tmp_path) == []


def test_no_player_calls_outside_playback():
    assert find_violations(ADDON_ROOT) == []


# --- the skin XML guard -------------------------------------------------------------------------

def write_skin(tmp_path, body):
    skin = tmp_path / "resources" / "skins" / "Default" / "1080i"
    skin.mkdir(parents=True, exist_ok=True)
    (skin / "aod.xml").write_text("<window>\n<controls>\n%s\n</controls>\n</window>\n" % body)


@pytest.mark.parametrize("body", [
    "<control type=\"button\"><onclick>PlayerControl(Stop)</onclick></control>",
    "<control type=\"button\"><onclick>PlayMedia(/x.mp4)</onclick></control>",
    "<onload>SetVolume(100)</onload>",
    "<onload>\n  Action(VolumeUp)\n</onload>",
    "<onfocus>Action(Stop)</onfocus>",
    "<onclick>ALARM CLOCK,Action(Mute)</onclick>",
    "<onclick condition=\"true\">PlayerControl(Play)</onclick>",
    "<control type=\"button\" onclick=\"PlayerControl(Stop)\"/>",
    "<control type=\"button\" onload='SetVolume(5)'/>",
    "<onclick>Player.Stop</onclick>",
    "<onclick>Mute</onclick>",
    "<onclick>ALARM CLOCK,Mute</onclick>",
])
def test_skin_guard_flags_player_builtins_in_actions(tmp_path, body):
    write_skin(tmp_path, body)
    hits = find_skin_violations(tmp_path)
    assert hits and hits[0].startswith("resources/skins/Default/1080i/aod.xml:")


@pytest.mark.parametrize("body", [
    "<onleft>9014</onleft>",
    "<onclick>SetFocus(9013)</onclick>",
    "<onclick>RunScript(service.alarmclock,aod)</onclick>",
    "<visible>true</visible><label>PlayerControl is a word in a label</label>",
])
def test_skin_guard_ignores_harmless_actions(tmp_path, body):
    write_skin(tmp_path, body)
    assert find_skin_violations(tmp_path) == []


def test_skin_guard_reports_the_line_of_the_action(tmp_path):
    write_skin(tmp_path, "<control>\n<onclick>PlayerControl(Stop)</onclick>\n</control>")
    assert find_skin_violations(tmp_path)[0].startswith("resources/skins/Default/1080i/aod.xml:4:")


def test_skin_guard_needs_no_skins_directory(tmp_path):
    assert find_skin_violations(tmp_path) == []


def test_no_player_builtins_in_the_skin():
    assert find_skin_violations(ADDON_ROOT) == []
