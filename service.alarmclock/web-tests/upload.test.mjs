import test from 'node:test';
import assert from 'node:assert/strict';
import { checkUploadFile, contentTypeFor, formatBytes, extensionOf } from '../resources/web/js/upload.js';
import { SOUND_LIMITS } from '../resources/web/js/limits.js';

const file = (name, size, type = '') => ({ name, size, type });

test('extensionOf is lower case and takes the last dot', () => {
  assert.equal(extensionOf('Alarm.WAV'), '.wav');
  assert.equal(extensionOf('a.b.Mp3'), '.mp3');
  assert.equal(extensionOf('noext'), '');
  assert.equal(extensionOf('.hidden'), '.hidden');
});

test('contentTypeFor maps the extension, ignoring case, and wins over a wrong file.type', () => {
  assert.equal(contentTypeFor(file('a.mp3', 10)), 'audio/mpeg');
  assert.equal(contentTypeFor(file('a.WAV', 10)), 'audio/wav');
  assert.equal(contentTypeFor(file('a.Mp3', 10)), 'audio/mpeg');
  assert.equal(contentTypeFor(file('a.wav', 10, 'audio/x-wav')), 'audio/x-wav');
  assert.equal(contentTypeFor(file('a.wav', 10, 'AUDIO/WAVE')), 'audio/wave');
  assert.equal(contentTypeFor(file('a.mp3', 10, 'application/octet-stream')), 'audio/mpeg');
  assert.equal(contentTypeFor(file('a.mp3', 10, '')), 'audio/mpeg');
  assert.equal(contentTypeFor(file('a.ogg', 10, 'audio/ogg')), null);
});

test('checkUploadFile accepts wav and mp3 of a sane size', () => {
  for (const name of ['a.wav', 'a.mp3', 'A.WAV', 'B.Mp3', 'my song.MP3']) {
    const result = checkUploadFile(file(name, 1000));
    assert.equal(result.ok, true, name);
    assert.match(result.contentType, /^audio\//);
  }
  assert.equal(checkUploadFile(file('a.WAV', 1000)).contentType, 'audio/wav');
  assert.equal(checkUploadFile(file('a.Mp3', 1000)).contentType, 'audio/mpeg');
  assert.equal(checkUploadFile(file('a.mp3', SOUND_LIMITS.maxBytes)).ok, true);
  assert.equal(checkUploadFile(file('a.mp3', SOUND_LIMITS.minBytes)).ok, true);
});

test('checkUploadFile refuses a missing file, other extensions, zero bytes and too big', () => {
  assert.equal(checkUploadFile(null).ok, false);
  for (const name of ['a.ogg', 'a.flac', 'a', 'a.wav.exe', 'a.txt', '.wav.png']) {
    const result = checkUploadFile(file(name, 1000));
    assert.equal(result.ok, false, name);
    assert.match(result.message, /\.wav|\.mp3|WAV|MP3/);
  }
  assert.match(checkUploadFile(file('a.wav', 0)).message, /empty/i);
  assert.match(checkUploadFile(file('a.wav', SOUND_LIMITS.minBytes - 1)).message, /too small|short/i);
  const big = checkUploadFile(file('a.wav', SOUND_LIMITS.maxBytes + 1));
  assert.equal(big.ok, false);
  assert.match(big.message, /20 MB/);
});

test('checkUploadFile never trusts a client content type to widen the allow-list', () => {
  assert.equal(checkUploadFile(file('a.exe', 1000, 'audio/mpeg')).ok, false);
});

test('formatBytes', () => {
  assert.equal(formatBytes(0), '0 B');
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2048), '2.0 KB');
  assert.equal(formatBytes(450 * 1024), '450 KB');
  assert.equal(formatBytes(20 * 1024 * 1024), '20.0 MB');
  assert.equal(formatBytes(1536 * 1024), '1.5 MB');
  assert.equal(formatBytes(-1), '0 B');
  assert.equal(formatBytes(NaN), '0 B');
});
