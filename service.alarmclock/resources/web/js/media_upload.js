// One upload attempt at a time on the picture picker, without DOM: prepare the picture (images.js), then send it.
// Every attempt is its own object, so cancelling or finishing one never touches another: if the user cancels while a picture
// is still being prepared and picks a second one, only the second is uploaded and the second stays cancellable.
//
// createUploader({prepare(file) -> Promise<prepared>, begin(prepared, file, onProgress) -> {promise, abort()}}).
// start(file, {onProgress}) -> attempt: {promise, cancel(), cancelled, phase}; the promise resolves {entry, prepared}, or
// {cancelled: true} when cancelled before the upload started; it rejects with the error of the upload (an aborted
// upload rejects with code 'aborted'). `current` is the attempt that is running, or null.
export function createUploader({ prepare, begin }) {
  let current = null;

  function start(file, { onProgress = () => {} } = {}) {
    const attempt = { cancelled: false, handle: null, phase: 'preparing', promise: null };
    attempt.cancel = () => {
      attempt.cancelled = true;
      if (attempt.handle) attempt.handle.abort();
    };
    current = attempt;
    attempt.promise = (async () => {
      try {
        const prepared = await prepare(file);
        if (attempt.cancelled) return { cancelled: true };
        attempt.phase = 'uploading';
        attempt.handle = begin(prepared, file, onProgress);
        const entry = await attempt.handle.promise;
        return { entry, prepared };
      } finally {
        attempt.handle = null;
        attempt.phase = 'done';
        if (current === attempt) current = null;          // only what this attempt still owns
      }
    })();
    return attempt;
  }

  return { start, get current() { return current; } };
}
