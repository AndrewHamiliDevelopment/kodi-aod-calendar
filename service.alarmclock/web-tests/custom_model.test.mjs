import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  formModel, pickParams, staleKeys, paramsAreDefault, defaultsOf, roughPosition, describeLayer, templateChoices, isFreeform, findTemplate,
} from '../resources/web/js/custom_model.js';

const TEMPLATES = JSON.parse(readFileSync(new URL('./fixtures/templates.json', import.meta.url), 'utf8'));
const by = (name) => TEMPLATES.find((t) => t.name === name);

test('the recorded describe() fixture has the six templates', () => {
  assert.deepEqual(TEMPLATES.map((t) => t.name), ['clock', 'clock_date', 'image_clock', 'ascii_clock', 'split', 'corner']);
  for (const t of TEMPLATES) assert.ok(t.label && t.params.length, t.name);
});

test('formModel builds one control per param, with defaults when nothing is stored', () => {
  for (const t of TEMPLATES) {
    const model = formModel(t, {});
    assert.deepEqual(model.map((c) => c.key), t.params.map((p) => p.key), t.name);
    for (const c of model) {
      const spec = t.params.find((p) => p.key === c.key);
      assert.equal(c.type, spec.type);
      assert.equal(c.label, spec.label);
      assert.deepEqual(c.value, spec.default);
      assert.equal(c.isDefault, true);
    }
  }
});

test('select controls carry labelled options', () => {
  const position = formModel(by('clock'), {}).find((c) => c.key === 'position');
  assert.equal(position.type, 'select');
  assert.deepEqual(position.options.slice(0, 3), [{ value: 'tl', label: 'Top left' }, { value: 'tc', label: 'Top centre' }, { value: 'tr', label: 'Top right' }]);
  assert.equal(position.options.length, 9);
  assert.equal(position.value, 'mc');
  const size = formModel(by('clock'), {}).find((c) => c.key === 'size');
  assert.deepEqual(size.options.map((o) => o.label), ['Small', 'Medium', 'Large', 'Extra large']);
  const layout = formModel(by('clock_date'), { layout: 'inline' }).find((c) => c.key === 'layout');
  assert.equal(layout.value, 'inline');
  assert.equal(layout.isDefault, false);
  assert.deepEqual(layout.options.map((o) => o.label), ['Stacked', 'Inline']);
});

test('color controls', () => {
  const color = formModel(by('clock'), { color: '#ff0000' }).find((c) => c.key === 'color');
  assert.equal(color.type, 'color');
  assert.equal(color.value, '#ff0000');
  assert.equal(formModel(by('clock'), {}).find((c) => c.key === 'color').value, '#FFFFFF');
});

test('number controls know their range, step and how to be shown', () => {
  const overlay = formModel(by('image_clock'), {}).find((c) => c.key === 'overlay');
  assert.deepEqual([overlay.type, overlay.min, overlay.max, overlay.step, overlay.value, overlay.format], ['number', 0, 1, 0.1, 0.4, 'percent']);
  assert.equal(formModel(by('image_clock'), { overlay: 0.7 }).find((c) => c.key === 'overlay').value, 0.7);
  const wide = formModel({ name: 'x', label: 'X', params: [{ key: 'n', type: 'number', label: 'N', min: 0, max: 10, step: 1, default: 3 }] }, {})[0];
  assert.equal(wide.format, 'number');
  const nostep = formModel({ name: 'x', label: 'X', params: [{ key: 'n', type: 'number', label: 'N', min: 0, max: 10, default: 3 }] }, {})[0];
  assert.equal(nostep.step, 0.1);
});

test('media controls know which kind of picture they need', () => {
  const image = formModel(by('image_clock'), { image: 'abc' }).find((c) => c.key === 'image');
  assert.deepEqual([image.type, image.mediaKind, image.value], ['media', 'image', 'abc']);
  assert.equal(formModel(by('ascii_clock'), {}).find((c) => c.key === 'art').mediaKind, 'ascii');
  assert.equal(formModel(by('split'), { kind: 'ascii' }).find((c) => c.key === 'media').mediaKind, 'ascii');
  assert.equal(formModel(by('split'), {}).find((c) => c.key === 'media').mediaKind, 'image');
  assert.equal(formModel(by('corner'), {}).find((c) => c.key === 'image').mediaKind, 'image');
  assert.equal(formModel(by('corner'), {}).find((c) => c.key === 'image').value, '');
});

test('formModel is total: junk input gives defaults, an unknown type is skipped', () => {
  assert.deepEqual(formModel(null, {}), []);
  assert.deepEqual(formModel(by('clock'), null).map((c) => c.value), ['mc', 'xl', '#FFFFFF', 'regular']);
  assert.deepEqual(formModel({ name: 'x', label: 'X', params: [{ key: 'q', type: 'weird', label: 'Q', default: 1 }] }, {}), []);
});

test('pickParams keeps only the keys of the template (stale params are dropped)', () => {
  assert.deepEqual(pickParams({ position: 'tl', image: 'abc', color: '#000000' }, by('clock')), { position: 'tl', color: '#000000' });
  assert.deepEqual(pickParams({ image: 'abc' }, by('clock')), {});
  assert.deepEqual(pickParams(null, by('clock')), {});
  assert.deepEqual(pickParams({ position: 'tl' }, null), {});
  assert.deepEqual(pickParams({ __proto__: { position: 'tl' } }, by('clock')), {});
  assert.deepEqual(staleKeys({ position: 'tl', image: 'abc', fit: 'fit' }, by('clock')), ['image', 'fit']);
  assert.deepEqual(staleKeys({}, by('clock')), []);
  assert.deepEqual(staleKeys(null, by('clock')), []);
});

test('paramsAreDefault', () => {
  const clock = by('clock');
  assert.equal(paramsAreDefault({}, clock), true);
  assert.equal(paramsAreDefault(null, clock), true);
  assert.equal(paramsAreDefault({ position: 'mc' }, clock), true);
  assert.equal(paramsAreDefault({ position: 'tl' }, clock), false);
  assert.equal(paramsAreDefault({ bogus: 1 }, clock), false);                         // stale keys count: Reset clears them
  assert.equal(paramsAreDefault({ overlay: 0.4 }, by('image_clock')), true);
  assert.equal(paramsAreDefault({ overlay: 0.4000000001 }, by('image_clock')), true);
  assert.equal(paramsAreDefault({ overlay: 0.5 }, by('image_clock')), false);
  assert.deepEqual(defaultsOf(by('image_clock')), { image: '', fit: 'fill', overlay: 0.4, clock_position: 'mc', style: 'regular' });
});

test('templateChoices: six templates; freeform only when the config already uses it', () => {
  const normal = templateChoices(TEMPLATES, 'clock');
  assert.deepEqual(normal.options.map((o) => o.value), TEMPLATES.map((t) => t.name));
  assert.equal(normal.locked, false);
  assert.equal(normal.options[2].label, 'Image with clock');
  const freeform = templateChoices(TEMPLATES, 'freeform');
  assert.deepEqual(freeform.options.map((o) => o.value), ['freeform']);
  assert.equal(freeform.options[0].label, 'Freeform layers');
  assert.equal(freeform.locked, true);
  const unknown = templateChoices(TEMPLATES, 'mystery');
  assert.deepEqual(unknown.options.map((o) => o.value), [...TEMPLATES.map((t) => t.name), 'mystery']);
  assert.equal(templateChoices([], 'clock').options.length, 1);
  assert.equal(isFreeform({ template: 'freeform' }), true);
  assert.equal(isFreeform({ template: 'clock' }), false);
  assert.equal(isFreeform(null), false);
  assert.equal(findTemplate(TEMPLATES, 'split').label, 'Split screen');
  assert.equal(findTemplate(TEMPLATES, 'nope'), null);
});

test('roughPosition names the cell of the 3 x 3 grid the layer centre is in', () => {
  const at = (x, y, w, h) => roughPosition({ x, y, w, h });
  assert.equal(at(0, 0, 100, 100), 'top left');
  assert.equal(at(860, 0, 200, 100), 'top centre');
  assert.equal(at(1800, 0, 120, 100), 'top right');
  assert.equal(at(0, 490, 100, 100), 'middle left');
  assert.equal(at(860, 490, 200, 100), 'centre');
  assert.equal(at(1800, 490, 120, 100), 'middle right');
  assert.equal(at(0, 980, 100, 100), 'bottom left');
  assert.equal(at(860, 980, 200, 100), 'bottom centre');
  assert.equal(at(1800, 980, 120, 100), 'bottom right');
  assert.equal(at(0, 0, 1920, 1080), 'whole screen');
  assert.equal(at(0, 0, 960, 1080), 'left half');
  assert.equal(at(960, 0, 960, 1080), 'right half');
  assert.equal(roughPosition(null), 'unknown position');
  assert.equal(roughPosition({ x: 'a' }), 'unknown position');
});

test('describeLayer gives id, type and rough position as plain text', () => {
  assert.equal(describeLayer({ id: 'time', type: 'time', x: 96, y: 300, w: 1728, h: 480 }), 'time: clock, centre');
  assert.equal(describeLayer({ id: 'date', type: 'date', x: 96, y: 800, w: 1000, h: 60 }), 'date: date, bottom left');
  assert.equal(describeLayer({ id: 'image', type: 'image', x: 0, y: 0, w: 1920, h: 1080 }), 'image: picture, whole screen');
  assert.equal(describeLayer({ id: 'ascii', type: 'ascii', x: 960, y: 54, w: 864, h: 972 }), 'ascii: ASCII art, right half');
  assert.equal(describeLayer({ id: 'x', type: 'weird', x: 0, y: 0, w: 10, h: 10 }), 'x: weird, top left');
  assert.equal(describeLayer({ id: '<b>', type: 'text', x: 0, y: 0, w: 10, h: 10 }), '<b>: text, top left');
  assert.equal(describeLayer(null), 'unknown layer');
});
