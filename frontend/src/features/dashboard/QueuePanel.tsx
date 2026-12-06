import type { Snapshot } from '@/api/schemas';
import { formatSeconds } from '@/lib/time';
import { allDirections, groupOfDirection } from '@/lib/topology';
import type { HeldSnapshot } from '@/realtime/snapshotStore';

export function QueuePanel({ held, now }: { held: HeldSnapshot; now: number }) {
  const { config, queues } = held.snapshot;
  const elapsed = Math.max(0, (now - held.receivedAt) / 1000);
  return (
    <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-2 xl:grid-cols-4" aria-label="Queues per direction">
      {allDirections(config.phase_groups).map((d) => {
        const q: Snapshot['queues'][string] = queues[d] ?? { count: 0, weighted: 0, oldest_wait_seconds: 0 };
        return (
          <li key={d} className="rounded-md border border-slate-200 p-2" data-queue={d}>
            <div className="flex items-baseline justify-between">
              <span className="font-bold">{d}</span>
              <span className="text-xs text-slate-500">{groupOfDirection(config.phase_groups, d)}</span>
            </div>
            <div className="text-2xl font-bold leading-tight" aria-label={`${q.count} waiting`}>
              {q.count}
              <span className="ml-1 text-xs font-normal text-slate-600">waiting</span>
            </div>
            <div className="text-xs text-slate-600">weight {q.weighted}</div>
            <div className="text-xs text-slate-600">
              oldest {q.count > 0 ? formatSeconds(q.oldest_wait_seconds + elapsed) : '-'}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
