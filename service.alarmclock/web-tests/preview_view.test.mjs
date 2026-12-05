// Drives the real createPreviewView with a minimal fake DOM: a crash in setDraft or setMusic (the shadowed `bg` variable
// once made the Display tab throw in every mode) fails here instead of in the browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installFakeDom } from './fake_dom.mjs';

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

async function rig(fetchControls = async () => ({ controls: [] })) {
  const restore = installFakeDom();
  const { createPreviewView } = await import('../resources/web/js/preview_view.js');
  const view = createPreviewView({ fetchControls, clock: () => new Date(2026, 10, 16, 6, 30, 5) });
  const box = view.el.childNodes[0];
  const [bg, stage, strip, band, dim] = box.childNodes;
  return { view, box, bg, stage, strip, band, dim, restore, caption: view.el.childNodes[1], covered: view.el.childNodes[2] };
}

const draftFor = (mode, background = { type: 'solid', value: '#102030' }, extra = {}) => ({
  mode,
  common: { background, dim_level: 0.25, show_next_alarm: true },
  digital: { time_format: '24h', show_seconds: true, show_date: true },
  analog: { face: 'classic', show_seconds: true, smooth_seconds: false, show_date: true, hand_color: '#FFFFFF' },
  calendar: { first_day: 'mon', week_numbers: true, mark_alarm_days: true, time_format: '24h' },
  custom: { template: 'freeform', params: {}, layers: [] },
  ...extra,
});

test('the box holds background, stage, the Claude line, the band and dim, in that order', async () => {
  const r = await rig();
  try {
    assert.deepEqual(r.box.childNodes.map((n) => n.className), ['preview-bg', 'preview-stage', 'claude-band', 'music-band', 'preview-dim']);
  } finally { r.restore(); }
});

for (const mode of ['digital', 'analog', 'calendar', 'custom']) {
  test(`setDraft in ${mode} mode does not throw and paints a solid background on the background element`, async () => {
    const r = await rig();
    try {
      r.view.setDraft(draftFor(mode));
      await settle();
      assert.equal(r.bg.style.backgroundColor, '#102030');
      assert.equal(r.bg.style.backgroundImage, 'none');
      assert.equal(r.dim.style.opacity, 0.25);
      assert.equal(r.stage.style.backgroundColor, undefined);     // the stage itself stays transparent
    } finally { r.restore(); }
  });

  test(`setDraft in ${mode} mode paints an uploaded image background`, async () => {
    const r = await rig();
    try {
      r.view.setDraft(draftFor(mode, { type: 'image', value: 'abc123' }));
      await settle();
      assert.equal(r.bg.style.backgroundImage, 'url("/api/media/abc123")');
      assert.equal(r.bg.style.backgroundSize, 'cover');
    } finally { r.restore(); }
  });
}

test('setDraft survives a draft without a background or common section', async () => {
  const r = await rig();
  try {
    r.view.setDraft({ mode: 'analog' });
    r.view.setDraft({ mode: 'digital', common: { background: null } });
    r.view.setDraft({ mode: 'calendar', common: { background: { type: 'solid', value: 'red' } } });
    await settle();
    assert.equal(r.bg.style.backgroundColor, '#000000');
  } finally { r.restore(); }
});

test('analog mode draws its controls on the stage and the music sample goes above it', async () => {
  const r = await rig();
  try {
    r.view.setDraft(draftFor('analog'));
    r.view.setMusic({ aod_during_music: true, music_show_now_playing: true, music_show_cover_art: true });
    assert.ok(r.stage.childNodes.length >= 4);
    assert.equal(r.band.hidden, false);
    assert.equal(r.band.nextSibling, r.dim);
    r.view.setMusic(null);
    assert.equal(r.band.hidden, true);
  } finally { r.restore(); }
});

test('custom mode with a picture over the band puts the band under the stage and shows the caption', async () => {
  const picture = { kind: 'image', x: 0, y: 0, w: 1920, h: 1080, texture: '/api/media/abc', align: 'fill', opacity: 1 };
  const r = await rig(async () => ({ controls: [picture] }));
  try {
    r.view.start();                       // controls fetched for custom mode are only taken while running
    r.view.setDraft(draftFor('custom'));
    r.view.setMusic({ aod_during_music: true, music_show_now_playing: true, music_show_cover_art: false });
    await settle();
    assert.equal(r.band.nextSibling, r.stage);
    assert.equal(r.caption.hidden, false);
    const covered = r.covered;
    assert.equal(covered.hidden, false);
    assert.equal(covered.textContent, 'In this layout a picture covers the music band on the TV.');
    r.view.setDraft(draftFor('analog'));
    assert.equal(r.band.nextSibling, r.dim);
    assert.equal(covered.hidden, true);
  } finally { r.view.stop(); r.restore(); }
});

test('calendar mode draws sample events in the feeds colours, in the chosen view, and says they are samples', async () => {
  const r = await rig();
  const eventsCaption = r.view.el.childNodes[3];
  const section = (extra) => ({ calendar: { first_day: 'mon', week_numbers: false, mark_alarm_days: false, time_format: '24h', show_seconds: false, feeds: [{ color: '#4FC3F7', enabled: true }], ...extra } });
  const texts = () => r.stage.childNodes.map((n) => n.textContent).filter(Boolean);
  const painted = (color) => r.stage.childNodes.filter((n) => n.style.backgroundColor === color);
  try {
    r.view.setDraft(draftFor('calendar', undefined, section({ view: 'month' })));
    assert.equal(eventsCaption.hidden, false);
    assert.match(eventsCaption.textContent, /samples/);
    assert.ok(painted('#4FC3F7').length > 0);
    assert.ok(texts().includes('November 2026'));
    assert.ok(texts().includes('06:30'));                               // show_seconds is off
    r.view.setDraft(draftFor('calendar', undefined, section({ view: 'day', show_seconds: true })));
    assert.ok(texts().includes('06:30:05'));
    assert.ok(texts().includes('Sample all-day event'));
    assert.ok(!texts().includes('November 2026'));
    r.view.setDraft(draftFor('calendar', undefined, section({ view: 'week', week_numbers: true })));
    assert.ok(texts().includes('Week 47'));                             // the week of Monday 16 November 2026
    assert.ok(texts().includes('16 \u2013 22 November'));
    assert.ok(texts().includes('All-day'));
    assert.ok(painted('#4FC3F7').length > 0);
    r.view.setDraft(draftFor('calendar', undefined, section({ feeds: [{ color: '#4FC3F7', enabled: false }] })));
    assert.equal(eventsCaption.hidden, true);                           // a feed that is off draws nothing
    assert.equal(painted('#4FC3F7').length, 0);
    r.view.setDraft(draftFor('calendar'));                              // a draft from before the feeds: no feeds, day view
    assert.equal(eventsCaption.hidden, true);
    r.view.setDraft(draftFor('analog', undefined, section({})));
    assert.equal(eventsCaption.hidden, true);
  } finally { r.restore(); }
});
