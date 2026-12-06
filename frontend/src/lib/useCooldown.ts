import { useCallback, useEffect, useState } from 'react';

/** Counts down whole seconds. `active` is true while the control it guards must stay disabled. */
export function useCooldown() {
  const [remaining, setRemaining] = useState(0);
  useEffect(() => {
    if (remaining <= 0) return;
    const timer = setTimeout(() => setRemaining((r) => Math.max(0, r - 1)), 1000);
    return () => clearTimeout(timer);
  }, [remaining]);
  const start = useCallback((seconds: number) => setRemaining(Math.max(1, Math.ceil(seconds))), []);
  return { remaining, active: remaining > 0, start };
}
