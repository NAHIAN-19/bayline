import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/api/errors';
import type { User } from '@/api/schemas';
import { hasRole } from '@/auth/roles';
import { describeError } from './errors';
import { isRetryable, withSameKeyRetry } from './retry';
import { formatSeconds, toOffsetIso } from './time';
import { divergentDirections, greenGroups, interleavedDirections } from './topology';

const err = (over: Partial<ConstructorParameters<typeof ApiError>[0]> & { code: string }) => new ApiError({ status: 400, message: 'raw server message', ...over });

describe('describeError', () => {
  it.each([
    ['NETWORK_ERROR', 'Could not reach the Bayline server'],
    ['FORBIDDEN', 'role does not allow'],
    ['TRANSITION_IN_PROGRESS', 'already switching'],
    ['COMMAND_NOT_ALLOWED', 'current mode does not accept'],
    ['IDEMPOTENCY_KEY_REUSED', 'different request'],
    ['JUNCTION_BUSY', 'safe to retry'],
    ['SERVICE_UNAVAILABLE', 'database'],
    ['EVENT_ID_CONFLICT', 'different junction'],
  ])('maps %s to plain English without echoing the server message', (code, fragment) => {
    const v = describeError(err({ code }));
    expect(v.message).toContain(fragment);
    expect(v.message).not.toContain('raw server message');
  });

  it('includes the retry delay for RATE_LIMITED', () => {
    expect(describeError(err({ code: 'RATE_LIMITED', status: 429, retryAfter: 12 })).message).toContain('12 s');
  });

  it('maps CANNOT_MODIFY_SELF and the session-ended codes to plain English', () => {
    expect(describeError(err({ code: 'CANNOT_MODIFY_SELF', status: 409 })).message).toContain('cannot change your own');
    for (const code of ['SESSION_EXPIRED', 'SESSION_REVOKED', 'session_revoked', 'UNAUTHENTICATED']) {
      expect(describeError(err({ code, status: 401 })).title).toBe('Signed out');
    }
  });

  it('shows the request id only for unexpected errors', () => {
    const unexpected = describeError(err({ code: 'INTERNAL_ERROR', status: 500, requestId: 'abc-1' }));
    expect(unexpected).toMatchObject({ showRequestId: true, requestId: 'abc-1' });
    expect(describeError(err({ code: 'FORBIDDEN', status: 403, requestId: 'abc-2' })).showRequestId).toBe(false);
    expect(describeError(err({ code: 'SOMETHING_NEW', status: 418 })).showRequestId).toBe(true);
  });

  it('never leaks the text of a non-ApiError (stack traces, strings)', () => {
    const v = describeError(new Error('boom at /srv/app.py:12'));
    expect(JSON.stringify(v)).not.toContain('boom');
  });
});

describe('withSameKeyRetry', () => {
  it('retries network errors and 5xx, then returns', async () => {
    const fn = vi.fn().mockRejectedValueOnce(err({ code: 'NETWORK_ERROR', status: 0 })).mockRejectedValueOnce(err({ code: 'JUNCTION_BUSY', status: 503 })).mockResolvedValue('done');
    const onRetry = vi.fn();
    await expect(withSameKeyRetry(fn, { baseMs: 1, onRetry })).resolves.toBe('done');
    expect(fn).toHaveBeenCalledTimes(3);
    expect(onRetry).toHaveBeenCalledTimes(2);
  });

  it('does not retry 4xx, and gives up after the retry budget', async () => {
    const conflict = vi.fn().mockRejectedValue(err({ code: 'TRANSITION_IN_PROGRESS', status: 409 }));
    await expect(withSameKeyRetry(conflict, { baseMs: 1 })).rejects.toMatchObject({ code: 'TRANSITION_IN_PROGRESS' });
    expect(conflict).toHaveBeenCalledTimes(1);
    const down = vi.fn().mockRejectedValue(err({ code: 'NETWORK_ERROR', status: 0 }));
    await expect(withSameKeyRetry(down, { baseMs: 1, retries: 2 })).rejects.toMatchObject({ code: 'NETWORK_ERROR' });
    expect(down).toHaveBeenCalledTimes(3);
  });

  it('does not treat 429 as retryable (the user waits for Retry-After instead)', () => {
    expect(isRetryable(err({ code: 'RATE_LIMITED', status: 429 }))).toBe(false);
    expect(isRetryable(new Error('x'))).toBe(false);
  });
});

describe('time helpers', () => {
  it('toOffsetIso always carries an explicit offset and round-trips to the same instant', () => {
    const d = new Date('2026-12-07T04:15:30Z');
    const s = toOffsetIso(d);
    expect(s).toMatch(/^2026-12-0[67]T\d{2}:\d{2}:30[+-]\d{2}:\d{2}$/);
    expect(Date.parse(s)).toBe(d.getTime());
  });
  it('formats countdowns', () => {
    expect(formatSeconds(0)).toBe('0s');
    expect(formatSeconds(9.2)).toBe('10s');
    expect(formatSeconds(75)).toBe('1m 15s');
  });
});

describe('topology helpers', () => {
  const groups = [{ name: 'NORTH', directions: ['NORTH'] }, { name: 'CROSS', directions: ['EAST', 'WEST'] }];
  it('interleaves and finds green groups / divergences', () => {
    expect(interleavedDirections(groups).map((d) => d.direction)).toEqual(['NORTH', 'EAST', 'WEST']);
    expect(greenGroups(groups, { NORTH: 'RED', EAST: 'GREEN', WEST: 'GREEN' })).toEqual(['CROSS']);
    expect(divergentDirections(['NORTH', 'EAST'], { NORTH: 'GREEN', EAST: 'RED' }, { NORTH: 'RED', EAST: 'RED' })).toEqual(['NORTH']);
    expect(divergentDirections(['NORTH'], { NORTH: 'RED' }, {})).toEqual(['NORTH']);
  });
});

describe('roles', () => {
  const u = (role: User['role']): User => ({ id: 1, email: 'a@b.c', role });
  it('orders VIEWER < OPERATOR < ADMIN', () => {
    expect(hasRole(u('VIEWER'), 'OPERATOR')).toBe(false);
    expect(hasRole(u('OPERATOR'), 'OPERATOR')).toBe(true);
    expect(hasRole(u('OPERATOR'), 'ADMIN')).toBe(false);
    expect(hasRole(u('ADMIN'), 'OPERATOR')).toBe(true);
    expect(hasRole(null, 'VIEWER')).toBe(false);
  });
});
