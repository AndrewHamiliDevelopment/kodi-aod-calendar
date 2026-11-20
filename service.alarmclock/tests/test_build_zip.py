"""tools/build_zip.py: the installable zip has the right layout and contents, is reproducible, and the docs match it."""
from __future__ import annotations

import importlib.util
import py_compile
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

ADDON_DIR = str(Path(__file__).resolve().parents[1])
REPO = Path(ADDON_DIR).parent
README = REPO / "README.md"

_spec = importlib.util.spec_from_file_location("build_zip_under_test", str(Path(ADDON_DIR) / "tools" / "build_zip.py"))
build_zip_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_zip_module)
build_zip = build_zip_module.build_zip

NEEDED = [
    "addon.xml", "service.py", "default.py", "screensaver.py", "changelog.txt", "LICENSE.txt", "icon.png", "fanart.jpg",
    "resources/settings.xml", "resources/sounds/default_alarm.wav", "resources/web/index.html",
    "resources/skins/Default/1080i/aod.xml", "resources/language/resource.language.en_gb/strings.po",
    "resources/lib/server.py", "resources/media/digits/thin/0.png", "resources/media/analog/classic/dial.png",
]


def version_from_addon_xml():
    return ET.parse(str(Path(ADDON_DIR) / "addon.xml")).getroot().get("version")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    path = build_zip(ADDON_DIR, str(out))
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
    return path, names


@pytest.fixture
def addon_copy(tmp_path):
    """A scratch copy of the add-on without the heavy, shipped-never folders (tests, web-tests, caches)."""
    dest = tmp_path / "service.alarmclock"
    shutil.copytree(ADDON_DIR, str(dest), ignore=shutil.ignore_patterns("tests", "web-tests", "__pycache__", ".pytest_cache"))
    return dest


def test_zip_layout(built):
    path, names = built
    assert all(n.startswith("service.alarmclock/") for n in names)
    assert not any(n.endswith("/") for n in names)
    for need in NEEDED:
        assert "service.alarmclock/" + need in names, need
    assert names == sorted(names)


def test_zip_excludes_dev_files(built):
    _, names = built
    for n in names:
        rel = n[len("service.alarmclock/"):]
        parts = rel.split("/")
        assert parts[0] not in ("tests", "web-tests", "tools", "node_modules"), n
        assert "__pycache__" not in parts and ".pytest_cache" not in parts and ".venv" not in parts, n
        assert not any(p.startswith(".") for p in parts), n
        assert not rel.endswith((".pyc", ".pyo", ".orig", ".rej", ".swp")), n
        assert rel not in ("pytest.ini", "requirements-dev.txt"), n


def test_zip_name_uses_addon_version(built):
    path, _ = built
    assert path.endswith("service.alarmclock-%s.zip" % version_from_addon_xml())


def test_refuses_to_overwrite_an_existing_version(tmp_path):
    first = build_zip(ADDON_DIR, str(tmp_path))
    before = Path(first).read_bytes()
    with pytest.raises(FileExistsError):
        build_zip(ADDON_DIR, str(tmp_path))
    assert Path(first).read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [Path(first).name]      # no partial file left behind


def test_creates_the_output_folder(tmp_path):
    out = tmp_path / "a" / "b"
    assert Path(build_zip(ADDON_DIR, str(out))).parent == out


def test_two_builds_are_byte_identical(tmp_path):
    one = build_zip(ADDON_DIR, str(tmp_path / "one"))
    two = build_zip(ADDON_DIR, str(tmp_path / "two"))
    assert one != two and Path(one).read_bytes() == Path(two).read_bytes()


def test_entries_have_fixed_timestamps_and_permissions(built):
    path, _ = built
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            assert info.date_time == (2026, 1, 1, 0, 0, 0), info.filename
            assert info.compress_type == zipfile.ZIP_DEFLATED
            assert (info.external_attr >> 16) & 0o777 in (0o644, 0o755), info.filename


def test_every_file_addon_xml_points_at_is_in_the_zip(built):
    _, names = built
    root = ET.parse(str(Path(ADDON_DIR) / "addon.xml")).getroot()
    wanted = [e.get("library") for e in root.iter("extension") if e.get("library")]
    wanted += [e.text.strip() for e in root.iter() if e.tag in ("icon", "fanart")]
    assert len(wanted) == 5
    for rel in wanted:
        assert "service.alarmclock/" + rel in names, rel


def test_the_zip_compiles_and_nothing_in_it_imports_tools(built, tmp_path):
    path, names = built
    unpacked = tmp_path / "unpacked"
    with zipfile.ZipFile(path) as zf:
        zf.extractall(str(unpacked))
    sources = sorted(unpacked.rglob("*.py"))
    assert len(sources) >= 20
    scratch = tmp_path / "pyc"
    scratch.mkdir()
    importing_tools = re.compile(r"^\s*(?:import|from)\s+tools\b", re.M)
    for i, source in enumerate(sources):
        py_compile.compile(str(source), cfile=str(scratch / ("%d.pyc" % i)), doraise=True)
        assert not importing_tools.search(source.read_text(encoding="utf-8")), source
    assert not list(unpacked.rglob("__pycache__"))                  # nothing was written next to the sources


def test_stray_files_are_left_out(addon_copy, tmp_path):
    for rel in (".hidden", "notes.orig", "a.rej", "resources/x.swp", "resources/lib/__pycache__/server.cpython-310.pyc",
                "resources/lib/mod.pyc", ".venv/bin/python", ".pytest_cache/v", "tools/extra.py", "tests/test_x.py",
                "web-tests/x.test.js", "pytest.ini", "requirements-dev.txt", "resources/web/.DS_Store"):
        target = addon_copy / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    with zipfile.ZipFile(build_zip(str(addon_copy), str(tmp_path / "out"))) as zf:
        stray = [n for n in zf.namelist() if re.search(
            r"(^|/)(\.[^/]+|__pycache__|tools|tests|web-tests|pytest\.ini|requirements-dev\.txt)(/|$)|\.(pyc|orig|rej|swp)$", n)]
    assert stray == []


def test_changelog_top_entry_matches_the_addon_version():
    top = build_zip_module.top_changelog_entry(ADDON_DIR)
    assert top[0] == version_from_addon_xml()
    assert re.match(r"\d{4}-\d{2}-\d{2}$", top[1])


def test_addon_news_is_the_top_changelog_entry():
    news = ET.parse(str(Path(ADDON_DIR) / "addon.xml")).getroot().find(".//news").text
    assert news == build_zip_module.news_from_changelog(ADDON_DIR)
    assert news.startswith("v%s (" % version_from_addon_xml())
    assert len(news) < 1500


def test_changelog_lists_the_bundled_assets_and_licenses():
    text = (Path(ADDON_DIR) / "changelog.txt").read_text(encoding="utf-8")
    bundled = text.split("Bundled assets and licenses", 1)[1]
    for needle in ("default_alarm", "CC0", "generate_default_alarm.py", "generate_faces.py", "generate_digits.py",
                   "generate_store_assets.py", "generate_solids.py", "black.png", "white.png", "LICENSE.txt",
                   "GPL-2.0-or-later", "No third-party"):
        assert needle in bundled, needle


def test_license_file_is_the_gpl_2_text_and_ships():
    text = (Path(ADDON_DIR) / "LICENSE.txt").read_text(encoding="utf-8")
    assert text.lstrip().startswith("GNU GENERAL PUBLIC LICENSE")
    assert "Version 2, June 1991" in text[:200]
    assert "END OF TERMS AND CONDITIONS" in text and "any later version" in text
    assert len(text.splitlines()) >= 330


def test_addon_xml_declares_the_store_assets_and_license():
    root = ET.parse(str(Path(ADDON_DIR) / "addon.xml")).getroot()
    meta = root.find(".//extension[@point='xbmc.addon.metadata']")
    assert meta.find("assets/icon").text == "icon.png" and meta.find("assets/fanart").text == "fanart.jpg"
    assert meta.find("license").text == "GPL-2.0-or-later"


def test_store_assets_have_their_sizes():
    pil = pytest.importorskip("PIL.Image")
    with pil.open(str(Path(ADDON_DIR) / "icon.png")) as icon:
        assert (icon.format, icon.size) == ("PNG", (256, 256))
    with pil.open(str(Path(ADDON_DIR) / "fanart.jpg")) as fanart:
        assert (fanart.format, fanart.size) == ("JPEG", (1920, 1080))


def test_refuses_when_the_changelog_lacks_the_version(addon_copy, tmp_path):
    changelog = addon_copy / "changelog.txt"
    changelog.write_text("v0.9.0 (2026-01-01)\n- an older entry\n", encoding="utf-8")
    with pytest.raises(build_zip_module.BuildError, match="changelog"):
        build_zip(str(addon_copy), str(tmp_path / "out"))
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())


def test_refuses_when_the_version_is_only_further_down_the_changelog(addon_copy, tmp_path):
    version = version_from_addon_xml()
    (addon_copy / "changelog.txt").write_text("v9.9.9 (2027-01-01)\n- next\n\nv%s (2026-11-20)\n- old\n" % version,
                                              encoding="utf-8")
    with pytest.raises(build_zip_module.BuildError):
        build_zip(str(addon_copy), str(tmp_path / "out"))


@pytest.mark.parametrize("rel", ["icon.png", "fanart.jpg", "LICENSE.txt", "resources/sounds/default_alarm.wav", "resources/web/index.html",
                                 "resources/skins/Default/1080i/aod.xml", "service.py"])
def test_refuses_when_a_required_file_is_missing(addon_copy, tmp_path, rel):
    (addon_copy / rel).unlink()
    with pytest.raises(build_zip_module.BuildError, match=re.escape(rel)):
        build_zip(str(addon_copy), str(tmp_path / "out"))


def test_cli_writes_the_zip_and_prints_path_size_and_file_count(tmp_path, capsys):
    assert build_zip_module.main(["--out", str(tmp_path / "dist")]) == 0
    out = capsys.readouterr().out
    expected = tmp_path / "dist" / ("service.alarmclock-%s.zip" % version_from_addon_xml())
    assert expected.is_file() and str(expected) in out
    assert re.search(r"size: \d+ bytes", out) and re.search(r"files: \d+", out)
    assert build_zip_module.main(["--out", str(tmp_path / "dist")]) == 1       # same version again: refused, exit 1
    assert "already exists" in capsys.readouterr().err


def test_readme_documents_install_upgrade_rollback_and_limits():
    text = README.read_text(encoding="utf-8").lower()
    for needle in ["install from zip", "upgrade", "rollback", "plain http", "awake", "smoke"]:
        assert needle in text, needle


def test_readme_covers_the_zip_name_build_command_and_log_lines():
    text = README.read_text(encoding="utf-8")
    assert "service.alarmclock-<version>.zip" in text
    assert "python service.alarmclock/tools/build_zip.py" in text
    for needle in ["service started", "web UI listening", "alarm ringing", "restore verify", "8099", "addon_data",
                   "debug_logging", "cec_wake", "node --test web-tests/", "dev_server.py --seed"]:
        assert needle in text, needle


def test_readme_mentions_every_setting():
    text = README.read_text(encoding="utf-8")
    settings = ET.parse(str(Path(ADDON_DIR) / "resources" / "settings.xml")).getroot()
    ids = [s.get("id") for s in settings.iter("setting")]
    assert ids and [i for i in ids if "`%s`" % i not in text] == []


def test_readme_names_every_tool_and_the_license_file():
    text = README.read_text(encoding="utf-8")
    tools = sorted(p.name for p in (Path(ADDON_DIR) / "tools").glob("*.py"))
    assert tools and [t for t in tools if t not in text] == []
    assert (Path(ADDON_DIR) / "tools" / "spikes").is_dir() and "spikes/" in text
    assert "LICENSE.txt" in text and "GPL-2.0-or-later" in text


def test_readme_log_line_name_matches_the_code():
    assert "web UI listening" in (Path(ADDON_DIR) / "service.py").read_text(encoding="utf-8")
    assert "web server listening" not in README.read_text(encoding="utf-8")


def test_readme_documents_the_security_notes():
    text = README.read_text(encoding="utf-8")
    for needle in ["alarmclock_session", "HttpOnly", "SameSite=Strict", "Secure", "plain text", "settings.xml",
                   "web_ui_allowed_hosts", "421", "415", "507", "storage_full", "application/json"]:
        assert needle in text, needle
