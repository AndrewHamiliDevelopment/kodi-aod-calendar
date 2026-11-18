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
]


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
])
def test_guard_flags_violation(tmp_path, src):  # the guard itself works
    (tmp_path / "x.py").write_text(src)
    assert find_violations(tmp_path)


def test_guard_ignores_playback_module_and_tests(tmp_path):
    (tmp_path / "resources" / "lib").mkdir(parents=True)
    (tmp_path / "resources" / "lib" / "playback.py").write_text("import xbmc\nxbmc.Player()\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("xbmc.Player()\n")
    assert find_violations(tmp_path) == []


def test_no_player_calls_outside_playback():
    assert find_violations(ADDON_ROOT) == []
