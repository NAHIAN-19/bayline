import { useEffect, useState } from 'react';

/** Monotonic "now" (performance.now) refreshed on an interval. Used for local countdown ticking. */
export function useMonotonicNow(intervalMs = 250): number {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(performance.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}
