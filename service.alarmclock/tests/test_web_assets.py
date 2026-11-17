"""Task 22: the static web UI (resources/web): files referenced exist, nothing violates the CSP or the XSS rules,
the real server serves it with the right types and headers, and the Node test suite passes."""
from __future__ import annotations

import http.client
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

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
    for ref in refs:
        assert not ref.startswith("/") and ":" not in ref, ref
        assert (WEB / ref).is_file(), ref
    assert 'name="viewport"' in html and 'type="module"' in html


def test_every_static_module_import_resolves():
    """Relative imports in js/ point at files that exist (a typo would only show in the browser otherwise)."""
    pattern = re.compile(r"""(?:from|import)\s*\(?\s*['"](\.[^'"]+)['"]""")
    for path in (WEB / "js").glob("*.js"):
        for ref in pattern.findall(path.read_text(encoding="utf-8")):
            assert (path.parent / ref).is_file(), "%s imports missing %s" % (path.name, ref)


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
    for rel in ("preview.js", "display.js", "api.js", "status.js", "tabs.js"):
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
