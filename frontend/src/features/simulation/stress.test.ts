import { describe, expect, it } from 'vitest';
import { makeSnapshot, signals, THREE_GROUPS } from '@/test/factories';
import { divergentSignals } from './controllerSim';
import { evaluateStress, hasConflictingGreens, type StressRow } from './stress';

const row = (over: Partial<StressRow>): StressRow => ({ index: 1, label: 'x', kind: 'command', status: 202, code: 'ACCEPTED', duplicate: false, ok: true, ...over });
const rejected = (i: number): StressRow => row({ index: i, status: 409, code: 'TRANSITION_IN_PROGRESS', ok: false });

describe('hasConflictingGreens', () => {
  it('flags GREEN in two different groups (desired or actual) but allows several directions of one group', () => {
    const one = makeSnapshot({ desired: { ...signals(THREE_GROUPS, 'RED'), EAST: 'GREEN', WEST: 'GREEN' } });
    expect(hasConflictingGreens(one)).toBe(false);
    const desiredBad = makeSnapshot({ desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN', RAMP: 'GREEN' } });
    expect(hasConflictingGreens(desiredBad)).toBe(true);
    const actualBad = makeSnapshot({ actual: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN', EAST: 'GREEN' } });
    expect(hasConflictingGreens(actualBad)).toBe(true);
  });
});

describe('evaluateStress', () => {
  const safe = makeSnapshot({ desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN' } });

  it('conflicting manual requests: exactly one accepted + safe snapshot passes', () => {
    const rows = [row({ index: 1 }), row({ index: 2, status: 200, code: 'NOOP' }), rejected(3), rejected(4)];
    const v = evaluateStress('CONFLICTING_MANUAL', rows, safe);
    expect(v.ok).toBe(true);
    expect(v.text).toContain('Exactly one accepted');
    expect(v.text).toContain('No conflicting greens');
  });

  it('fails when two conflicting requests were both accepted', () => {
    const v = evaluateStress('CONFLICTING_MANUAL', [row({}), row({ index: 2 })], safe);
    expect(v.ok).toBe(false);
    expect(v.text).toContain('2 conflicting requests were accepted');
  });

  it('fails on a safety violation in the resulting snapshot, whatever the responses say', () => {
    const bad = makeSnapshot({ desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN', RAMP: 'GREEN' } });
    const v = evaluateStress('CONFLICTING_MANUAL', [row({})], bad);
    expect(v).toMatchObject({ ok: false });
    expect(v.text).toContain('SAFETY VIOLATION');
  });

  it('cannot pass without a snapshot to check', () => {
    expect(evaluateStress('CONFLICTING_MANUAL', [row({})], null).ok).toBe(false);
  });

  it('same event_id: exactly one applied, the rest duplicates', () => {
    const t = (i: number, dup: boolean) => row({ index: i, kind: 'telemetry', status: dup ? 200 : 201, code: 'APPLIED', duplicate: dup });
    const ok = evaluateStress('SAME_EVENT', [t(1, false), t(2, true), t(3, true)], safe);
    expect(ok.ok).toBe(true);
    expect(ok.text).toContain('Exactly one applied; 2 returned the stored result');
    expect(evaluateStress('SAME_EVENT', [t(1, false), t(2, false)], safe).ok).toBe(false);
  });

  it('mixed: the first event and its duplicate must resolve to one applied + one duplicate', () => {
    const base = [row({ index: 2, kind: 'telemetry', status: 201, code: 'APPLIED' })];
    const good = [row({ index: 1, kind: 'telemetry', role: 'first', status: 201, code: 'APPLIED' }), row({ index: 5, kind: 'telemetry', role: 'duplicate-of-first', status: 200, code: 'APPLIED', duplicate: true }), ...base];
    expect(evaluateStress('MIXED', good, safe).ok).toBe(true);
    const bad = [row({ index: 1, kind: 'telemetry', role: 'first', status: 201, code: 'APPLIED' }), row({ index: 5, kind: 'telemetry', role: 'duplicate-of-first', status: 201, code: 'APPLIED' }), ...base];
    expect(evaluateStress('MIXED', bad, safe).ok).toBe(false);
  });
});

describe('divergentSignals', () => {
  it('differs from desired without ever showing two groups green', () => {
    const desired = { ...signals(THREE_GROUPS, 'RED'), EAST: 'GREEN' as const, WEST: 'GREEN' as const };
    const reported = divergentSignals(desired);
    expect(reported).not.toEqual(desired);
    expect(Object.values(reported).filter((s) => s === 'GREEN').length).toBeLessThanOrEqual(1);
  });

  it('still diverges when everything is RED', () => {
    const desired = signals(THREE_GROUPS, 'RED');
    const reported = divergentSignals(desired);
    expect(reported).not.toEqual(desired);
    expect(Object.values(reported)).not.toContain('GREEN');
  });
});
