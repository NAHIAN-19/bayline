import { afterEach, describe, expect, it, vi } from 'vitest';
import { makeSnapshot } from '@/test/factories';
import { applySnapshot, secondsUntil } from './snapshotStore';

afterEach(() => {
  vi.useRealTimers();
});

describe('version guard', () => {
  it('accepts the first snapshot', () => {
    const s = makeSnapshot({ version: 5 });
    expect(applySnapshot(null, s, 100)?.snapshot).toBe(s);
  });

  it('ignores older and equal versions (same reference back, receivedAt untouched)', () => {
    const held = applySnapshot(null, makeSnapshot({ version: 5 }), 100);
    expect(applySnapshot(held, makeSnapshot({ version: 4 }), 200)).toBe(held);
    expect(applySnapshot(held, makeSnapshot({ version: 5, mode: 'FAIL_SAFE' }), 200)).toBe(held);
    expect(held?.receivedAt).toBe(100);
  });

  it('accepts a newer version', () => {
    const held = applySnapshot(null, makeSnapshot({ version: 5 }), 100);
    const next = applySnapshot(held, makeSnapshot({ version: 6, mode: 'MANUAL' }), 300);
    expect(next?.snapshot.state.version).toBe(6);
    expect(next?.receivedAt).toBe(300);
  });
});

describe('secondsUntil', () => {
  const held = applySnapshot(null, makeSnapshot({ serverTime: '2026-12-07T04:00:00Z', nextWakeupAt: '2026-12-07T04:00:30Z' }), 1_000)!;

  it('is the server-stamped span minus monotonic time elapsed since receipt', () => {
    expect(secondsUntil(held, '2026-12-07T04:00:30Z', 1_000)).toBe(30);
    expect(secondsUntil(held, '2026-12-07T04:00:30Z', 11_000)).toBe(20);
    expect(secondsUntil(held, '2026-12-07T04:00:30Z', 99_000)).toBe(0); // clamped
  });

  it('ignores the client wall clock entirely (skewed by hours either way)', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2031-01-01T00:00:00Z')); // way in the future
    const a = secondsUntil(held, '2026-12-07T04:00:30Z', 6_000);
    vi.setSystemTime(new Date('2001-01-01T00:00:00Z')); // way in the past
    const b = secondsUntil(held, '2026-12-07T04:00:30Z', 6_000);
    expect(a).toBe(25);
    expect(b).toBe(25);
  });

  it('returns null for nothing scheduled or unparsable times', () => {
    expect(secondsUntil(held, null, 1_000)).toBeNull();
    expect(secondsUntil(held, 'not a date', 1_000)).toBeNull();
  });
});
