"""Task 22: the static web UI (resources/web): files referenced exist, nothing violates the CSP or the XSS rules,
the real server serves it with the right types and headers, and the Node test suite passes."""
from __future__ import annotations

import copy
import http.client
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from resources.lib import api, blobstore, config, media, sounds
from resources.lib.server import ApiServer, HTML_CSP, Router

ADDON = Path(__file__).resolve().parents[1]
WEB = ADDON / "resources" / "web"

# The same rules as web-tests/forbidden.test.mjs. The SVG namespace is an identifier, not a request.
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
EXTERNAL = re.compile(r"https?://", re.I)
RULES = {
    ".html": [
        ("inline <script> (needs src and no body)", re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.I)),
        ("<script> with a body", re.compile(r"<script\b[^>]*>\s*\S[^<]*</script>", re.I)),
        ("<style> block", re.compile(r"<style\b", re.I)),
        ("style attribute", re.compile(r"\sstyle\s*=", re.I)),
        ("inline event handler", re.compile(r"\son[a-z]+\s*=", re.I)),
        ("javascript: URL", re.compile(r"javascript:", re.I)),
        ("external resource", EXTERNAL),
        ("protocol-relative URL", re.compile(r"""(?:src|href)\s*=\s*["']//""", re.I)),
        ("<iframe>/<object>/<embed>", re.compile(r"<(?:iframe|object|embed)\b", re.I)),
    ],
    ".js": [
        ("innerHTML / outerHTML", re.compile(r"\b(?:inner|outer)HTML\b")),
        ("insertAdjacentHTML", re.compile(r"insertAdjacentHTML")),
        ("createContextualFragment", re.compile(r"createContextualFragment")),
        ("document.write", re.compile(r"document\s*\.\s*write")),
        ("eval", re.compile(r"\beval\s*\(")),
        ("new Function", re.compile(r"\bnew\s+Function\b")),
        ("string timers", re.compile(r"""\bset(?:Timeout|Interval)\s*\(\s*["'`]""")),
        ("setAttribute style", re.compile(r"""setAttribute\s*\(\s*["']style["']""")),
        ("setAttribute on*", re.compile(r"""setAttribute\s*\(\s*["']on""", re.I)),
        ("cssText", re.compile(r"\.cssText\b")),
        ("string assigned to .style", re.compile(r"""\.style\s*=\s*['"`]""")),
        ("bare Function() call", re.compile(r"(?<!new )\bFunction\s*\(")),
        ("protocol-relative URL", re.compile(r"""["'`]//[^\s"'`]""")),
        ("srcdoc", re.compile(r"\bsrcdoc\b")),
        ("javascript: URL", re.compile(r"javascript:", re.I)),
        ("external URL", EXTERNAL),
        ("password in web storage", re.compile(r"(?:local|session)Storage[^;\n]*password", re.I)),
    ],
    ".css": [
        ("@import", re.compile(r"@import", re.I)),
        ("external URL", EXTERNAL),
        ("url() with a scheme", re.compile(r"""url\(\s*["']?[a-z]+:""", re.I)),
        ("protocol-relative url()", re.compile(r"""url\(\s*["']?//""", re.I)),
        ("expression()", re.compile(r"expression\s*\(", re.I)),
    ],
}


def scan(path: Path, text: str):
    text = text.replace(SVG_NAMESPACE, "")
    return ["%s: %s" % (path.relative_to(WEB), label) for label, rule in RULES.get(path.suffix, []) if rule.search(text)]


def web_files():
    return sorted(p for p in WEB.rglob("*") if p.is_file())


def test_the_scanner_flags_what_it_should():
    bad = {
        "a.html": ['<script>x()</script>', '<div style="x:y">', '<button onclick="x()">', '<style>a{}</style>',
                   '<script src="//cdn.example/x.js"></script>'],
        "a.js": ["el.innerHTML = x", "document.write(x)", 'el.setAttribute("style", "x")', 'fetch("http://x")', "eval(x)"],
        "a.css": ['@import "x.css"', "a{background:url(https://x/y.png)}"],
    }
    for name, samples in bad.items():
        for sample in samples:
            assert scan(WEB / name, sample), sample
    more = {
        "a.js": ['el.style = "color: red"', "el.style = 'color: red'", 'const f = Function("return 1")',
                 'x = window.Function ("return 1")', 'fetch("//evil.example/x")', "img.src = '//evil.example/x.png'"],
        "a.css": ["a{background:url(//evil.example/x.png)}", 'a{background:url("//evil.example/x.png")}'],
    }
    for name, samples in more.items():
        for sample in samples:
            assert scan(WEB / name, sample), sample
    assert not scan(WEB / "a.js", "path.includes('//'); el.style.left = '1px'; typeof fn === 'function'")
    assert not scan(WEB / "a.html", '<script type="module" src="js/app.js"></script>')
    assert not scan(WEB / "a.js", 'el.style.left = "1px"; el.textContent = x;')


def test_every_web_file_passes_the_csp_and_xss_scan():
    files = web_files()
    assert len(files) >= 10
    problems = []
    for path in files:
        problems += scan(path, path.read_text(encoding="utf-8"))
    assert problems == []


def test_index_html_references_exist_and_are_same_origin():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)\s*=\s*"([^"#]+)"', html)
    assert "js/app.js" in refs and "css/app.css" in refs
    # the one data: reference allowed is the empty favicon (it stops the browser asking for /favicon.ico); the CSP img-src allows data:
    assert '<link rel="icon" href="data:,">' in html
    for ref in [r for r in refs if r != "data:,"]:
        assert not ref.startswith("/") and ":" not in ref, ref
        assert (WEB / ref).is_file(), ref
    assert 'name="viewport"' in html and 'type="module"' in html


def test_every_static_module_import_resolves():
    """Relative imports in js/ point at files that exist (a typo would only show in the browser otherwise)."""
    pattern = re.compile(r"""(?:from|import)\s*\(?\s*['"](\.[^'"]+)['"]""")
    for path in (WEB / "js").glob("*.js"):
        for ref in pattern.findall(path.read_text(encoding="utf-8")):
            assert (path.parent / ref).is_file(), "%s imports missing %s" % (path.name, ref)


def test_every_dynamic_and_static_import_resolves_including_tab_loaders():
    """The tab registry's import('./x.js') loaders are covered by the pattern above; check them by name as well."""
    tabs = (WEB / "js" / "tabs.js").read_text(encoding="utf-8")
    loaders = re.findall(r"import\('\./([a-z_]+\.js)'\)", tabs)
    assert set(loaders) >= {"alarms.js", "sounds.js", "playback_options.js", "display.js"}
    for name in loaders:
        assert (WEB / "js" / name).is_file(), name


def test_only_the_object_url_holder_creates_blob_urls():
    """createObjectURL lives in object_url.js only; its revoke behaviour is tested in web-tests/object_url.test.mjs."""
    for path in (WEB / "js").glob("*.js"):
        text = path.read_text(encoding="utf-8")
        if path.name == "object_url.js":
            assert "createObjectURL" in text and "revokeObjectURL" in text
        else:
            assert "createObjectURL" not in text, path.name


# ---------------------------------------------------------------- the JS limits equal the server's

def _js_limits():
    script = ("import * as l from './resources/web/js/limits.js';"
              "console.log(JSON.stringify({BOUNDS: l.BOUNDS, DEFAULT_ALARM: l.DEFAULT_ALARM, SOUND_LIMITS: l.SOUND_LIMITS,"
              "IMAGE_LIMITS: l.IMAGE_LIMITS, IMAGE_TARGET: l.IMAGE_TARGET, ASCII_PREFIX: l.ASCII_PREFIX, LABEL_MAX: l.LABEL_MAX, NAME_MAX: l.NAME_MAX, MAX_ALARMS: l.MAX_ALARMS,"
              "TEST: l.TEST_RETRY_DEFAULT_S}));")
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(ADDON), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")


@needs_node
def test_js_default_alarm_equals_config_new_alarm():
    expected = config.new_alarm()
    del expected["id"]
    assert _js_limits()["DEFAULT_ALARM"] == expected


@needs_node
def test_js_numeric_limits_equal_the_servers():
    js = _js_limits()
    assert js["BOUNDS"] == {
        "snooze_minutes": {"min": 1, "max": config.MAX_SNOOZE_MINUTES},
        "max_snoozes": {"min": 0, "max": config.MAX_SNOOZES},
        "auto_stop_minutes": {"min": 1, "max": config.MAX_AUTO_STOP_MINUTES},
        "ramp_seconds": {"min": 0, "max": config.MAX_RAMP_SECONDS},
        "volume": {"min": 0, "max": 100},
        "grace_minutes": {"min": 0, "max": config.MAX_GRACE_MINUTES},
    }
    assert js["MAX_ALARMS"] == api.MAX_ALARMS
    assert js["TEST"] == int(api.TEST_INTERVAL)
    assert js["NAME_MAX"] == blobstore.MAX_NAME_CHARS
    sound = js["SOUND_LIMITS"]
    assert (sound["maxBytes"], sound["totalBytes"], sound["minBytes"]) == (
        sounds.MAX_SOUND_BYTES, sounds.MAX_TOTAL_SOUND_BYTES, sounds.MIN_SOUND_BYTES)
    from resources.lib import api_uploads
    assert sound["extensions"] == list(api_uploads.SOUND_EXTS)
    assert set(sound["acceptedTypes"]) == set(api_uploads.SOUND_CONTENT_TYPES)
    for ext, ctype in sound["typeByExtension"].items():
        assert api_uploads.TYPE_BY_EXT[ext] == ctype
    assert js["IMAGE_LIMITS"] == {"maxBytes": media.MAX_IMAGE_BYTES, "totalBytes": media.MAX_TOTAL_MEDIA_BYTES,
                                  "minBytes": media.MIN_IMAGE_BYTES, "maxSide": media.MAX_IMAGE_SIDE,
                                  "maxPixels": media.MAX_IMAGE_PIXELS}
    # the browser shrinks photos to the TV's size: that must be acceptable to the server, and never an upscale of 4K sources
    target = js["IMAGE_TARGET"]
    assert target == {"w": 1920, "h": 1080}
    assert target["w"] <= media.MAX_IMAGE_SIDE and target["h"] <= media.MAX_IMAGE_SIDE
    assert target["w"] * target["h"] <= media.MAX_IMAGE_PIXELS
    assert js["ASCII_PREFIX"] == "ascii-"


def _form_samples():
    result = subprocess.run(["node", str(ADDON / "web-tests" / "form_samples.mjs")], cwd=str(ADDON), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _accepted_by_server(alarm):
    try:
        config.validate({"alarms": [dict(alarm, id="sample-id")]})
    except config.ConfigError:
        return False
    return True


@needs_node
def test_form_to_alarm_output_is_accepted_by_the_server_validator():
    samples = _form_samples()
    assert samples["withId"] == "keep"
    assert len(samples["valid"]) >= 20
    for sample in samples["valid"]:
        assert "id" not in sample["alarm"], sample["name"]
        assert _accepted_by_server(sample["alarm"]), sample["name"]
        assert sample["jsErrors"] == [], sample["name"]


@needs_node
def test_the_next_out_of_bound_value_is_rejected_by_both_the_server_and_the_js_validator():
    samples = _form_samples()
    assert len(samples["invalid"]) >= 14
    for sample in samples["invalid"]:
        assert not _accepted_by_server(sample["alarm"]), sample["name"]
        assert sample["jsErrors"], sample["name"]


@needs_node
def test_the_label_limit_is_the_servers():
    assert _js_limits()["LABEL_MAX"] == 100
    assert config.validate({"alarms": [config.new_alarm(label="x" * 100)]})
    with pytest.raises(config.ConfigError):
        config.validate({"alarms": [config.new_alarm(label="x" * 101)]})


def _js_calendar_limits():
    script = ("import * as c from './resources/web/js/calendar_model.js';"
              "console.log(JSON.stringify({MAX_FEEDS: c.MAX_FEEDS, NAME_MAX: c.NAME_MAX, URL_MAX: c.URL_MAX, POLL: c.POLL,"
              "RESERVED_COLOR: c.RESERVED_COLOR, PALETTE: c.PALETTE, VIEWS: c.VIEWS, DEFAULT_VIEW: c.DEFAULT_VIEW}));")
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(ADDON), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_js_calendar_feed_limits_and_palette_equal_the_servers():
    js = _js_calendar_limits()
    assert js["MAX_FEEDS"] == config.MAX_FEEDS
    assert js["NAME_MAX"] == config.MAX_FEED_NAME
    assert js["URL_MAX"] == config.MAX_FEED_URL
    assert js["POLL"] == {"min": config.MIN_POLL_MINUTES, "max": config.MAX_POLL_MINUTES, "default": config.DEFAULT_POLL_MINUTES}
    assert js["RESERVED_COLOR"] == config.RESERVED_COLOR
    assert js["PALETTE"] == list(config.FEED_PALETTE)
    assert [view for view, _label in js["VIEWS"]] == ["day", "week", "month"]
    for view, _label in js["VIEWS"]:            # every view the page offers is one the server accepts
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["aod"]["calendar"]["view"] = view
        assert config.validate(cfg)["aod"]["calendar"]["view"] == view
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["aod"]["calendar"]["view"] = "year"
    with pytest.raises(config.ConfigError):
        config.validate(cfg)
    assert js["DEFAULT_VIEW"] == config.DEFAULT_CONFIG["aod"]["calendar"]["view"]


# ---------------------------------------------------------------- fixtures and the Custom panel

TEMPLATES_FIXTURE = ADDON / "web-tests" / "fixtures" / "templates.json"


def write_templates_fixture():
    """Regenerate the describe() fixture the Node tests use:  REGENERATE_FIXTURES=1 pytest tests/test_web_assets.py -k templates"""
    from resources.lib.aod import templates
    TEMPLATES_FIXTURE.write_text(json.dumps(templates.describe(), indent=2) + "\n", encoding="utf-8")


def test_the_templates_fixture_equals_the_servers_describe_output():
    import os
    from resources.lib.aod import templates
    if os.environ.get("REGENERATE_FIXTURES"):
        write_templates_fixture()
    recorded = json.loads(TEMPLATES_FIXTURE.read_text(encoding="utf-8"))
    assert recorded == templates.describe(), "web-tests/fixtures/templates.json is stale: run with REGENERATE_FIXTURES=1"


def test_the_custom_panel_modules_are_small_and_display_js_only_hooks_in():
    for name in ("custom.js", "custom_form.js", "custom_model.js", "ascii.js", "ascii_editor.js", "images.js", "media_model.js",
                 "media_picker.js", "media_upload.js"):
        lines = (WEB / "js" / name).read_text(encoding="utf-8").count("\n")
        assert lines <= 400, "%s has %d lines" % (name, lines)
    display = (WEB / "js" / "display.js").read_text(encoding="utf-8")
    assert "createCustomPanel" in display and "paramField" not in display


# ---------------------------------------------------------------- the music section (Task 24b-2)

MUSIC_MODULES = ("music_model.js", "music_preview.js", "music_sample.js", "music_panel.js")


def _js_music():
    script = ("import * as m from './resources/web/js/music_model.js';"
              "import * as p from './resources/web/js/music_preview.js';"
              "console.log(JSON.stringify({KEYS: m.MUSIC_KEYS, DEFAULTS: m.MUSIC_DEFAULTS, BAND: p.BAND, CHARS: p.TEXT_MAX_CHARS}));")
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(ADDON), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_js_music_keys_and_defaults_equal_the_servers():
    from resources.lib.aod import music_settings
    js = _js_music()
    assert js["KEYS"] == list(music_settings.MusicSettings.KEYS)
    assert js["DEFAULTS"] == music_settings.DEFAULTS
    assert list(js["DEFAULTS"]) == js["KEYS"]


@needs_node
def test_js_music_band_geometry_equals_the_skin_and_the_band_module():
    from resources.lib.aod import music_band
    js = _js_music()
    assert js["CHARS"] == music_band.TEXT_MAX_CHARS
    band = js["BAND"]
    assert band["cover"] == {"x": music_band.COVER_LEFT, "y": music_band.COVER_TOP, "size": music_band.COVER_SIZE}
    assert band["textLeftWithCover"] == music_band.TEXT_LEFT_WITH_COVER and band["textLeft"] == music_band.TEXT_LEFT
    assert band["textWidth"] == music_band.TEXT_WIDTH and band["lineHeight"] == music_band.LINE_HEIGHT
    assert (band["titleTop"], band["lineTop"]) == (music_band.TITLE_TOP, music_band.LINE_TOP)
    xml = (ADDON / "resources" / "skins" / "Default" / "1080i" / "aod.xml").read_text(encoding="utf-8")
    group = xml[xml.index('<control type="group" id="9400">'):xml.index('<control type="image" id="9004">')]
    for control, left, top, width, height in (("9401", 96, 930, 80, 80), ("9402", 196, 930, 460, 44), ("9403", 196, 974, 460, 44)):
        block = group[group.index('id="%s"' % control):]
        for tag, value in (("left", left), ("top", top), ("width", width), ("height", height)):
            assert "<%s>%d</%s>" % (tag, value, tag) in block.split("</control>")[0], (control, tag)


def test_the_music_modules_exist_are_small_and_display_js_only_hooks_in():
    for name in MUSIC_MODULES:
        lines = (WEB / "js" / name).read_text(encoding="utf-8").count("\n")
        assert lines <= 400, "%s has %d lines" % (name, lines)
    display = (WEB / "js" / "display.js").read_text(encoding="utf-8")
    assert "createMusicPanel" in display and "leaveMessage" in display and "api/music" not in display
    assert display.count("\n") <= 480, "display.js must stay a thin hook, it has %d lines" % display.count("\n")
    view = (WEB / "js" / "preview_view.js").read_text(encoding="utf-8")
    assert "createMusicSample" in view
    assert "/api/music" in (WEB / "js" / "music_panel.js").read_text(encoding="utf-8")


def test_the_music_section_needs_no_change_to_index_html():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "music" not in html.lower()          # it is built by js/music_panel.js inside the Display tab
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    assert "music-band" in css and "music-tag" not in css


CLAUDE_MODULES = ("claude_model.js", "claude_errors.js", "claude_status_text.js", "claude_refresh.js", "claude_token.js",
                  "claude_form.js", "claude_status_view.js", "claude_test.js", "claude_layout.js", "claude_panel.js",
                  "claude_strip_text.js", "claude_preview.js", "claude_sample.js")


def test_the_claude_modules_exist_are_small_and_display_js_only_hooks_in():
    for name in CLAUDE_MODULES:
        lines = (WEB / "js" / name).read_text(encoding="utf-8").count("\n")
        assert lines <= 400, "%s has %d lines" % (name, lines)
    display = (WEB / "js" / "display.js").read_text(encoding="utf-8")
    assert "createClaudePanel" in display and "api/claude-bridge" not in display
    assert display.count("\n") <= 480, "display.js must stay a thin hook, it has %d lines" % display.count("\n")
    view = (WEB / "js" / "preview_view.js").read_text(encoding="utf-8")
    assert "createClaudeSample" in view and "STRIP_CAPTION" in view
    assert "/api/claude-bridge" in (WEB / "js" / "claude_panel.js").read_text(encoding="utf-8")


def test_the_claude_panel_needs_no_change_to_index_html_and_never_stores_the_token():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "claude" not in html.lower()          # it is built by js/claude_panel.js inside the Display tab
    for name in CLAUDE_MODULES:
        text = (WEB / "js" / name).read_text(encoding="utf-8")
        assert not re.search(r"(?:local|session)Storage|document\.cookie|console\.", text), name
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    assert "claude-band" in css and "claude-status" in css


def test_the_sample_is_marked_outside_the_preview_box():
    """No overlay element may sit on the preview (it hides clock digits in custom layouts and is not on the device):
    the box holds exactly stage, band, dim, and a caption under the box says the band is a sample."""
    sample = (WEB / "js" / "music_sample.js").read_text(encoding="utf-8")
    assert "music-tag" not in sample and "music sample" not in sample
    view = (WEB / "js" / "preview_view.js").read_text(encoding="utf-8")
    assert "stage, band.el, dim)" in view
    assert "SAMPLE_CAPTION" in view and "music-caption" in view


# ---------------------------------------------------------------- login width, error texts, input contrast (final wave)

def _css_rule_blocks(css: str, selector_part: str):
    """The declaration blocks of every rule whose selector list contains `selector_part`."""
    return [m.group(2) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css) if selector_part in m.group(1)]


def test_visually_hidden_wins_over_the_text_input_rule():
    """The login form's hidden username input is `input.visually-hidden[type=text]`; `input[type="text"]` (width 100%,
    padding, min-height) is more specific than a lone class, so the hidden-input rule must carry !important
    declarations or the login page scrolls sideways at every width."""
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    blocks = _css_rule_blocks(css, ".visually-hidden")
    assert blocks, "no .visually-hidden rule"
    body = " ".join(blocks)
    for prop in ("width", "height", "min-height", "margin", "padding", "border", "clip", "position"):
        assert re.search(r"(?<![\w-])%s\s*:[^;]*!important" % re.escape(prop), body), prop
    assert 'input.visually-hidden[type="text"]' in css                 # at least the specificity of `input[type="text"]`
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<input class="visually-hidden" type="text"', html)


def _docstring_codes(path: Path):
    """Error codes named in a module docstring: `code` after a status number, `code` (NNN, and the lists of the
    `errors:` paragraph of api_uploads and the `Codes:` paragraph of server."""
    import ast
    doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    code = r"`([a-z]+(?:_[a-z]+)*)`"
    found = set(re.findall(r"\b\d{3}\s+" + code, doc))
    found |= set(re.findall(code + r"\s*\(\d{3}", doc))
    for start, end in (("Codes:", "Route existence"), ("errors:", "Serving:")):
        if start in doc and end in doc:
            found |= set(re.findall(code, doc.split(start, 1)[1].split(end, 1)[0]))
    return found


# codes a browser never triggers through the web UI, or that the generic status text already explains
UNMAPPED_ON_PURPOSE = frozenset({"range_not_satisfiable", "uri_too_long", "headers_too_large", "not_implemented", "internal"})


def test_every_server_error_code_in_the_docstrings_has_a_friendly_text():
    errors_js = (WEB / "js" / "errors.js").read_text(encoding="utf-8")
    table = errors_js.split("export const ERROR_TEXT = {", 1)[1].split("\n};", 1)[0]
    mapped = set(re.findall(r"^  ([a-z_]+):", table, re.M))
    assert {"unauthorized", "bad_host", "storage_full", "service_unavailable"} <= mapped
    named = set()
    for name in ("server.py", "api.py", "api_uploads.py"):
        codes = _docstring_codes(ADDON / "resources" / "lib" / name)
        assert codes, name
        named |= codes
    assert {"bad_host", "storage_full", "unsupported_media_type", "method_not_allowed", "port_failed"} <= named
    assert sorted((named - mapped) - UNMAPPED_ON_PURPOSE) == []
    assert UNMAPPED_ON_PURPOSE <= named                                   # the allow-list holds no stale entries


def test_the_status_codes_the_server_maps_have_a_code_in_the_table_or_the_allow_list():
    """server.py's status -> code table (the code of an error that names none) is covered the same way."""
    from resources.lib import server
    errors_js = (WEB / "js" / "errors.js").read_text(encoding="utf-8")
    table = errors_js.split("export const ERROR_TEXT = {", 1)[1].split("\n};", 1)[0]
    mapped = set(re.findall(r"^  ([a-z_]+):", table, re.M))
    assert sorted(set(server._STATUS_CODES.values()) - mapped - UNMAPPED_ON_PURPOSE) == []


def test_scroll_clearance_and_the_favicon_are_wired_into_the_shell():
    app = (WEB / "js" / "app.js").read_text(encoding="utf-8")
    assert "trackClearance" in app and "unauthorizedNotice" in app
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    assert "scroll-padding-top: var(--scroll-pad-top" in css and "scroll-padding-bottom: var(--scroll-pad-bottom" in css
    assert "--border-input" in css


# ---------------------------------------------------------------- served by the real server

@pytest.fixture
def served():
    before = set(threading.enumerate())
    server = ApiServer(host="127.0.0.1", port=0, password="pw", web_root=str(WEB),
                       builtin_root=str(ADDON / "resources" / "media"), router=Router(), poll_interval=0.01)
    server.start()
    yield server
    server.stop()
    deadline = time.time() + 3
    while time.time() < deadline:
        leaked = [t for t in threading.enumerate() if t not in before and t.is_alive()]
        if not leaked:
            break
        time.sleep(0.02)
    assert not leaked, "leaked threads: %r" % leaked


def fetch(server, path):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        return r.status, r.msg, r.read()
    finally:
        conn.close()


def test_server_serves_the_ui_with_types_and_csp(served):
    status, headers, body = fetch(served, "/")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert headers["Content-Security-Policy"] == HTML_CSP
    assert b"js/app.js" in body
    status, headers, body = fetch(served, "/css/app.css")
    assert status == 200 and headers["Content-Type"].startswith("text/css")
    status, headers, body = fetch(served, "/js/app.js")
    assert status == 200 and headers["Content-Type"].startswith("text/javascript")
    assert b"import" in body
    for rel in ("preview.js", "display.js", "api.js", "status.js", "tabs.js", "alarms.js", "alarm_form.js", "alarm_editor.js",
                "sounds.js", "playback_options.js", "limits.js", "upload.js", "custom.js", "custom_form.js", "custom_model.js",
                "ascii.js", "ascii_editor.js", "images.js", "media_model.js", "media_picker.js", "media_upload.js",
                "music_model.js", "music_preview.js", "music_sample.js", "music_panel.js", *CLAUDE_MODULES):
        status, headers, _ = fetch(served, "/js/" + rel)
        assert status == 200 and headers["Content-Type"].startswith("text/javascript"), rel


def test_the_ui_needs_no_login_but_the_builtin_images_are_served(served):
    assert fetch(served, "/")[0] == 200
    assert fetch(served, "/builtin/analog/classic/dial.png")[0] == 200


# ---------------------------------------------------------------- the Node suite

@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH, so the JS tests (web-tests/) cannot run here")
def test_node_suite_passes():
    result = subprocess.run(["node", "--test", "web-tests/"], cwd=str(ADDON), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
