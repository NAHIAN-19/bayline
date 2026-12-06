import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/endpoints';
import { signOutEverywhere } from '@/api/client';
import { useAuth } from '@/auth/useAuth';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Skeleton } from '@/components/ui/skeleton';
import { formatClock } from '@/lib/time';
import { useGuardedMutation } from '@/lib/useGuardedMutation';

export function SessionsCard() {
  const queryClient = useQueryClient();
  const { logout } = useAuth();
  const sessions = useQuery({ queryKey: ['sessions'], queryFn: () => api.sessions() });
  const revoke = useGuardedMutation(async (id: string) => {
    try {
      await api.revokeSession(id);
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['sessions'] });
    }
    return true as const;
  });
  const everywhere = useGuardedMutation(async () => {
    await signOutEverywhere(); // clears the session on success; the router then shows the sign-in screen
    return true as const;
  });
  const signOut = useMutation({ mutationFn: () => logout() });

  const busy = revoke.blocked || everywhere.blocked || signOut.isPending;

  return (
    <Card
      title="Signed-in devices"
      actions={
        <Button size="sm" variant="danger" disabled={busy} onClick={() => void everywhere.run(undefined)}>
          {everywhere.pending ? 'Signing out...' : everywhere.cooldown > 0 ? `Wait ${everywhere.cooldown} s` : 'Sign out everywhere'}
        </Button>
      }
    >
      {sessions.isPending ? (
        <div className="space-y-2" role="status" aria-label="Loading devices">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      ) : sessions.isError ? (
        <div className="space-y-2">
          <ErrorNotice error={sessions.error} />
          <Button onClick={() => void sessions.refetch()}>Retry</Button>
        </div>
      ) : sessions.data.length === 0 ? (
        <p className="text-sm text-slate-700">No active sign-ins.</p>
      ) : (
        <ul className="divide-y divide-slate-100" aria-label="Signed-in devices">
          {sessions.data.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-2" data-session={s.id}>
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                  <span className="truncate" title={s.user_agent}>{s.user_agent || 'Unknown device'}</span>
                  {s.current ? <Badge tone="green">This device</Badge> : null}
                </p>
                <p className="text-xs text-slate-600">
                  Signed in {formatClock(s.created_at)}. Last active {formatClock(s.last_seen_at)}.
                </p>
              </div>
              {s.current ? (
                <Button size="sm" disabled={busy} onClick={() => signOut.mutate()}>Sign out this device</Button>
              ) : (
                <Button size="sm" disabled={busy} aria-label={`Revoke session started ${formatClock(s.created_at)}`} onClick={() => void revoke.run(s.id)}>
                  Revoke
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 space-y-2">
        <ErrorNotice error={revoke.error} />
        <ErrorNotice error={everywhere.error} />
      </div>
    </Card>
  );
}
