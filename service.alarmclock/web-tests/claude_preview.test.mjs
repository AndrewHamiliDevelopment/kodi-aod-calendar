import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installFakeDom } from './fake_dom.mjs';
import { STRIP_SAMPLES, DEFAULT_SAMPLE, STRIP_CAPTION, SEP } from '../resources/web/js/claude_strip_text.js';
import { STRIP, planStrip, stripControl, stripCss } from '../resources/web/js/claude_preview.js';
import { STAGE, scaleFor } from '../resources/web/js/preview.js';

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

test('the wording table has the six states, each with a label and a line that starts with "Claude:"', () => {
  assert.deepEqual(STRIP_SAMPLES.map((s) => s.id), ['needs_you', 'failed', 'working', 'idle', 'unknown', 'offline']);
  for (const sample of STRIP_SAMPLES) {
    assert.ok(sample.label.length > 5, sample.id);
    assert.match(sample.text, /^Claude: /, sample.id);
    assert.ok(['attention', 'problem', 'normal', 'quiet'].includes(sample.tone), sample.id);
  }
  assert.ok(Object.isFrozen(STRIP_SAMPLES) && Object.isFrozen(STRIP_SAMPLES[0]));
  assert.ok(STRIP_SAMPLES.some((s) => s.id === DEFAULT_SAMPLE));
});

test('the assumed wording of each state (to be aligned with the TV skin)', () => {
  const text = Object.fromEntries(STRIP_SAMPLES.map((s) => [s.id, s.text]));
  assert.equal(SEP, ' · ');
  assert.equal(text.needs_you, 'Claude: 1 needs you · 2 working');
  assert.equal(text.failed, 'Claude: 1 failed · 1 working');
  assert.equal(text.working, 'Claude: 3 working');
  assert.equal(text.idle, 'Claude: all idle');
  assert.equal(text.unknown, 'Claude: status unknown');
  assert.equal(text.offline, 'Claude: offline · check bridge settings');
});

test('"status unknown" never says idle, and offline says where to look', () => {
  const unknown = STRIP_SAMPLES.find((s) => s.id === 'unknown');
  assert.doesNotMatch(unknown.text, /idle/i);
  assert.match(STRIP_SAMPLES.find((s) => s.id === 'offline').text, /check bridge settings/);
});

test('the caption says the line is a sample', () => {
  assert.equal(STRIP_CAPTION, 'The Claude line in the preview is a sample: the TV shows the real counts.');
});

test('planStrip: each sample id gives its text and tone; null and unknown ids hide the line', () => {
  for (const sample of STRIP_SAMPLES) assert.deepEqual(planStrip(sample.id), { visible: true, text: sample.text, tone: sample.tone }, sample.id);
  for (const id of [null, undefined, '', 'nope', 7]) assert.equal(planStrip(id).visible, false, String(id));
});

test('stripControl: one label inside the stage, along the bottom, below the music band', () => {
  const control = stripControl(planStrip('needs_you'));
  assert.equal(control.kind, 'label');
  assert.equal(control.text, 'Claude: 1 needs you · 2 working');
  assert.ok(control.x >= 0 && control.x + control.w <= STAGE.w);
  assert.ok(control.y >= 1018 && control.y + control.h <= STAGE.h);       // the music band ends at y 1018
  assert.deepEqual({ x: control.x, y: control.y, w: control.w, h: control.h }, { x: STRIP.x, y: STRIP.y, w: STRIP.w, h: STRIP.h });
  assert.equal(stripControl(planStrip(null)), null);
  assert.equal(stripControl(null), null);
});

test('the tones are colours, and the quiet one is dimmed', () => {
  assert.equal(stripControl(planStrip('needs_you')).color, '#FFB000');
  assert.equal(stripControl(planStrip('offline')).color, '#F28B82');
  assert.equal(stripControl(planStrip('working')).opacity, 1);
  assert.equal(stripControl(planStrip('idle')).opacity, 0.75);
});

test('stripCss scales the label like every other preview control', () => {
  const scale = scaleFor(960);
  const item = stripCss(planStrip('working'), scale);
  assert.equal(item.text, 'Claude: 3 working');
  assert.equal(item.css.position, 'absolute');
  assert.equal(item.css.left, `${STRIP.x * scale}px`);
  assert.equal(item.css.fontSize, `${37 * scale}px`);
  assert.equal(item.css.whiteSpace, 'nowrap');
  assert.equal(stripCss(planStrip(null), scale), null);
});

async function rig() {
  const restore = installFakeDom();
  const { createClaudeSample } = await import('../resources/web/js/claude_sample.js');
  return { sample: createClaudeSample(), restore };
}

test('the sample element is hidden until it is given a state, and shows the text of each state', async () => {
  const { sample, restore } = await rig();
  try {
    assert.equal(sample.el.hidden, true);
    assert.equal(sample.el.getAttribute('aria-hidden'), 'true');
    for (const entry of STRIP_SAMPLES) {
      sample.set(entry.id, 0.5);
      assert.equal(sample.el.hidden, false, entry.id);
      assert.equal(sample.el.children[0].textContent, entry.text, entry.id);
      assert.equal(sample.el.children[0].style.left, `${STRIP.x * 0.5}px`, entry.id);
    }
    sample.set(null);
    assert.equal(sample.el.hidden, true);
    sample.set('working');
    sample.render(1);
    assert.equal(sample.el.children[0].style.left, `${STRIP.x}px`);
  } finally { restore(); }
});

async function viewRig() {
  const restore = installFakeDom();
  const { createPreviewView } = await import('../resources/web/js/preview_view.js');
  const view = createPreviewView({ fetchControls: async () => ({ controls: [] }), clock: () => new Date(2026, 10, 16, 6, 30, 5) });
  const box = view.el.childNodes[0];
  return { view, box, strip: box.childNodes[2], restore, caption: view.el.childNodes[4] };
}

test('the preview shows the sample line for a state, hides it for null, and says under the box that it is a sample', async () => {
  const r = await viewRig();
  try {
    assert.equal(r.strip.className, 'claude-band');
    assert.equal(r.strip.hidden, true);
    assert.equal(r.caption.hidden, true);
    assert.equal(r.caption.textContent, STRIP_CAPTION);
    for (const entry of STRIP_SAMPLES) {
      r.view.setClaude(entry.id);
      await settle();
      assert.equal(r.strip.hidden, false, entry.id);
      assert.equal(r.strip.children[0].textContent, entry.text, entry.id);
      assert.equal(r.caption.hidden, false, entry.id);
    }
    r.view.setClaude(null);
    assert.equal(r.strip.hidden, true);
    assert.equal(r.caption.hidden, true);
  } finally { r.restore(); }
});

test('the preview box names the samples it holds', async () => {
  const r = await viewRig();
  const label = () => r.box.getAttribute('aria-label');
  try {
    r.view.setDraft({ mode: 'analog', common: { background: { type: 'solid', value: '#000000' }, dim_level: 0 }, analog: {} });
    assert.equal(label(), 'Preview of the display');
    r.view.setClaude('working');
    assert.equal(label(), 'Preview of the display, with a sample of the Claude status line');
    r.view.setMusic({ aod_during_music: true, music_show_now_playing: true, music_show_cover_art: false });
    assert.equal(label(), 'Preview of the display, with a sample of the music band and a sample of the Claude status line');
    r.view.setClaude(null);
    assert.equal(label(), 'Preview of the display, with a sample of the music band');
    r.view.setMusic(null);
    assert.equal(label(), 'Preview of the display');
  } finally { r.restore(); }
});

test('the music band and the Claude line can both be on, and the band keeps its place before the dim layer', async () => {
  const r = await viewRig();
  try {
    r.view.setDraft({ mode: 'analog', common: { background: { type: 'solid', value: '#000000' }, dim_level: 0 }, analog: {} });
    r.view.setMusic({ aod_during_music: true, music_show_now_playing: true, music_show_cover_art: true });
    r.view.setClaude('offline');
    const names = r.box.childNodes.map((n) => n.className);
    assert.deepEqual(names, ['preview-bg', 'preview-stage', 'claude-band', 'music-band', 'preview-dim']);
    assert.equal(r.box.childNodes[3].hidden, false);
    assert.equal(r.box.childNodes[2].hidden, false);
  } finally { r.restore(); }
});

test('the sample files are plain modules: the wording lives in one file only', () => {
  const dir = fileURLToPath(new URL('../resources/web/js/', import.meta.url));
  const files = ['claude_preview.js', 'claude_sample.js', 'preview_view.js', 'claude_panel.js', 'claude_layout.js'];
  for (const name of files) {
    const text = readFileSync(dir + name, 'utf8');
    assert.equal(/Claude: (?:\d|all|status|offline)/.test(text), false, `${name} must not repeat the strip wording`);
  }
  assert.match(readFileSync(dir + 'claude_strip_text.js', 'utf8'), /ASSUMPTION/);
});
