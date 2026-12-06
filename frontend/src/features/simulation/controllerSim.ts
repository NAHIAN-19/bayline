import type { Signal } from '@/api/schemas';

/**
 * A reported state that differs from `desired` but never shows two groups green at once (that would trip FAIL_SAFE,
 * which is a different test). Prefer turning one active direction RED; if everything is RED, report one as YELLOW.
 */
export function divergentSignals(desired: Record<string, Signal>): Record<string, Signal> {
  const reported: Record<string, Signal> = { ...desired };
  const active = Object.keys(desired).find((d) => desired[d] !== 'RED');
  if (active !== undefined) {
    reported[active] = 'RED';
    return reported;
  }
  const first = Object.keys(desired)[0];
  if (first !== undefined) reported[first] = 'YELLOW';
  return reported;
}
