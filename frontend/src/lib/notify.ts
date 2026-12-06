import { toast } from 'sonner';
import { isApiError } from '@/api/errors';
import { describeError } from './errors';

let rateTimer: ReturnType<typeof setInterval> | undefined;

/** A single toast that counts down until the rate limit lifts. */
export function notifyRateLimited(seconds: number): void {
  let left = Math.max(1, Math.ceil(seconds));
  const show = () =>
    toast.error(`Too many requests. You can try again in ${left} s.`, { id: 'rate-limit', duration: Infinity });
  show();
  clearInterval(rateTimer);
  rateTimer = setInterval(() => {
    left -= 1;
    if (left <= 0) {
      clearInterval(rateTimer);
      toast.dismiss('rate-limit');
    } else {
      show();
    }
  }, 1000);
}

/** Global handling for errors that no single form owns (used by the query cache). */
export function notifyGlobalError(error: unknown): void {
  if (!isApiError(error)) return;
  if (error.code === 'RATE_LIMITED') notifyRateLimited(error.retryAfter ?? 5);
  else if (error.code === 'FORBIDDEN') toast.error(describeError(error).message, { id: 'forbidden' });
}
