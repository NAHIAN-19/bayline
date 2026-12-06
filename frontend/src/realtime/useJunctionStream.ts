import { useCallback, useEffect, useRef, useState } from 'react';
import { connectivity } from '@/api/connectivity';
import { api } from '@/api/endpoints';
import type { AuditItem } from '@/api/schemas';
import { wsUrl } from '@/lib/config';
import { JunctionStream, type StreamDeps, type StreamStatus } from './JunctionStream';
import { applySnapshot, type HeldSnapshot } from './snapshotStore';

export const defaultStreamDeps: StreamDeps = {
  fetchTicket: async () => (await api.wsTicket()).ticket,
  fetchSnapshot: (id) => api.getSnapshot(id),
  createSocket: (url) => new WebSocket(url),
  buildUrl: wsUrl,
  random: Math.random,
};

type Keyed<T> = { id: string | null; value: T };

/**
 * Live view of ONE junction: a single socket (cleaned up on unmount / junction switch), a version-guarded snapshot,
 * and a polling fallback while the socket is down. State is keyed by junction id so a switch never shows stale data.
 */
export function useJunctionStream(junctionId: string | null, deps: StreamDeps = defaultStreamDeps) {
  const [held, setHeld] = useState<Keyed<HeldSnapshot | null>>({ id: null, value: null });
  const [status, setStatus] = useState<Keyed<StreamStatus>>({ id: null, value: 'connecting' });
  const auditSubscribers = useRef(new Set<(item: AuditItem) => void>());
  const streamRef = useRef<JunctionStream | null>(null);

  useEffect(() => {
    if (!junctionId) return;
    const stream = new JunctionStream(junctionId, deps, {
      onSnapshot: (snapshot) => {
        const receivedAt = performance.now();
        setHeld((prev) => {
          const base = prev.id === junctionId ? prev.value : null;
          const next = applySnapshot(base, snapshot, receivedAt);
          return prev.id === junctionId && next === base ? prev : { id: junctionId, value: next };
        });
      },
      onAudit: (item) => auditSubscribers.current.forEach((cb) => cb(item)),
      onStatus: (value) => {
        connectivity.setStreamDown(value === 'polling');
        setStatus({ id: junctionId, value });
      },
    });
    streamRef.current = stream;
    stream.start();
    const offRetry = connectivity.onRetry(() => stream.reconnectNow());
    return () => {
      offRetry();
      stream.stop();
      streamRef.current = null;
      connectivity.setStreamDown(false);
    };
  }, [junctionId, deps]);

  const subscribeAudit = useCallback((cb: (item: AuditItem) => void) => {
    auditSubscribers.current.add(cb);
    return () => {
      auditSubscribers.current.delete(cb);
    };
  }, []);
  const reconnectNow = useCallback(() => streamRef.current?.reconnectNow(), []);

  return {
    held: held.id === junctionId ? held.value : null,
    status: status.id === junctionId ? status.value : ('connecting' as StreamStatus),
    subscribeAudit,
    reconnectNow,
  };
}
