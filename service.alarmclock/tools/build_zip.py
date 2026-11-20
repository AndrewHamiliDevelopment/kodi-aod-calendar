#!/usr/bin/env python3
"""Build the installable add-on zip: service.alarmclock-<version>.zip, one top-level folder `service.alarmclock/`.

    python service.alarmclock/tools/build_zip.py [--out dist]

The zip holds what Kodi needs at runtime and nothing else: no tests, web-tests, tools (generators, dev server and
spikes), caches, byte code, dev config or hidden files. The output is deterministic (sorted entries, fixed timestamps and
permissions), so two builds of the same tree are byte-identical. An existing zip of the same version is never
overwritten (FileExistsError), so older zips stay in the output folder for a rollback. The build refuses to run when the
version in addon.xml has no entry at the top of changelog.txt or when a required file is missing.

Standard library only; Python 3.8 compatible. This file lives in tools/ and is not part of the add-on zip.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

# Top-level directories that never ship.
EXCLUDED_TOP_DIRS = frozenset({"tests", "web-tests", "tools", "node_modules"})
# Top-level files that never ship (development configuration).
EXCLUDED_TOP_FILES = frozenset({"pytest.ini", "requirements-dev.txt"})
# Directory names excluded at any depth.
EXCLUDED_DIR_NAMES = frozenset({"__pycache__", ".pytest_cache", ".venv", "node_modules"})
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".orig", ".rej", ".swp", ".swo", "~")

# Files the add-on cannot work or be listed without (paths relative to the add-on dir).
REQUIRED_FILES = (
    "addon.xml",
    "changelog.txt",
    "LICENSE.txt",
    "icon.png",
    "fanart.jpg",
    "resources/settings.xml",
    "resources/sounds/default_alarm.wav",
    "resources/web/index.html",
    "resources/skins/Default/1080i/aod.xml",
)

ZIP_TIMESTAMP = (2026, 1, 1, 0, 0, 0)
_CHANGELOG_HEADER = re.compile(r"^v(?P<version>\S+)\s+\((?P<date>\d{4}-\d{2}-\d{2})\)\s*$")
_SAFE_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+~-]*$")


class BuildError(Exception):
    """The add-on cannot be packaged as it stands (message says why)."""


def addon_info(addon_dir):
    """Return (id, version) from addon.xml."""
    path = Path(addon_dir) / "addon.xml"
    if not path.is_file():
        raise BuildError("addon.xml not found in %s" % addon_dir)
    root = ET.parse(str(path)).getroot()
    addon_id, version = root.get("id"), root.get("version")
    if not addon_id or not version:
        raise BuildError("addon.xml has no id or version")
    if not _SAFE_VERSION.match(version):
        raise BuildError("addon.xml version %r is not usable in a file name" % version)
    return addon_id, version


def top_changelog_entry(addon_dir):
    """Return (version, date, lines): the first entry of changelog.txt; `lines` are the entry's lines after the header."""
    path = Path(addon_dir) / "changelog.txt"
    if not path.is_file():
        raise BuildError("changelog.txt not found in %s" % addon_dir)
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip()), None)
    match = _CHANGELOG_HEADER.match(lines[start]) if start is not None else None
    if not match:
        raise BuildError("changelog.txt must start with a header like 'v1.0.0 (2026-11-20)'")
    body = []
    for line in lines[start + 1:]:
        if _CHANGELOG_HEADER.match(line):
            break
        body.append(line.rstrip())
    return match.group("version"), match.group("date"), body


def news_from_changelog(addon_dir):
    """The text for addon.xml <news>: the top entry's header line and its feature bullets (up to the first blank line)."""
    version, date, body = top_changelog_entry(addon_dir)
    bullets = []
    for line in body:
        if not line.strip():
            if bullets:
                break
            continue
        bullets.append(line)
    return "\n".join(["v%s (%s)" % (version, date)] + bullets)


def _required_paths(addon_dir):
    required = list(REQUIRED_FILES)
    root = ET.parse(str(Path(addon_dir) / "addon.xml")).getroot()
    required += [e.get("library") for e in root.iter("extension") if e.get("library")]
    required += [e.text.strip() for e in root.iter() if e.tag in ("icon", "fanart") and e.text and e.text.strip()]
    seen, ordered = set(), []
    for rel in required:
        if rel not in seen:
            seen.add(rel)
            ordered.append(rel)
    return ordered


def _excluded_dir(name, at_top):
    return name.startswith(".") or name in EXCLUDED_DIR_NAMES or (at_top and name in EXCLUDED_TOP_DIRS)


def _excluded_file(name, at_top):
    return name.startswith(".") or name.endswith(EXCLUDED_SUFFIXES) or (at_top and name in EXCLUDED_TOP_FILES)


def collect_files(addon_dir):
    """Return [(relative posix path, absolute path)] of every file that ships, sorted by relative path."""
    base = os.path.abspath(str(addon_dir))
    found = []
    for dirpath, dirnames, filenames in os.walk(base):
        at_top = os.path.abspath(dirpath) == base
        dirnames[:] = sorted(d for d in dirnames if not _excluded_dir(d, at_top))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if _excluded_file(name, at_top) or os.path.islink(full) or not os.path.isfile(full):
                continue
            found.append((os.path.relpath(full, base).replace(os.sep, "/"), full))
    found.sort(key=lambda item: item[0])
    return found


def build_zip(addon_dir, out_dir):
    """Write <out_dir>/<id>-<version>.zip for the add-on in `addon_dir` and return its path.

    Raises BuildError when the changelog or a required file is missing, FileExistsError when that version's zip exists.
    """
    addon_dir = os.path.abspath(str(addon_dir))
    addon_id, version = addon_info(addon_dir)
    changelog_version = top_changelog_entry(addon_dir)[0]
    if changelog_version != version:
        raise BuildError("addon.xml is version %s but the top of changelog.txt is v%s: add a changelog entry for %s"
                         % (version, changelog_version, version))
    files = collect_files(addon_dir)
    shipped = set(rel for rel, _ in files)
    missing = [rel for rel in _required_paths(addon_dir) if rel not in shipped]
    if missing:
        raise BuildError("required file(s) missing from the add-on: %s" % ", ".join(missing))

    out_dir = os.path.abspath(str(out_dir))
    target = os.path.join(out_dir, "%s-%s.zip" % (addon_id, version))
    if os.path.exists(target):
        raise FileExistsError("%s already exists: bump the version in addon.xml (older zips are kept for rollback)" % target)
    os.makedirs(out_dir, exist_ok=True)

    partial = target + ".part"
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel, full in files:
                info = zipfile.ZipInfo("%s/%s" % (addon_id, rel), ZIP_TIMESTAMP)
                mode = 0o755 if os.stat(full).st_mode & 0o111 else 0o644
                info.create_system = 3
                info.external_attr = (0o100000 | mode) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(full, "rb") as handle:
                    zf.writestr(info, handle.read(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        if os.path.exists(target):          # lost a race with another build of the same version
            raise FileExistsError("%s already exists" % target)
        os.replace(partial, target)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return target


def main(argv=None):
    addon_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Build the installable add-on zip.")
    parser.add_argument("--out", default=str(addon_dir.parent / "dist"),
                        help="output folder (default: <repo>/dist); created if missing")
    args = parser.parse_args(argv)
    try:
        path = build_zip(str(addon_dir), args.out)
    except (BuildError, FileExistsError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
    total = sum(i.file_size for i in infos)
    print(path)
    print("size: %d bytes (%d bytes uncompressed)" % (os.path.getsize(path), total))
    counts = {}
    for info in infos:
        parts = info.filename.split("/")
        key = parts[1] + "/" if len(parts) > 2 else "(add-on root)"
        counts[key] = counts.get(key, 0) + 1
    print("files: %d (%s)" % (len(infos), ", ".join("%s %d" % (k, counts[k]) for k in sorted(counts))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
