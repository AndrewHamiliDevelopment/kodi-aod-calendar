// singleFlight(fn) -> a function that returns the promise of the call in flight, or starts fn() when there is none.
export function singleFlight(fn) {
  let pending = null;
  return () => {
    if (pending) return pending;
    pending = (async () => fn())().finally(() => { pending = null; });
    return pending;
  };
}
