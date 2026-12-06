import { useMutation } from '@tanstack/react-query';
import { isApiError } from '@/api/errors';
import { notifyRateLimited } from './notify';
import { useCooldown } from './useCooldown';

/**
 * A mutation with the console's standard guards: disabled while in flight, and on 429 a countdown toast plus a cooldown
 * that keeps the triggering control disabled until Retry-After has passed.
 */
export function useGuardedMutation<TArgs, TData>(mutationFn: (args: TArgs) => Promise<TData>) {
  const cooldown = useCooldown();
  const mutation = useMutation<TData, unknown, TArgs>({
    mutationFn,
    retry: false,
    onError: (error) => {
      if (isApiError(error) && error.code === 'RATE_LIMITED') {
        const seconds = error.retryAfter ?? 5;
        cooldown.start(seconds);
        notifyRateLimited(seconds);
      }
    },
  });
  const { mutateAsync } = mutation;
  /** Resolves to the result, or undefined when it failed (the failure is exposed as `error`). */
  const run = async (args: TArgs): Promise<TData | undefined> => {
    try {
      return await mutateAsync(args);
    } catch {
      return undefined;
    }
  };
  return {
    run,
    pending: mutation.isPending,
    error: mutation.error,
    reset: mutation.reset,
    cooldown: cooldown.remaining,
    /** True while a request is in flight or the rate-limit cooldown runs. */
    blocked: mutation.isPending || cooldown.active,
  };
}
