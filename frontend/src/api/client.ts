import type { z } from 'zod';
import { apiUrl } from '@/lib/config';
import { connectivity } from './connectivity';
import { ApiError, flattenFields, networkError, parseRetryAfter } from './errors';
import { errorEnvelopeSchema, tokenSchema, type TokenData } from './schemas';
import { session } from './session';

export interface ApiResult<T> {
  status: number;
  data: T;
}

type QueryValue = string | number | undefined | Array<string | number>;

export interface RequestOptions<S extends z.ZodType> {
  schema: S;
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, QueryValue>;
  headers?: Record<string, string>;
  /** Attach the Bearer token and refresh-once on 401. Default true. */
  auth?: boolean;
  signal?: AbortSignal;
}

interface Raw {
  status: number;
  headers: Headers;
  body: unknown;
}

const REFRESH_HEADERS = { 'X-Requested-With': 'XMLHttpRequest', Accept: 'application/json' };

function buildUrl(path: string, query?: Record<string, QueryValue>): string {
  if (!query) return apiUrl(path);
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined) continue;
    if (Array.isArray(value)) value.forEach((v) => params.append(key, String(v)));
    else params.append(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${apiUrl(path)}?${qs}` : apiUrl(path);
}

function isAbort(e: unknown): boolean {
  return e instanceof DOMException && e.name === 'AbortError';
}

async function perform(url: string, init: RequestInit): Promise<Raw> {
  try {
    const res = await fetch(url, init);
    const text = await res.text();
    let body: unknown;
    try {
      body = text ? JSON.parse(text) : undefined;
    } catch {
      body = undefined; // proxies return HTML on 502/503/504: classify by status, never show it
    }
    return { status: res.status, headers: res.headers, body };
  } catch (e) {
    if (isAbort(e)) throw e;
    connectivity.apiDown();
    throw networkError();
  }
}

function noteReachability(raw: Raw, code: string | null) {
  const gatewayDown = [502, 503, 504].includes(raw.status) && code !== 'JUNCTION_BUSY';
  if (gatewayDown) connectivity.apiDown();
  else connectivity.apiUp();
}

function codeOf(raw: Raw): string | null {
  const parsed = errorEnvelopeSchema.safeParse(raw.body);
  return parsed.success ? parsed.data.error.code : null;
}

const FALLBACK_CODES: Record<number, string> = {
  400: 'VALIDATION_ERROR',
  401: 'UNAUTHENTICATED',
  403: 'FORBIDDEN',
  404: 'NOT_FOUND',
  429: 'RATE_LIMITED',
  502: 'SERVICE_UNAVAILABLE',
  503: 'SERVICE_UNAVAILABLE',
  504: 'SERVICE_UNAVAILABLE',
};

function toApiError(raw: Raw): ApiError {
  const parsed = errorEnvelopeSchema.safeParse(raw.body);
  const requestId = raw.headers.get('X-Request-ID');
  const extra = parsed.success ? (parsed.data.error.extra ?? {}) : {};
  // Token-bucket throttling sends both the header and `extra.retry_after_seconds` (which may be fractional): round UP.
  const fromExtra =
    typeof extra.retry_after_seconds === 'number' && Number.isFinite(extra.retry_after_seconds)
      ? Math.max(0, Math.ceil(extra.retry_after_seconds))
      : null;
  const retryAfter = parseRetryAfter(raw.headers.get('Retry-After')) ?? fromExtra;
  if (parsed.success) {
    const rawFields = parsed.data.error.fields;
    const hasFields = rawFields != null && typeof rawFields === 'object' && Object.keys(rawFields).length > 0;
    return new ApiError({
      status: raw.status,
      code: parsed.data.error.code,
      message: (parsed.data.message ?? '').slice(0, 300),
      fields: hasFields ? flattenFields(rawFields) : {},
      extra,
      requestId,
      retryAfter,
    });
  }
  // Unknown shape: never surface its text.
  const code = FALLBACK_CODES[raw.status] ?? (raw.status >= 500 ? 'INTERNAL_ERROR' : 'UNEXPECTED_RESPONSE');
  return new ApiError({ status: raw.status, code, message: '', requestId, retryAfter });
}

function finish<S extends z.ZodType>(raw: Raw, schema: S): ApiResult<z.infer<S>> {
  noteReachability(raw, codeOf(raw));
  if (raw.status >= 400) throw toApiError(raw);
  const data = (raw.body as { data?: unknown } | undefined)?.data;
  const parsed = schema.safeParse(data);
  if (!parsed.success) {
    console.error('Unexpected API response shape', parsed.error.issues);
    throw new ApiError({
      status: raw.status,
      code: 'BAD_RESPONSE',
      message: 'The server sent an unexpected response.',
      requestId: raw.headers.get('X-Request-ID'),
    });
  }
  return { status: raw.status, data: parsed.data };
}

async function send<S extends z.ZodType>(path: string, opts: RequestOptions<S>, token: string | null): Promise<Raw> {
  const headers: Record<string, string> = { Accept: 'application/json', ...opts.headers };
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;
  return perform(buildUrl(path, opts.query), {
    method: opts.method ?? 'GET',
    headers,
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    signal: opts.signal,
    credentials: 'same-origin',
  });
}

// ---- single-flight refresh ---------------------------------------------------------------------------------

let inflightRefresh: Promise<TokenData> | null = null;

async function doRefresh(): Promise<TokenData> {
  const raw = await perform(buildUrl('/api/auth/refresh'), {
    method: 'POST',
    headers: REFRESH_HEADERS,
    credentials: 'include',
  });
  noteReachability(raw, codeOf(raw));
  if (raw.status === 200) {
    const parsed = tokenSchema.safeParse((raw.body as { data?: unknown } | undefined)?.data);
    if (parsed.success) {
      session.set(parsed.data.access, parsed.data.user);
      return parsed.data;
    }
    throw new ApiError({
      status: 200,
      code: 'BAD_RESPONSE',
      message: 'The server sent an unexpected response.',
      requestId: raw.headers.get('X-Request-ID'),
    });
  }
  const err = toApiError(raw);
  // Only a definite "no" from the server ends the session. 429 / 5xx / network leave it for a later retry.
  if (raw.status === 400 || raw.status === 401 || raw.status === 403) {
    session.clear('expired');
    throw new ApiError({
      status: 401,
      code: 'SESSION_EXPIRED',
      message: 'Your session has expired.',
      requestId: err.requestId,
    });
  }
  throw err;
}

/** Concurrent callers share ONE refresh request (refresh tokens are single-use, so a second call would fail). */
export function refreshSession(): Promise<TokenData> {
  if (!inflightRefresh) {
    inflightRefresh = doRefresh().finally(() => {
      inflightRefresh = null;
    });
  }
  return inflightRefresh;
}

function sessionExpired(raw: Raw): ApiError {
  return new ApiError({
    status: 401,
    code: 'SESSION_EXPIRED',
    message: 'Your session has expired.',
    requestId: raw.headers.get('X-Request-ID'),
  });
}

/** Codes meaning "this sign-in was ended on the server" (deactivated, role changed, signed out elsewhere). A refresh cannot fix it. */
function isRevoked(code: string | null): boolean {
  return code !== null && code.toUpperCase() === 'SESSION_REVOKED';
}

async function ensureRefreshed(tokenUsed: string | null): Promise<void> {
  if (inflightRefresh) {
    await inflightRefresh;
    return;
  }
  const now = session.getToken();
  if (now && now !== tokenUsed) return; // somebody already refreshed since this request was sent
  await refreshSession();
}

export async function requestWithMeta<S extends z.ZodType>(
  path: string,
  opts: RequestOptions<S>,
): Promise<ApiResult<z.infer<S>>> {
  const useAuth = opts.auth !== false;
  const tokenUsed = useAuth ? session.getToken() : null;
  let raw = await send(path, opts, tokenUsed);
  if (useAuth && raw.status === 401 && codeOf(raw) !== 'INVALID_CREDENTIALS') {
    if (isRevoked(codeOf(raw))) {
      session.clear('revoked'); // the server said this sign-in is over: no refresh attempt, straight to the sign-in screen
      throw sessionExpired(raw);
    }
    // Another request already ended the session: do not fire a refresh per straggler, that is how loops start.
    if (tokenUsed !== null && session.getToken() === null) throw sessionExpired(raw);
    await ensureRefreshed(tokenUsed);
    raw = await send(path, opts, session.getToken());
    if (raw.status === 401) {
      session.clear('expired');
      throw sessionExpired(raw);
    }
  }
  return finish(raw, opts.schema);
}

export async function request<S extends z.ZodType>(path: string, opts: RequestOptions<S>): Promise<z.infer<S>> {
  return (await requestWithMeta(path, opts)).data;
}

/** Logout is best effort: the server clears the cookie; we always drop the in-memory session. */
export async function postLogout(): Promise<void> {
  try {
    await perform(buildUrl('/api/auth/logout'), { method: 'POST', headers: REFRESH_HEADERS, credentials: 'include' });
  } catch {
    // offline: the refresh cookie simply expires on its own
  } finally {
    session.clear('signed_out');
  }
}

/**
 * Sign out of EVERY device. Unlike plain logout this must not pretend: if the server did not confirm (offline, 429, 5xx)
 * it throws and keeps the session, so the user knows other devices are still signed in.
 */
export async function signOutEverywhere(): Promise<void> {
  const raw = await perform(buildUrl('/api/auth/logout'), {
    method: 'POST',
    headers: { ...REFRESH_HEADERS, 'Content-Type': 'application/json' },
    body: JSON.stringify({ everywhere: true }),
    credentials: 'include',
  });
  noteReachability(raw, codeOf(raw));
  if (raw.status >= 400) throw toApiError(raw);
  session.clear('signed_out');
}
