// Owns the blob: URL of the local sound preview: the only place that calls createObjectURL, and it revokes every URL it
// made (when replaced, on release). `api` is URL, or a fake with the same two functions in tests.
export function createObjectUrlHolder(api = URL) {
  let current = null;
  const release = () => {
    if (current !== null) api.revokeObjectURL(current);
    current = null;
  };
  return {
    set(file) {
      release();
      if (file) current = api.createObjectURL(file);
      return current;
    },
    release,
    url: () => current,
  };
}
