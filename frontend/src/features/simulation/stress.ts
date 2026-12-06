import type { Snapshot } from '@/api/schemas';
import { greenGroups } from '@/lib/topology';

export type Scenario = 'CONFLICTING_MANUAL' | 'SAME_EVENT' | 'MIXED';

export const SCENARIOS: Record<Scenario, { label: string; description: string }> = {
  CONFLICTING_MANUAL: {
    label: 'Conflicting manual-green requests',
    description: 'N requests at once asking for GREEN for different phase groups. The junction lock must let exactly one win.',
  },
  SAME_EVENT: {
    label: 'Same telemetry event_id N times',
    description: 'One arrival event sent N times at once. It must be applied exactly once; the rest are duplicates.',
  },
  MIXED: {
    label: 'Mixed arbitration (5 requests)',
    description: 'TRUCK arrival, EMERGENCY arrival (preempts the junction), manual green, FORKLIFT arrival and a duplicate of the first event.',
  },
};

export interface StressRow {
  index: number;
  label: string;
  kind: 'command' | 'telemetry';
  /** HTTP status, or 0 when the request never got an answer. */
  status: number;
  /** Outcome on success (ACCEPTED, NOOP, APPLIED, ...), error.code on failure. */
  code: string;
  duplicate: boolean;
  ok: boolean;
  /** Seconds from Retry-After on a 429. */
  retryAfter?: number | null;
  /** "first" / "duplicate-of-first" mark the pair in the MIXED scenario. */
  role?: 'first' | 'duplicate-of-first';
}

export interface Verdict {
  ok: boolean;
  text: string;
}

function tally(rows: StressRow[]): string {
  const counts = new Map<string, number>();
  for (const r of rows) {
    const key = r.duplicate ? `${r.code} (duplicate)` : r.code;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [...counts].map(([k, n]) => `${n}x ${k}`).join(', ');
}

export function hasConflictingGreens(snapshot: Snapshot): boolean {
  const { phase_groups } = snapshot.config;
  return greenGroups(phase_groups, snapshot.state.desired_signals).length > 1 || greenGroups(phase_groups, snapshot.state.actual_signals).length > 1;
}

/** One-line verdict computed from the responses and the snapshot fetched after the burst. */
export function evaluateStress(scenario: Scenario, rows: StressRow[], snapshot: Snapshot | null): Verdict {
  const failed = rows.filter((r) => !r.ok);
  const transient = failed.filter((r) => r.status === 0 || r.status >= 500 || r.status === 429);
  const suffix = transient.length > 0 ? ` ${transient.length} request(s) failed transiently (busy, rate limit or network); run again for a clean result.` : '';
  if (snapshot === null) return { ok: false, text: `Could not fetch the resulting snapshot, so the safety check was not completed. Responses: ${tally(rows)}.` };
  if (hasConflictingGreens(snapshot)) {
    return { ok: false, text: 'SAFETY VIOLATION: the resulting snapshot shows GREEN for more than one phase group.' };
  }
  const safe = 'No conflicting greens in the resulting snapshot.';

  if (scenario === 'CONFLICTING_MANUAL') {
    const accepted = rows.filter((r) => r.ok && r.code === 'ACCEPTED').length;
    if (accepted > 1) return { ok: false, text: `${accepted} conflicting requests were accepted; at most one should win. ${safe}` };
    const lead = accepted === 1 ? 'Exactly one accepted' : 'None accepted (the junction was busy, in a mode that refuses manual requests, or already in that state)';
    return { ok: accepted === 1 || transient.length === 0, text: `${lead}; the others were no-ops or rejected (${tally(rows)}). ${safe}${suffix}` };
  }

  if (scenario === 'SAME_EVENT') {
    const fresh = rows.filter((r) => r.ok && !r.duplicate).length;
    const dups = rows.filter((r) => r.ok && r.duplicate).length;
    if (fresh > 1) return { ok: false, text: `The same event_id was applied ${fresh} times; it must be applied once. ${safe}` };
    if (fresh === 0) return { ok: false, text: `No request succeeded (${tally(rows)}), so idempotency could not be shown.${suffix}` };
    return { ok: true, text: `Exactly one applied; ${dups} returned the stored result as duplicate. ${safe}${suffix}` };
  }

  const pair = rows.filter((r) => r.role !== undefined && r.ok);
  const freshInPair = pair.filter((r) => !r.duplicate).length;
  if (pair.length === 2 && freshInPair !== 1) {
    return { ok: false, text: `The event and its duplicate were both ${freshInPair === 2 ? 'applied' : 'treated as duplicates'}; exactly one should be applied. ${safe}` };
  }
  return { ok: true, text: `Arbitration held: the duplicate was recognised and the junction shows a single green group at most (${tally(rows)}). ${safe}${suffix}` };
}
