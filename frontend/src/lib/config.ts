/** Build-time configuration. Both values are optional: empty means "same origin". */
export const API_URL = (import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '');
const WS_URL = (import.meta.env.VITE_WS_URL ?? '').replace(/\/+$/, '');

export function apiUrl(path: string): string {
  return `${API_URL}${path}`;
}

/** ws(s)://host/ws/junctions/<id>/?ticket=... (host derived from the page when VITE_WS_URL is empty). */
export function wsUrl(junctionId: string, ticket: string): string {
  const base = WS_URL || `${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}`;
  return `${base}/ws/junctions/${encodeURIComponent(junctionId)}/?ticket=${encodeURIComponent(ticket)}`;
}

export const LIMITS = {
  stressDefault: 8,
  stressMax: 20,
  ttlMin: 10,
  ttlMax: 600,
} as const;
