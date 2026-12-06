import { QueryCache, QueryClient } from '@tanstack/react-query';
import { isApiError } from '@/api/errors';
import { notifyGlobalError } from '@/lib/notify';

const NO_RETRY = new Set([400, 401, 403, 404, 409, 429]);

export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({ onError: notifyGlobalError }),
    defaultOptions: {
      queries: {
        retry: (count, error) => !(isApiError(error) && NO_RETRY.has(error.status)) && count < 2,
        refetchOnWindowFocus: true,
        staleTime: 5_000,
      },
    },
  });
}
