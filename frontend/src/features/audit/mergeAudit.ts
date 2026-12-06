import type { HistoryFilters } from '@/api/endpoints';
import type { AuditItem } from '@/api/schemas';

/** Case-insensitive substring over what the server searches: event type, direction, actor and the details. */
function matchesSearch(item: AuditItem, needle: string): boolean {
  const hay = [item.event_type, item.direction ?? '', item.actor_type, item.actor_id ?? '', JSON.stringify(item.payload)].join('\n');
  return hay.toLowerCase().includes(needle.toLowerCase());
}

/** Client-side twin of the server filters, used to decide whether a pushed `audit` frame belongs in the current view. */
export function matchesFilters(item: AuditItem, f: HistoryFilters): boolean {
  if (f.event_type?.length && !f.event_type.includes(item.event_type)) return false;
  if (f.direction && item.direction !== f.direction) return false;
  if (f.mode && item.mode !== f.mode) return false;
  if (f.actor_type && item.actor_type !== f.actor_type) return false;
  if (f.search?.trim() && !matchesSearch(item, f.search.trim())) return false;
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

/** Oldest-first view: pages are loaded from the start of the log, so pushed (newest) items are NOT mixed in. */
export function sortAscending(loaded: AuditItem[]): AuditItem[] {
  const byId = new Map<number, AuditItem>();
  for (const item of loaded) byId.set(item.id, item);
  return [...byId.values()].sort((a, b) => a.id - b.id);
}
