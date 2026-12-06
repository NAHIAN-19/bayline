import { useQueryClient } from '@tanstack/react-query';
import { WifiOff } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { connectivity, useConnectivity } from '@/api/connectivity';
import { api } from '@/api/endpoints';
import { Button } from './ui/button';

/**
 * Global banner. API down (network error / 502 / 503 / 504): probes /api/health on an interval and on Retry, and
 * refetches everything once it answers. Stream down alone: the socket reconnects by itself, data keeps flowing by polling.
 */
export function ErrorBanner({ probeIntervalMs = 5000 }: { probeIntervalMs?: number }) {
  const { apiDown, streamDown } = useConnectivity();
  const queryClient = useQueryClient();
  const [checking, setChecking] = useState(false);
  const wasDown = useRef(false);

  const probe = useCallback(async () => {
    setChecking(true);
    try {
      await api.health();
    } catch {
      // still down: the API client has already flagged it
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    if (!apiDown) return;
    const timer = setInterval(() => void probe(), probeIntervalMs);
    return () => clearInterval(timer);
  }, [apiDown, probe, probeIntervalMs]);

  useEffect(() => {
    if (apiDown) wasDown.current = true;
    else if (wasDown.current) {
      wasDown.current = false;
      void queryClient.invalidateQueries();
    }
  }, [apiDown, queryClient]);

  if (!apiDown && !streamDown) return null;
  const text = apiDown
    ? 'Cannot reach the Bayline server. What you see may be out of date. Retrying automatically.'
    : 'Live stream reconnecting. Showing polled data (refreshed every 2 seconds).';
  return (
    <div role="alert" className="border-b border-amber-400 bg-amber-100 text-amber-950">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-2 text-sm">
        <WifiOff aria-hidden="true" size={18} />
        <p className="flex-1 font-medium">{text}</p>
        <Button
          size="sm"
          disabled={checking}
          onClick={() => {
            connectivity.requestRetry();
            void probe();
          }}
        >
          {checking ? 'Checking...' : 'Retry now'}
        </Button>
      </div>
    </div>
  );
}
