import { useQuery } from '@tanstack/react-query';
import { api } from '@/api/endpoints';
import { useAuth } from '@/auth/useAuth';
import { hasRole } from '@/auth/roles';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Skeleton } from '@/components/ui/skeleton';
import { CreateJunctionDialog } from '@/features/junctions/CreateJunctionDialog';
import { JunctionSwitcher } from '@/features/junctions/JunctionSwitcher';
import { useSelectedJunction } from '@/features/junctions/useSelectedJunction';
import { useJunctionStream } from '@/realtime/useJunctionStream';
import { LiveView } from './LiveView';
import { StreamBadge } from './StreamBadge';

export function DashboardPage() {
  const { user } = useAuth();
  const junctions = useQuery({ queryKey: ['junctions'], queryFn: ({ signal }) => api.listJunctions({}, signal), refetchInterval: 20_000 });
  const [selected, select] = useSelectedJunction(junctions.data);
  const stream = useJunctionStream(selected);
  const isAdmin = hasRole(user, 'ADMIN');
  if (!user) return null;

  if (junctions.isPending) {
    return (
      <div className="space-y-3" role="status" aria-label="Loading junctions">
        <Skeleton className="h-12 w-72" />
        <Skeleton className="h-96 w-full" />
      </div>
    );
  }
  if (junctions.isError) {
    return (
      <Card title="Junctions">
        <div className="space-y-3">
          <ErrorNotice error={junctions.error} />
          <Button onClick={() => void junctions.refetch()}>Retry</Button>
        </div>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap items-end gap-3">
          {junctions.data.length > 0 ? <JunctionSwitcher junctions={junctions.data} selected={selected} onSelect={select} /> : null}
          {isAdmin ? <CreateJunctionDialog onCreated={select} /> : null}
        </div>
        {selected ? <StreamBadge status={stream.status} onRetry={stream.reconnectNow} /> : null}
      </div>
      {selected ? (
        <LiveView key={selected} stream={stream} user={user} />
      ) : (
        <Card>
          <p className="text-sm text-slate-700">
            There are no junctions yet.{isAdmin ? ' Create the first one with "New junction".' : ' Ask an administrator to create one.'}
          </p>
        </Card>
      )}
    </div>
  );
}
