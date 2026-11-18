import test from 'node:test';
import assert from 'node:assert/strict';
import {
  isAsciiName, splitMedia, mediaKindForParam, pickerSections, slugForArt, asciiUploadName, uploadName, referencesMedia,
  clearMediaRefs, deleteMessage, choiceLabel, usedBytes, quotaLine, quotaProblem, withEntry, sameList, SLUG_MAX,
} from '../resources/web/js/media_model.js';
import { ASCII_PREFIX } from '../resources/web/js/limits.js';
import { readFileSync } from 'node:fs';

const TEMPLATES = JSON.parse(readFileSync(new URL('./fixtures/templates.json', import.meta.url), 'utf8'));

test('ascii uploads are recognised by the name prefix', () => {
  assert.equal(ASCII_PREFIX, 'ascii-');
  assert.equal(isAsciiName('ascii-cat'), true);
  assert.equal(isAsciiName('ASCII-Cat'), true);
  assert.equal(isAsciiName('ascii-'), true);
  assert.equal(isAsciiName('ascii'), false);
  assert.equal(isAsciiName('my ascii-cat'), false);
  assert.equal(isAsciiName(''), false);
  assert.equal(isAsciiName(null), false);
  assert.equal(isAsciiName(42), false);
});

const LIST = [
  { id: 'p1', name: 'Beach', size: 1000, type: 'image/jpeg' },
  { id: 'a1', name: 'ascii-cat', size: 500, type: 'image/png' },
  { id: 'p2', name: 'Forest', size: 2000, type: 'image/png' },
  { id: 'a2', name: 'ascii-dog', size: 700, type: 'image/png' },
];

test('splitMedia separates ASCII art from photos and keeps the order', () => {
  const { ascii, photos } = splitMedia(LIST);
  assert.deepEqual(ascii.map((m) => m.id), ['a1', 'a2']);
  assert.deepEqual(photos.map((m) => m.id), ['p1', 'p2']);
  assert.deepEqual(splitMedia([]), { ascii: [], photos: [] });
  assert.deepEqual(splitMedia(null), { ascii: [], photos: [] });
  assert.deepEqual(splitMedia([null, { id: 5 }, { id: 'x', name: 3 }]).photos.map((m) => m.id), ['x']);
});

test('mediaKindForParam covers all four media params of the templates', () => {
  assert.equal(mediaKindForParam('image_clock', 'image', {}), 'image');
  assert.equal(mediaKindForParam('corner', 'image', {}), 'image');
  assert.equal(mediaKindForParam('ascii_clock', 'art', {}), 'ascii');
  assert.equal(mediaKindForParam('split', 'media', {}), 'image');                   // kind defaults to image
  assert.equal(mediaKindForParam('split', 'media', { kind: 'image' }), 'image');
  assert.equal(mediaKindForParam('split', 'media', { kind: 'ascii' }), 'ascii');
  assert.equal(mediaKindForParam('split', 'media', undefined), 'image');
  assert.equal(mediaKindForParam('split', 'media', { kind: 'bogus' }), 'image');
  assert.equal(mediaKindForParam('nope', 'x', {}), 'image');
  assert.equal(mediaKindForParam('image_clock', 'art', {}), 'image');               // not a param of that template
  // and every media param in the recorded describe() output is covered by the mapping
  const media = TEMPLATES.flatMap((t) => t.params.filter((p) => p.type === 'media').map((p) => `${t.name}.${p.key}`));
  assert.deepEqual(media.sort(), ['ascii_clock.art', 'corner.image', 'image_clock.image', 'split.media']);
});

test('pickerSections: both lists are shown, the wanted kind first, the current one marked', () => {
  const photos = pickerSections(LIST, 'image', 'p2');
  assert.deepEqual(photos.sections.map((s) => s.id), ['photos', 'ascii']);
  assert.deepEqual(photos.sections[0].items.map((i) => [i.id, i.selected]), [['p1', false], ['p2', true]]);
  assert.equal(photos.missing, null);
  assert.equal(photos.noneSelected, false);

  const art = pickerSections(LIST, 'ascii', 'a1');
  assert.deepEqual(art.sections.map((s) => s.id), ['ascii', 'photos']);
  assert.equal(art.sections[0].items[0].selected, true);

  const none = pickerSections(LIST, 'image', '');
  assert.equal(none.noneSelected, true);
  assert.equal(none.missing, null);

  const gone = pickerSections(LIST, 'image', 'deadbeef');
  assert.equal(gone.missing, 'deadbeef');
  assert.equal(gone.noneSelected, true);                     // the notice says it was deleted; None is marked
  assert.equal(gone.sections.every((s) => s.items.every((i) => !i.selected)), true);

  const empty = pickerSections([], 'ascii', '');
  assert.deepEqual(empty.sections.map((s) => [s.id, s.items.length]), [['ascii', 0], ['photos', 0]]);
  assert.equal(pickerSections(null, 'image', null).sections.length, 2);
});

test('choiceLabel describes the current choice', () => {
  assert.deepEqual(choiceLabel(LIST, ''), { state: 'none', text: 'None', id: '' });
  assert.deepEqual(choiceLabel(LIST, undefined), { state: 'none', text: 'None', id: '' });
  assert.deepEqual(choiceLabel(LIST, 'p1'), { state: 'known', text: 'Beach', id: 'p1' });
  assert.deepEqual(choiceLabel(LIST, 'zz'), { state: 'missing', text: 'Missing image (it was deleted)', id: 'zz' });
  assert.equal(choiceLabel([{ id: 'x', name: '<img src=x onerror=alert(1)>' }], 'x').text, '<img src=x onerror=alert(1)>');
});

test('slugForArt: first non-empty line, letters digits and hyphen, at most 24, fallback art', () => {
  assert.equal(SLUG_MAX, 24);
  assert.equal(slugForArt('Hello World\nsecond'), 'hello-world');
  assert.equal(slugForArt('\n\n  Cat  \n'), 'cat');
  assert.equal(slugForArt('/\\_/\\\n( o.o )'), 'art');
  assert.equal(slugForArt(''), 'art');
  assert.equal(slugForArt(null), 'art');
  assert.equal(slugForArt('   \n   '), 'art');
  assert.equal(slugForArt('a'.repeat(60)), 'a'.repeat(24));
  assert.equal(slugForArt('--Hi--there--'), 'hi-there');
  assert.equal(slugForArt('x'.repeat(23) + '-yyy'), 'x'.repeat(23));              // no trailing hyphen after the cut
  assert.equal(slugForArt('Café 日本 7'), 'caf-7');
  assert.equal(slugForArt('../../etc/passwd'), 'etc-passwd');
  assert.equal(slugForArt('<img src=x onerror=alert(1)>'), 'img-src-x-onerror-alert');
  assert.equal(slugForArt('\u{1F600}'), 'art');
});

test('asciiUploadName', () => {
  assert.equal(asciiUploadName('Hello World'), 'ascii-hello-world.png');
  assert.equal(asciiUploadName(''), 'ascii-art.png');
});

test('uploadName: the stem of the picked file with the extension of the encoded type', () => {
  assert.equal(uploadName('Holiday 2025.JPG', 'image/jpeg'), 'Holiday 2025.jpg');
  assert.equal(uploadName('shot.png', 'image/webp'), 'shot.webp');
  assert.equal(uploadName('photo.heic', 'image/png'), 'photo.png');
  assert.equal(uploadName('noext', 'image/png'), 'noext.png');
  assert.equal(uploadName('', 'image/png'), 'image.png');
  assert.equal(uploadName('.png', 'image/png'), 'image.png');
  assert.equal(uploadName('a/b\\c.png', 'image/png'), 'a-b-c.png');
  assert.equal(uploadName('x\u0000y\n.png', 'image/png'), 'xy.png');
  assert.equal(uploadName('<img src=x onerror=alert(1)>.png', 'image/png'), '<img src=x onerror=alert(1)>.png');
  assert.equal(uploadName('cat.png', 'image/png', { ascii: true }), 'ascii-cat.png');
  assert.equal(uploadName('ascii-cat.png', 'image/png', { ascii: true }), 'ascii-cat.png');
  assert.equal(uploadName('a'.repeat(300) + '.png', 'image/png').length, 100 + 4);
  assert.equal(uploadName('x.png', 'application/pdf'), null);
});

const aod = (over = {}) => ({
  mode: 'custom',
  common: { background: { type: 'solid', value: '#000000' } },
  custom: { template: 'image_clock', params: { image: 'p1', overlay: 0.4 }, layers: [] },
  ...over,
});

test('referencesMedia finds the id in the background, template params and freeform layers', () => {
  assert.equal(referencesMedia(aod(), 'p1', TEMPLATES), true);
  assert.equal(referencesMedia(aod(), 'p2', TEMPLATES), false);
  assert.equal(referencesMedia(aod({ common: { background: { type: 'image', value: 'p2' } } }), 'p2', TEMPLATES), true);
  assert.equal(referencesMedia(aod({ common: { background: { type: 'solid', value: 'p2' } } }), 'p2', TEMPLATES), false);
  const freeform = aod({ custom: { template: 'freeform', params: {}, layers: [{ id: 'l', type: 'image', src: 'p3' }, { id: 't', type: 'text', text: 'p4' }] } });
  assert.equal(referencesMedia(freeform, 'p3', TEMPLATES), true);
  assert.equal(referencesMedia(freeform, 'p4', TEMPLATES), false);
  // a value of a non-media param that happens to equal the id does not count
  assert.equal(referencesMedia(aod({ custom: { template: 'clock', params: { position: 'p1' }, layers: [] } }), 'p1', TEMPLATES), false);
  assert.equal(referencesMedia(null, 'p1', TEMPLATES), false);
  assert.equal(referencesMedia({}, 'p1', TEMPLATES), false);
  assert.equal(referencesMedia(aod(), '', TEMPLATES), false);
});

test('clearMediaRefs empties media params and turns an image background solid; freeform layers are left alone', () => {
  const draft = aod({ common: { background: { type: 'image', value: 'p1' }, dim_level: 0 } });
  const changed = clearMediaRefs(draft, 'p1', TEMPLATES);
  assert.equal(changed, true);
  assert.equal(draft.custom.params.image, '');
  assert.equal(draft.custom.params.overlay, 0.4);
  assert.deepEqual(draft.common.background, { type: 'solid', value: '#000000' });
  assert.equal(draft.common.dim_level, 0);

  const other = aod();
  assert.equal(clearMediaRefs(other, 'zz', TEMPLATES), false);
  assert.equal(other.custom.params.image, 'p1');

  const freeform = aod({ custom: { template: 'freeform', params: {}, layers: [{ id: 'l', type: 'image', src: 'p3' }] } });
  assert.equal(clearMediaRefs(freeform, 'p3', TEMPLATES), false);
  assert.deepEqual(freeform.custom.layers, [{ id: 'l', type: 'image', src: 'p3' }]);
});

test('deleteMessage warns only when something uses the picture', () => {
  assert.match(deleteMessage('Beach', false), /Beach/);
  assert.doesNotMatch(deleteMessage('Beach', false), /stop showing/);
  assert.match(deleteMessage('Beach', true), /The display will stop showing it/);
  assert.match(deleteMessage('', false), /this picture/);
});

test('usedBytes and quotaLine', () => {
  assert.equal(usedBytes(LIST), 4200);
  assert.equal(usedBytes([]), 0);
  assert.equal(usedBytes([{ size: -4 }, { size: 'x' }, { size: 10 }]), 10);
  assert.equal(quotaLine([]), 'Using 0 B of 50 MB.');
  assert.equal(quotaLine([{ size: 2 * 1024 * 1024 }]), 'Using 2.0 MB of 50 MB.');
});

test('quotaProblem says when a new picture would not fit the 50 MB store', () => {
  const MB = 1024 * 1024;
  assert.equal(quotaProblem([], 5 * MB), '');
  assert.equal(quotaProblem([{ size: 45 * MB }], 5 * MB), '');
  assert.match(quotaProblem([{ size: 46 * MB }], 5 * MB), /not enough picture storage/);
  assert.match(quotaProblem([{ size: 60 * MB }], 1), /0 B free/);
});

test('a picture deleted while the picker is open: the list the reload gives shows the notice and marks None', () => {
  const before = pickerSections(LIST, 'image', 'p1');
  assert.equal(before.missing, null);
  assert.equal(before.noneSelected, false);
  const afterReload = LIST.filter((item) => item.id !== 'p1');
  const after = pickerSections(afterReload, 'image', 'p1');
  assert.equal(after.missing, 'p1');
  assert.equal(after.noneSelected, true);
  // once the picker itself deleted the current item it forgets the id: no notice, None marked
  const forgotten = pickerSections(afterReload, 'image', '');
  assert.equal(forgotten.missing, null);
  assert.equal(forgotten.noneSelected, true);
});

test('withEntry adds the answer of an upload to the list without mutating it, and replaces a repeated id', () => {
  const frozen = Object.freeze([...LIST]);
  const added = withEntry(frozen, { id: 'n1', name: 'New', size: 9, type: 'image/png', extra: 'dropped' });
  assert.equal(added.length, LIST.length + 1);
  assert.deepEqual(added[added.length - 1], { id: 'n1', name: 'New', size: 9, type: 'image/png' });
  assert.equal(frozen.length, LIST.length);
  assert.equal(withEntry(added, { id: 'n1', name: 'Again', size: 1, type: 'image/png' }).filter((i) => i.id === 'n1').length, 1);
  assert.deepEqual(withEntry(null, { id: 'a', name: 'A' }).map((i) => i.id), ['a']);
  assert.equal(withEntry(LIST, null).length, LIST.length);
  assert.equal(withEntry(LIST, { name: 'no id' }).length, LIST.length);
  assert.equal(choiceLabel(added, 'n1').state, 'known');
});

test('sameList compares ids, names, sizes and order', () => {
  assert.equal(sameList(LIST, [...LIST]), true);
  assert.equal(sameList(LIST, LIST.slice(1)), false);
  assert.equal(sameList(LIST, [...LIST].reverse()), false);
  assert.equal(sameList(LIST, LIST.map((i) => ({ ...i, name: i.name + 'x' }))), false);
  assert.equal(sameList(LIST, LIST.map((i) => ({ ...i, type: 'other' }))), true);
  assert.equal(sameList(null, []), true);
});
