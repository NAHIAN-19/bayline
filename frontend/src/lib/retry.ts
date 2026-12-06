import { isApiError } from '@/api/errors';

const RETRYABLE_STATUS = new Set([500, 502, 503, 504]);

/** Network failures and 5xx are retried (with the SAME idempotency key / event id). 429 and 4xx are not. */
export function isRetryable(error: unknown): boolean {
  return isApiError(error) && (error.isNetwork || RETRYABLE_STATUS.has(error.status));
}

export interface RetryOptions {
  retries?: number;
  baseMs?: number;
  maxMs?: number;
  onRetry?: (attempt: number, error: unknown) => void;
  signal?: AbortSignal;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    });
  });
}

/**
 * Run `fn` again after a retryable failure. Callers create the idempotency key / event id ONCE, outside `fn`, so every
 * attempt carries the same one and the server applies it at most once.
 */
export async function withSameKeyRetry<T>(fn: () => Promise<T>, opts: RetryOptions = {}): Promise<T> {
  const { retries = 3, baseMs = 500, maxMs = 5000 } = opts;
  for (let attempt = 0; ; attempt++) {
    try {
      return await fn();
    } catch (error) {
      if (attempt >= retries || !isRetryable(error)) throw error;
      opts.onRetry?.(attempt + 1, error);
      const hinted = isApiError(error) && error.retryAfter != null ? error.retryAfter * 1000 : null;
      await sleep(Math.min(maxMs, hinted ?? baseMs * 2 ** attempt), opts.signal);
    }
  }
}
