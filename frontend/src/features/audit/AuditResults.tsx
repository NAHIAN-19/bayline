import { useInfiniteQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { api, type HistoryFilters } from '@/api/endpoints';
import type { AuditItem } from '@/api/schemas';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Skeleton } from '@/components/ui/skeleton';
import { formatClock } from '@/lib/time';
import { eventLabel, eventTone } from './eventTypes';
import { matchesFilters, mergeAudit, sortAscending } from './mergeAudit';

const MAX_LIVE = 200;

interface Props {
  junctionId: string;
  filters: HistoryFilters;
  subscribeAudit: (cb: (item: AuditItem) => void) => () => void;
}

/**
 * Keyset-paginated history plus live prepend of pushed `audit` frames. Mount it with a `key` per junction+filters.
 * In oldest-first order the log is read from its start, so pushed items (the newest) are not mixed in.
 */
export function AuditResults({ junctionId, filters, subscribeAudit }: Props) {
  const oldestFirst = filters.sort === 'oldest';
  const [live, setLive] = useState<AuditItem[]>([]);
  const query = useInfiniteQuery({
    queryKey: ['history', junctionId, filters],
    queryFn: ({ pageParam, signal }) => api.history(junctionId, filters, pageParam, signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  useEffect(
    () =>
      subscribeAudit((item) => {
        if (oldestFirst || !matchesFilters(item, filters)) return;
        setLive((prev) => (prev.some((p) => p.id === item.id) ? prev : [item, ...prev].slice(0, MAX_LIVE)));
      }),
    [subscribeAudit, filters, oldestFirst],
  );

  const liveIds = useMemo(() => new Set(live.map((l) => l.id)), [live]);
  const rows = useMemo(() => {
    const loaded = query.data?.pages.flatMap((p) => p.items) ?? [];
    return oldestFirst ? sortAscending(loaded) : mergeAudit(live, loaded);
  }, [live, query.data, oldestFirst]);

  if (query.isPending) {
    return (
      <div className="space-y-2" role="status" aria-label="Loading audit log">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-8 w-full" />
        ))}
      </div>
    );
  }
  if (query.isError && rows.length === 0) {
    return (
      <div className="space-y-2">
        <ErrorNotice error={query.error} />
        <Button onClick={() => void query.refetch()}>Retry</Button>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[40rem] text-left text-sm" data-testid="audit-table">
          <caption className="sr-only">{oldestFirst ? 'Audit log, oldest first' : 'Audit log, newest first'}</caption>
          <thead className="text-xs uppercase text-slate-600">
            <tr>
              <th scope="col" className="py-1 pr-2">Time</th>
              <th scope="col" className="py-1 pr-2">Event</th>
              <th scope="col" className="py-1 pr-2">Dir</th>
              <th scope="col" className="py-1 pr-2">Mode after</th>
              <th scope="col" className="py-1 pr-2">Actor</th>
              <th scope="col" className="py-1 pr-2">Ver</th>
              <th scope="col" className="py-1">Payload</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className="border-t border-slate-100 align-top" data-audit-id={r.id}>
                <td className="whitespace-nowrap py-1 pr-2">{formatClock(r.occurred_at)}</td>
                <td className="py-1 pr-2 font-semibold">
                  <Badge tone={eventTone(r.event_type)} className="whitespace-nowrap">
                    <span title={r.event_type}>{eventLabel(r.event_type)}</span>
                  </Badge>
                  {liveIds.has(r.id) ? <Badge tone="blue" className="ml-1">new</Badge> : null}
                </td>
                <td className="py-1 pr-2">{r.direction ?? '-'}</td>
                <td className="py-1 pr-2">{r.mode ?? '-'}</td>
                <td className="py-1 pr-2">{r.actor_type}</td>
                <td className="py-1 pr-2">{r.state_version}</td>
                <td className="py-1">
                  <details>
                    <summary className="cursor-pointer text-blue-800">show</summary>
                    <pre className="mt-1 max-w-xs overflow-x-auto rounded bg-slate-100 p-2 text-xs">{JSON.stringify(r.payload, null, 2)}</pre>
                  </details>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 ? <p className="py-4 text-sm text-slate-600">No events match these filters.</p> : null}
      </div>
      {query.isError ? <ErrorNotice error={query.error} /> : null}
      {oldestFirst ? <p className="text-xs text-slate-600">Oldest first: new events are not added live. Switch to newest first to follow the log.</p> : null}
      <div className="flex items-center gap-3">
        {query.hasNextPage ? (
          <Button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
            {query.isFetchingNextPage ? 'Loading...' : 'Load more'}
          </Button>
        ) : (
          <span className="text-xs text-slate-600">End of history.</span>
        )}
      </div>
    </div>
  );
}
