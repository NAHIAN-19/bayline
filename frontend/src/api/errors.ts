export type FieldErrors = Record<string, string[]>;

export interface ApiErrorInit {
  status: number;
  code: string;
  message: string;
  fields?: FieldErrors;
  extra?: Record<string, unknown>;
  requestId?: string | null;
  retryAfter?: number | null;
}

/** Every failed call surfaces as one of these. `status` 0 means the request never got an HTTP answer. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: FieldErrors;
  readonly extra: Record<string, unknown>;
  readonly requestId: string | null;
  readonly retryAfter: number | null;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.name = 'ApiError';
    this.status = init.status;
    this.code = init.code;
    this.fields = init.fields ?? {};
    this.extra = init.extra ?? {};
    this.requestId = init.requestId ?? null;
    this.retryAfter = init.retryAfter ?? null;
  }

  get isNetwork(): boolean {
    return this.code === 'NETWORK_ERROR';
  }
}

export function isApiError(e: unknown): e is ApiError {
  return e instanceof ApiError;
}

export function networkError(): ApiError {
  return new ApiError({ status: 0, code: 'NETWORK_ERROR', message: 'Could not reach the server.' });
}

/** Parse Retry-After: delta-seconds or an HTTP date. Returns whole seconds (>= 0) or null. */
export function parseRetryAfter(value: string | null | undefined, nowMs: number = Date.now()): number | null {
  if (value == null) return null;
  const trimmed = value.trim();
  if (trimmed === '') return null;
  if (/^\d+$/.test(trimmed)) return Number(trimmed);
  const when = Date.parse(trimmed);
  if (Number.isNaN(when)) return null;
  return Math.max(0, Math.ceil((when - nowMs) / 1000));
}

function messageOf(item: unknown): string[] {
  if (typeof item === 'string') return [item];
  if (typeof item === 'number' || typeof item === 'boolean') return [String(item)];
  return [];
}

/**
 * Normalise DRF-style `fields` into `{ "phase_groups.0.name": ["..."] }`. Handles strings, lists of strings,
 * nested objects and lists of objects (one entry per list item, empty `{}` items are skipped).
 */
export function flattenFields(raw: unknown, prefix = '', out: FieldErrors = {}): FieldErrors {
  const key = prefix || 'non_field_errors';
  if (raw == null) return out;
  if (Array.isArray(raw)) {
    const direct = raw.flatMap(messageOf);
    if (direct.length > 0 && direct.length === raw.length) {
      out[key] = [...(out[key] ?? []), ...direct];
      return out;
    }
    raw.forEach((item, i) => {
      const msgs = messageOf(item);
      if (msgs.length > 0) out[key] = [...(out[key] ?? []), ...msgs];
      else flattenFields(item, prefix ? `${prefix}.${i}` : String(i), out);
    });
    return out;
  }
  if (typeof raw === 'object') {
    for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
      flattenFields(v, prefix ? `${prefix}.${k}` : k, out);
    }
    return out;
  }
  const msgs = messageOf(raw);
  if (msgs.length > 0) out[key] = msgs;
  return out;
}
