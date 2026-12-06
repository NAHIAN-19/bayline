import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { fail, jsonResponse, ok, TOKEN_DATA } from '@/test/utils';
import { request, signOutEverywhere } from './client';
import { connectivity } from './connectivity';
import { api } from './endpoints';
import { session } from './session';

const fetchMock = vi.fn<typeof fetch>();
const schema = z.object({ hello: z.string() });
const user = { id: 1, email: 'op@example.com', role: 'OPERATOR' } as const;
const urlOf = (i: number) => new URL(String(fetchMock.mock.calls[i]?.[0]), 'http://x');

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.clear(null);
  connectivity.reset();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('new HTTP verbs and data-less envelopes', () => {
  it('sends PUT, PATCH and DELETE with the right method and body', async () => {
    session.set('tok', user);
    fetchMock.mockImplementation(async () => ok({ hello: 'x' }));
    await request('/api/x', { schema, method: 'PUT', body: { a: 1 } });
    await request('/api/x', { schema, method: 'PATCH', body: { b: 2 } });
    await request('/api/x', { schema, method: 'DELETE' });
    expect(fetchMock.mock.calls.map((c) => c[1]?.method)).toEqual(['PUT', 'PATCH', 'DELETE']);
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ a: 1 });
    expect(fetchMock.mock.calls[2]?.[1]?.body).toBeUndefined();
  });

  it('accepts a success envelope with no data (session revoke, password change)', async () => {
    session.set('tok', user);
    fetchMock.mockImplementation(async () => jsonResponse(200, { success: true, message: 'Done.' }));
    await expect(api.revokeSession('11111111-1111-1111-1111-111111111111')).resolves.toBeUndefined();
    await expect(api.changePassword({ current_password: 'a', new_password: 'b' })).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe('DELETE');
    expect(urlOf(0).pathname).toBe('/api/auth/sessions/11111111-1111-1111-1111-111111111111');
    expect(urlOf(1).pathname).toBe('/api/auth/password');
  });
});

describe('429 token bucket', () => {
  it('rounds a fractional extra.retry_after_seconds up and prefers the header', async () => {
    fetchMock.mockResolvedValueOnce(fail(429, 'RATE_LIMITED', { extra: { retry_after_seconds: 2.2 } }));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ code: 'RATE_LIMITED', retryAfter: 3 });
    fetchMock.mockResolvedValueOnce(fail(429, 'RATE_LIMITED', { extra: { retry_after_seconds: 2.2 }, headers: { 'Retry-After': '5' } }));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ retryAfter: 5 });
  });

  it('ignores a null extra.retry_after_seconds', async () => {
    fetchMock.mockResolvedValueOnce(fail(429, 'RATE_LIMITED', { extra: { retry_after_seconds: null } }));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ retryAfter: null });
  });
});

describe('revoked sessions never loop', () => {
  it('a session_revoked 401 ends the session at once, without a refresh attempt', async () => {
    session.set('tok', user);
    fetchMock.mockResolvedValueOnce(fail(401, 'session_revoked'));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ code: 'SESSION_EXPIRED', status: 401 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(session.getSnapshot()).toEqual({ user: null, endReason: 'revoked' });
  });

  it('stragglers that 401 after the session already ended do not each fire a refresh', async () => {
    session.set('tok', user);
    let release: () => void = () => undefined;
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === '/api/auth/refresh') return fail(401, 'SESSION_EXPIRED');
      if (String(input) === '/api/late') await new Promise<void>((r) => (release = r));
      return fail(401, 'UNAUTHENTICATED');
    });
    const late = request('/api/late', { schema }).catch((e: unknown) => e);
    await expect(request('/api/first', { schema })).rejects.toMatchObject({ code: 'SESSION_EXPIRED' });
    expect(session.getToken()).toBeNull();
    release();
    expect(await late).toMatchObject({ code: 'SESSION_EXPIRED' });
    const refreshes = fetchMock.mock.calls.filter((c) => String(c[0]) === '/api/auth/refresh');
    expect(refreshes).toHaveLength(1);
  });

  it('a wrong current password (401 INVALID_CREDENTIALS) is not treated as an expired session', async () => {
    session.set('tok', user);
    fetchMock.mockResolvedValueOnce(fail(401, 'INVALID_CREDENTIALS'));
    await expect(api.changePassword({ current_password: 'x', new_password: 'y' })).rejects.toMatchObject({ code: 'INVALID_CREDENTIALS' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(session.getToken()).toBe('tok');
  });

  it('refreshes once after a plain UNAUTHENTICATED (the real backend code for a revoked session) and then signs out when refresh says no', async () => {
    session.set('tok', user);
    fetchMock.mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED')).mockResolvedValueOnce(fail(401, 'SESSION_EXPIRED'));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ code: 'SESSION_EXPIRED' });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(session.getSnapshot().endReason).toBe('expired');
  });
});

describe('signOutEverywhere', () => {
  it('posts { everywhere: true } with the cookie and clears the session on success', async () => {
    session.set('tok', user);
    fetchMock.mockResolvedValueOnce(jsonResponse(200, { success: true, message: 'Signed out.' }));
    await signOutEverywhere();
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toBe('/api/auth/logout');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include', headers: { 'X-Requested-With': 'XMLHttpRequest' } });
    expect(JSON.parse(String(init?.body))).toEqual({ everywhere: true });
    expect(session.getSnapshot()).toEqual({ user: null, endReason: 'signed_out' });
  });

  it('does NOT pretend: a 429 or a network failure throws and keeps the session', async () => {
    session.set('tok', user);
    fetchMock.mockResolvedValueOnce(fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '9' } }));
    await expect(signOutEverywhere()).rejects.toMatchObject({ code: 'RATE_LIMITED', retryAfter: 9 });
    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    await expect(signOutEverywhere()).rejects.toMatchObject({ code: 'NETWORK_ERROR' });
    expect(session.getToken()).toBe('tok');
  });
});

describe('endpoint query strings', () => {
  beforeEach(() => {
    session.set('tok', user);
  });

  it('lists junctions with search, mode, controller_status, sort and limit (and nothing unknown)', async () => {
    fetchMock.mockImplementation(async () => ok([]));
    await api.listJunctions({ search: 'gate', mode: 'FAIL_SAFE', controller_status: 'OFFLINE', sort: '-updated_at', limit: 25 });
    const q = urlOf(0).searchParams;
    expect(urlOf(0).pathname).toBe('/api/junctions');
    expect(Object.fromEntries(q)).toEqual({ search: 'gate', mode: 'FAIL_SAFE', controller_status: 'OFFLINE', sort: '-updated_at', limit: '25' });
    await api.listJunctions();
    expect(urlOf(1).search).toBe('');
  });

  it('sends the history filters: actor_type, search, sort=oldest, repeated event_type and the cursor; omits default sort', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [], next_cursor: null }));
    await api.history('jid', { event_type: ['QUEUE_HOLD_SET', 'VEHICLE_EXPIRED'], actor_type: 'OPERATOR', search: ' TRUCK-7 ', sort: 'oldest' }, 42);
    const q = urlOf(0).searchParams;
    expect(q.getAll('event_type')).toEqual(['QUEUE_HOLD_SET', 'VEHICLE_EXPIRED']);
    expect(q.get('actor_type')).toBe('OPERATOR');
    expect(q.get('search')).toBe('TRUCK-7');
    expect(q.get('sort')).toBe('oldest');
    expect(q.get('cursor')).toBe('42');
    await api.history('jid', { sort: 'newest' }, undefined);
    expect(urlOf(1).searchParams.has('sort')).toBe(false);
  });

  it('lists users and devices with search / filters / sort / offset paging', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [], total: 0, limit: 20, offset: 40 }));
    await api.listUsers({ search: 'ann', role: 'OPERATOR', is_active: false, sort: '-created_at', limit: 20, offset: 40 });
    expect(urlOf(0).pathname).toBe('/api/users');
    expect(Object.fromEntries(urlOf(0).searchParams)).toEqual({ search: 'ann', role: 'OPERATOR', is_active: 'false', sort: '-created_at', limit: '20', offset: '40' });
    await api.listDevices({ scope: 'CONTROLLER', is_active: true, sort: 'name' });
    expect(urlOf(1).pathname).toBe('/api/devices');
    expect(Object.fromEntries(urlOf(1).searchParams)).toEqual({ scope: 'CONTROLLER', is_active: 'true', sort: 'name' });
  });

  it('uses PUT/DELETE on queue-hold and PATCH on a junction', async () => {
    fetchMock.mockImplementation(async () => new Response('{}', { status: 500 }));
    await api.setQueueHold('jid', 600).catch(() => undefined);
    await api.setQueueHold('jid').catch(() => undefined);
    await api.releaseQueueHold('jid').catch(() => undefined);
    await api.updateJunction('jid', { name: 'N' }).catch(() => undefined);
    expect(fetchMock.mock.calls.map((c) => [c[1]?.method, new URL(String(c[0]), 'http://x').pathname])).toEqual([
      ['PUT', '/api/junctions/jid/queue-hold'],
      ['PUT', '/api/junctions/jid/queue-hold'],
      ['DELETE', '/api/junctions/jid/queue-hold'],
      ['PATCH', '/api/junctions/jid'],
    ]);
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ ttl_seconds: 600 });
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toEqual({});
  });

  it('health is the liveness URL (the old /api/health/ready is gone)', async () => {
    fetchMock.mockResolvedValueOnce(ok({ status: 'ok' }));
    await api.health();
    expect(urlOf(0).pathname + urlOf(0).search).toBe('/api/health');
  });
});

describe('refresh keeps working', () => {
  it('a normal 401 still refreshes and retries once', async () => {
    session.set('old', user);
    fetchMock.mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED')).mockResolvedValueOnce(ok(TOKEN_DATA('new'))).mockResolvedValueOnce(ok({ hello: 'again' }));
    await expect(request('/api/x', { schema })).resolves.toEqual({ hello: 'again' });
  });
});
