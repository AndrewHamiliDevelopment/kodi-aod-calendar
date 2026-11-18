// The numeric limits of the server, in ONE place. tests/test_web_assets.py compares every value with config.py,
// sounds.py, media.py, blobstore.py and api.py, so a change on the server fails a test until this file follows.

export const LABEL_MAX = 100;           // longest alarm label (config._alarm)
export const NAME_MAX = 100;            // longest sound display name (blobstore.MAX_NAME_CHARS)
export const MAX_ALARMS = 50;           // api.MAX_ALARMS (checked by the server on create only)

export const BOUNDS = Object.freeze({
  snooze_minutes: Object.freeze({ min: 1, max: 180 }),
  max_snoozes: Object.freeze({ min: 0, max: 20 }),
  auto_stop_minutes: Object.freeze({ min: 1, max: 720 }),
  ramp_seconds: Object.freeze({ min: 0, max: 3600 }),
  volume: Object.freeze({ min: 0, max: 100 }),
  grace_minutes: Object.freeze({ min: 0, max: 1440 }),
});

// What a new alarm starts with: the same values as config.new_alarm() (the days are copied, never shared).
export const DEFAULT_ALARM = Object.freeze({
  label: 'Alarm',
  enabled: true,
  time: '07:00',
  days: Object.freeze([1, 2, 3, 4, 5, 6, 7]),
  one_shot_date: null,
  sound: Object.freeze({ type: 'default' }),
  volume: Object.freeze({ start: 20, end: 80, ramp_seconds: 60 }),
  snooze_minutes: 9,
  max_snoozes: 3,
  auto_stop_minutes: 30,
});

const MB = 1024 * 1024;

export const SOUND_LIMITS = Object.freeze({
  maxBytes: 20 * MB,                    // sounds.MAX_SOUND_BYTES
  totalBytes: 100 * MB,                 // sounds.MAX_TOTAL_SOUND_BYTES
  minBytes: 64,                         // sounds.MIN_SOUND_BYTES
  extensions: Object.freeze(['.wav', '.mp3']),
  // the extension decides the type sent; the server accepts these Content-Type values (api_uploads.SOUND_CONTENT_TYPES)
  typeByExtension: Object.freeze({ '.wav': 'audio/wav', '.mp3': 'audio/mpeg' }),
  acceptedTypes: Object.freeze(['audio/mpeg', 'audio/mp3', 'audio/wav', 'audio/x-wav', 'audio/wave']),
});

export const IMAGE_LIMITS = Object.freeze({
  maxBytes: 5 * MB,                     // media.MAX_IMAGE_BYTES
  totalBytes: 50 * MB,                  // media.MAX_TOTAL_MEDIA_BYTES
  minBytes: 64,                         // media.MIN_IMAGE_BYTES
  maxSide: 4096,                        // media.MAX_IMAGE_SIDE
  maxPixels: 16 * 1000 * 1000,          // media.MAX_IMAGE_PIXELS
});

// A client choice, not a server limit (must stay inside IMAGE_LIMITS): photos are shrunk to the TV's size before upload.
export const IMAGE_TARGET = Object.freeze({ w: 1920, h: 1080 });

// ASCII art is uploaded as `ascii-<slug>.png`; the server keeps the stem as the display name, which is how the
// picker tells art from photos (the server does not tag media). tests/test_web_assets.py checks the round trip.
export const ASCII_PREFIX = 'ascii-';

export const UPLOAD_TIMEOUT_MS = 5 * 60 * 1000;
export const TEST_RETRY_DEFAULT_S = 5;   // api.TEST_INTERVAL

/** "20 MB" for a byte limit (whole megabytes, for messages). */
export const megabytes = (bytes) => `${Math.round(bytes / MB)} MB`;
