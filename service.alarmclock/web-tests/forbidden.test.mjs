// Scans every file of the web UI for constructs the Content-Security-Policy (or the XSS rules) forbid, so later tasks
// stay compliant. The same rules are mirrored in tests/test_web_assets.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join, extname, relative } from 'node:path';

const ROOT = fileURLToPath(new URL('../resources/web', import.meta.url));

export function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir).sort()) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
}

const EXTERNAL = /https?:\/\//i;
const RULES = {
  '.html': [
    ['inline <script> (needs src and no body)', /<script\b(?![^>]*\bsrc=)[^>]*>/i],
    ['<script> with a body', /<script\b[^>]*>\s*\S[^<]*<\/script>/i],
    ['<style> block', /<style\b/i],
    ['style attribute', /\sstyle\s*=/i],
    ['inline event handler', /\son[a-z]+\s*=/i],
    ['javascript: URL', /javascript:/i],
    ['external resource', EXTERNAL],
    ['protocol-relative URL', /(?:src|href)\s*=\s*["']\/\//i],
    ['<iframe>/<object>/<embed>', /<(?:iframe|object|embed)\b/i],
  ],
  '.js': [
    ['innerHTML / outerHTML', /\b(?:inner|outer)HTML\b/],
    ['insertAdjacentHTML', /insertAdjacentHTML/],
    ['createContextualFragment', /createContextualFragment/],
    ['document.write', /document\s*\.\s*write/],
    ['eval', /\beval\s*\(/],
    ['new Function', /\bnew\s+Function\b/],
    ['string timers', /\bset(?:Timeout|Interval)\s*\(\s*["'`]/],
    ['setAttribute style', /setAttribute\s*\(\s*["']style["']/],
    ['setAttribute on*', /setAttribute\s*\(\s*["']on/i],
    ['cssText', /\.cssText\b/],
    ['string assigned to .style', /\.style\s*=\s*['"`]/],
    ['bare Function() call', /(?<!new )\bFunction\s*\(/],
    ['protocol-relative URL', /["'`]\/\/[^\s"'`]/],
    ['srcdoc', /\bsrcdoc\b/],
    ['javascript: URL', /javascript:/i],
    ['external URL', EXTERNAL],
    ['password in web storage', /(?:local|session)Storage[^;\n]*password/i],
  ],
  '.css': [
    ['@import', /@import/i],
    ['external URL', EXTERNAL],
    ['url() with a scheme', /url\(\s*["']?[a-z]+:/i],
    ['protocol-relative url()', /url\(\s*["']?\/\//i],
    ['expression()', /expression\s*\(/i],
  ],
};

// The SVG namespace is an identifier, not a request: it is the one URL-looking string allowed.
const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';

export function scan(path, rawText) {
  const text = rawText.split(SVG_NAMESPACE).join('');
  const problems = [];
  for (const [label, re] of RULES[extname(path)] || []) {
    if (re.test(text)) problems.push(`${relative(ROOT, path)}: ${label}`);
  }
  return problems;
}

test('the scanner flags what it should', () => {
  assert.ok(scan('a.html', '<script>x()</script>').length);
  assert.ok(scan('a.html', '<div style="x:y">').length);
  assert.ok(scan('a.html', '<button onclick="x()">').length);
  assert.ok(scan('a.html', '<style>a{}</style>').length);
  assert.ok(scan('a.html', '<script src="//cdn.example/x.js"></script>').length);
  assert.ok(scan('a.js', 'el.innerHTML = x').length);
  assert.ok(scan('a.js', 'document.write(x)').length);
  assert.ok(scan('a.js', 'el.setAttribute("style", "x")').length);
  assert.ok(scan('a.js', 'fetch("http://x")').length);
  assert.ok(scan('a.css', '@import "x.css"').length);
  assert.ok(scan('a.js', 'el.style = "color: red"').length);
  assert.ok(scan('a.js', "el.style = 'color: red'").length);
  assert.ok(scan('a.js', 'const f = Function("return 1")').length);
  assert.ok(scan('a.js', 'x = window.Function ("return 1")').length);
  assert.ok(scan('a.js', 'fetch("//evil.example/x")').length);
  assert.ok(scan('a.js', "img.src = '//evil.example/x.png'").length);
  assert.ok(scan('a.css', 'a{background:url(//evil.example/x.png)}').length);
  assert.ok(scan('a.css', 'a{background:url("//evil.example/x.png")}').length);
  assert.deepEqual(scan('a.js', "path.includes('//'); el.style.left = '1px'; typeof fn === 'function'"), []);
  assert.deepEqual(scan('a.html', '<script type="module" src="js/app.js"></script>'), []);
  assert.deepEqual(scan('a.js', 'el.style.left = "1px"; el.textContent = x'), []);
});

test('every web UI file passes the CSP and XSS scan', () => {
  const files = walk(ROOT);
  assert.ok(files.length >= 5);
  const problems = files.flatMap((f) => scan(f, readFileSync(f, 'utf8')));
  assert.deepEqual(problems, []);
});

test('index.html loads only same-origin files that exist', () => {
  const html = readFileSync(join(ROOT, 'index.html'), 'utf8');
  const refs = [...html.matchAll(/(?:src|href)\s*=\s*"([^"#]+)"/g)].map((m) => m[1]);
  assert.ok(refs.includes('js/app.js') && refs.includes('css/app.css'));
  // the one data: reference allowed is the empty favicon (it stops the browser asking for /favicon.ico); the CSP img-src allows data:
  assert.ok(html.includes('<link rel="icon" href="data:,">'));
  for (const ref of refs.filter((r) => r !== 'data:,')) {
    assert.ok(!ref.startsWith('/') && !ref.includes(':'), ref);
    assert.ok(statSync(join(ROOT, ref)).isFile(), ref);
  }
  assert.match(html, /<meta name="viewport" content="width=device-width, initial-scale=1"/);
});

test('only object_url.js creates blob URLs (its revoke behaviour is tested in object_url.test.mjs)', () => {
  for (const f of walk(ROOT).filter((n) => extname(n) === '.js')) {
    const text = readFileSync(f, 'utf8');
    if (f.endsWith('object_url.js')) assert.ok(text.includes('createObjectURL') && text.includes('revokeObjectURL'));
    else assert.ok(!text.includes('createObjectURL'), relative(ROOT, f));
  }
});

test('no module builds markup from server text or toISOString dates', () => {
  for (const f of walk(ROOT).filter((n) => extname(n) === '.js')) {
    const text = readFileSync(f, 'utf8');
    assert.ok(!/toISOString\s*\(/.test(text), `${relative(ROOT, f)}: toISOString`);
    assert.ok(!/new Date\(\s*['"`]\d{4}-/.test(text), `${relative(ROOT, f)}: new Date('YYYY-MM-DD')`);
  }
});
