import { useSyncExternalStore } from 'react';

/** Whether the backend (HTTP) and the live stream (WebSocket) are reachable. Drives the global ErrorBanner. */
export interface Connectivity {
  readonly apiDown: boolean;
  readonly streamDown: boolean;
}

let state: Connectivity = { apiDown: false, streamDown: false };
const listeners = new Set<() => void>();

function update(patch: Partial<Connectivity>) {
  const next = { ...state, ...patch };
  if (next.apiDown === state.apiDown && next.streamDown === state.streamDown) return;
  state = next;
  listeners.forEach((l) => l());
}

const retryListeners = new Set<() => void>();

export const connectivity = {
  /** The banner's Retry button fans out to anything that can reconnect (the stream hook). */
  requestRetry: () => retryListeners.forEach((l) => l()),
  onRetry(listener: () => void): () => void {
    retryListeners.add(listener);
    return () => retryListeners.delete(listener);
  },
  get: (): Connectivity => state,
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  apiDown: () => update({ apiDown: true }),
  apiUp: () => update({ apiDown: false }),
  setStreamDown: (down: boolean) => update({ streamDown: down }),
  reset: () => update({ apiDown: false, streamDown: false }),
};

export function useConnectivity(): Connectivity {
  return useSyncExternalStore(connectivity.subscribe, connectivity.get);
}
