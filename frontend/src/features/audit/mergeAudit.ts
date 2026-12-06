import type { HistoryFilters } from '@/api/endpoints';
import type { AuditItem } from '@/api/schemas';

/** Client-side twin of the server filters, used to decide whether a pushed `audit` frame belongs in the current view. */
export function matchesFilters(item: AuditItem, f: HistoryFilters): boolean {
  if (f.event_type?.length && !f.event_type.includes(item.event_type)) return false;
  if (f.direction && item.direction !== f.direction) return false;
  if (f.mode && item.mode !== f.mode) return false;
  const at = Date.parse(item.occurred_at);
  if (f.from && at < Date.parse(f.from)) return false;
  if (f.to && at > Date.parse(f.to)) return false;
  return true;
}

/** Live items first, de-duplicated by id (a pushed item may also arrive in a fetched page), newest (highest id) first. */
export function mergeAudit(live: AuditItem[], loaded: AuditItem[]): AuditItem[] {
  const byId = new Map<number, AuditItem>();
  for (const item of [...loaded, ...live]) byId.set(item.id, item);
  return [...byId.values()].sort((a, b) => b.id - a.id);
}
