import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { fail, ok, TOKEN_DATA } from '@/test/utils';
import { request, requestWithMeta } from './client';
import { connectivity } from './connectivity';
import { ApiError, flattenFields, parseRetryAfter } from './errors';
import { session } from './session';

const fetchMock = vi.fn<typeof fetch>();
const schema = z.object({ hello: z.string() });
const user = { id: 1, email: 'op@example.com', role: 'OPERATOR' } as const;

function auth(init: RequestInit | undefined): string | null {
  return (init?.headers as Record<string, string> | undefined)?.Authorization ?? null;
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.clear(null);
  connectivity.reset();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('envelope parsing', () => {
  it('returns data and status from a success envelope and sends the bearer token', async () => {
    session.set('tok-1', user);
    fetchMock.mockResolvedValueOnce(ok({ hello: 'world' }, 201));
    const res = await requestWithMeta('/api/x', { schema });
    expect(res).toEqual({ status: 201, data: { hello: 'world' } });
    expect(auth(fetchMock.mock.calls[0]?.[1])).toBe('Bearer tok-1');
  });

  it('fails visibly (BAD_RESPONSE) when the data does not match the schema', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    fetchMock.mockResolvedValueOnce(ok({ hello: 42 }));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ code: 'BAD_RESPONSE' });
  });

  it('never keeps the access token in web storage', () => {
    session.set('secret-token', user);
    expect(JSON.stringify({ ...localStorage })).not.toContain('secret-token');
    expect(JSON.stringify({ ...sessionStorage })).not.toContain('secret-token');
  });
});

describe('error mapping', () => {
  it('maps the error envelope to a typed ApiError keyed by code, with request id', async () => {
    fetchMock.mockResolvedValueOnce(fail(409, 'TRANSITION_IN_PROGRESS', { extra: { mode: 'AUTOMATIC' } }));
    const err = await request('/api/x', { schema }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: 'TRANSITION_IN_PROGRESS', requestId: 'req-123', extra: { mode: 'AUTOMATIC' } });
  });

  it('flattens validation fields, including nested list errors', async () => {
    fetchMock.mockResolvedValueOnce(
      fail(400, 'VALIDATION_ERROR', { fields: { code: ['Bad code.'], phase_groups: [{}, { directions: ['Duplicate N.'] }] } }),
    );
    const err = (await request('/api/x', { schema }).catch((e: unknown) => e)) as ApiError;
    expect(err.fields).toEqual({ code: ['Bad code.'], 'phase_groups.1.directions': ['Duplicate N.'] });
  });

  it('never surfaces text from an unknown error shape (HTML from a proxy)', async () => {
    fetchMock.mockResolvedValueOnce(new Response('<html>Bad gateway <script>x</script></html>', { status: 502 }));
    const err = (await request('/api/x', { schema }).catch((e: unknown) => e)) as ApiError;
    expect(err).toMatchObject({ status: 502, code: 'SERVICE_UNAVAILABLE', message: '' });
    expect(connectivity.get().apiDown).toBe(true);
  });

  it('treats JUNCTION_BUSY 503 as busy, not as the backend being down', async () => {
    fetchMock.mockResolvedValueOnce(fail(503, 'JUNCTION_BUSY', { headers: { 'Retry-After': '1' } }));
    const err = (await request('/api/x', { schema }).catch((e: unknown) => e)) as ApiError;
    expect(err).toMatchObject({ code: 'JUNCTION_BUSY', retryAfter: 1 });
    expect(connectivity.get().apiDown).toBe(false);
  });

  it('turns a network failure into a typed offline error and flags connectivity', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const err = (await request('/api/x', { schema }).catch((e: unknown) => e)) as ApiError;
    expect(err).toMatchObject({ status: 0, code: 'NETWORK_ERROR', isNetwork: true });
    expect(connectivity.get().apiDown).toBe(true);
  });

  it('clears the apiDown flag after any answer from the server', async () => {
    connectivity.apiDown();
    fetchMock.mockResolvedValueOnce(ok({ hello: 'x' }));
    await request('/api/x', { schema });
    expect(connectivity.get().apiDown).toBe(false);
  });
});

describe('Retry-After', () => {
  it('parses seconds, HTTP dates and garbage', () => {
    expect(parseRetryAfter('12')).toBe(12);
    expect(parseRetryAfter(' 0 ')).toBe(0);
    const now = Date.parse('2026-12-07T04:00:00Z');
    expect(parseRetryAfter('Mon, 07 Dec 2026 04:00:30 GMT', now)).toBe(30);
    expect(parseRetryAfter('Mon, 07 Dec 2026 03:00:00 GMT', now)).toBe(0);
    expect(parseRetryAfter('soon')).toBeNull();
    expect(parseRetryAfter(null)).toBeNull();
  });

  it('reads the header on a 429, falling back to extra.retry_after_seconds', async () => {
    fetchMock.mockResolvedValueOnce(fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '17' } }));
    expect(await request('/api/x', { schema }).catch((e: unknown) => e)).toMatchObject({ code: 'RATE_LIMITED', retryAfter: 17 });
    fetchMock.mockResolvedValueOnce(fail(429, 'RATE_LIMITED', { extra: { retry_after_seconds: 9 } }));
    expect(await request('/api/x', { schema }).catch((e: unknown) => e)).toMatchObject({ retryAfter: 9 });
  });
});

describe('401 -> refresh once -> retry', () => {
  it('refreshes with the cookie + X-Requested-With, then retries the original call with the new token', async () => {
    session.set('old', user);
    fetchMock
      .mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED'))
      .mockResolvedValueOnce(ok(TOKEN_DATA('new')))
      .mockResolvedValueOnce(ok({ hello: 'again' }));
    const data = await request('/api/x', { schema });
    expect(data).toEqual({ hello: 'again' });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const [first, refresh, retry] = fetchMock.mock.calls;
    expect(auth(first?.[1])).toBe('Bearer old');
    expect(String(refresh?.[0])).toBe('/api/auth/refresh');
    expect(refresh?.[1]).toMatchObject({ method: 'POST', credentials: 'include', headers: { 'X-Requested-With': 'XMLHttpRequest' } });
    expect(refresh?.[1]?.body).toBeUndefined();
    expect(auth(retry?.[1])).toBe('Bearer new');
    expect(session.getToken()).toBe('new');
  });

  it('single-flight: three concurrent 401s trigger exactly ONE refresh call', async () => {
    session.set('old', user);
    let refreshCalls = 0;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/auth/refresh') {
        refreshCalls += 1;
        await new Promise((r) => setTimeout(r, 20)); // slow enough that all three 401s land while it is in flight
        return ok(TOKEN_DATA('new'));
      }
      return auth(init) === 'Bearer new' ? ok({ hello: url }) : fail(401, 'UNAUTHENTICATED');
    });
    const results = await Promise.all([
      request('/api/a', { schema }),
      request('/api/b', { schema }),
      request('/api/c', { schema }),
    ]);
    expect(results.map((r) => r.hello)).toEqual(['/api/a', '/api/b', '/api/c']);
    expect(refreshCalls).toBe(1);
  });

  it('does not refresh when another request already did (token changed since the call was sent)', async () => {
    session.set('old', user);
    fetchMock.mockImplementation(async (input, init) => {
      if (String(input) === '/api/slow') {
        await new Promise((r) => setTimeout(r, 30));
        return auth(init) === 'Bearer new' ? ok({ hello: 'slow' }) : fail(401, 'UNAUTHENTICATED');
      }
      if (String(input) === '/api/auth/refresh') return ok(TOKEN_DATA('new'));
      return auth(init) === 'Bearer new' ? ok({ hello: 'fast' }) : fail(401, 'UNAUTHENTICATED');
    });
    await Promise.all([request('/api/slow', { schema }), request('/api/fast', { schema })]);
    const refreshes = fetchMock.mock.calls.filter((c) => String(c[0]) === '/api/auth/refresh');
    expect(refreshes).toHaveLength(1);
  });

  it('on refresh failure clears the session and rejects with SESSION_EXPIRED', async () => {
    session.set('old', user);
    fetchMock.mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED')).mockResolvedValueOnce(fail(401, 'SESSION_EXPIRED'));
    const err = await request('/api/x', { schema }).catch((e: unknown) => e);
    expect(err).toMatchObject({ code: 'SESSION_EXPIRED', status: 401 });
    expect(session.getToken()).toBeNull();
    expect(session.getSnapshot()).toEqual({ user: null, endReason: 'expired' });
    expect(fetchMock).toHaveBeenCalledTimes(2); // no retry of the original call
  });

  it('keeps the session when the refresh itself fails for a transient reason (network)', async () => {
    session.set('old', user);
    fetchMock.mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED')).mockRejectedValueOnce(new TypeError('offline'));
    const err = await request('/api/x', { schema }).catch((e: unknown) => e);
    expect(err).toMatchObject({ code: 'NETWORK_ERROR' });
    expect(session.getToken()).toBe('old');
  });

  it('gives up (and clears the session) if the retried call is still 401', async () => {
    session.set('old', user);
    fetchMock
      .mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED'))
      .mockResolvedValueOnce(ok(TOKEN_DATA('new')))
      .mockResolvedValueOnce(fail(401, 'UNAUTHENTICATED'));
    await expect(request('/api/x', { schema })).rejects.toMatchObject({ code: 'SESSION_EXPIRED' });
    expect(session.getToken()).toBeNull();
  });

  it('does not try to refresh on INVALID_CREDENTIALS (a wrong password is not an expired session)', async () => {
    fetchMock.mockResolvedValueOnce(fail(401, 'INVALID_CREDENTIALS'));
    await expect(request('/api/auth/login', { schema, method: 'POST', body: {}, auth: false })).rejects.toMatchObject({
      code: 'INVALID_CREDENTIALS',
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('flattenFields', () => {
  it('handles strings, lists, nested objects and non-field errors', () => {
    expect(flattenFields({ a: 'x', b: ['y', 'z'], c: { d: ['e'] } })).toEqual({ a: ['x'], b: ['y', 'z'], 'c.d': ['e'] });
    expect(flattenFields(['whole body wrong'])).toEqual({ non_field_errors: ['whole body wrong'] });
    expect(flattenFields({ g: [{ name: ['n0'] }, {}, { directions: { 1: ['bad'] } }] })).toEqual({
      'g.0.name': ['n0'],
      'g.2.directions.1': ['bad'],
    });
  });
});
