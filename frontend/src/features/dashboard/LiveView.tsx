import { lazy, Suspense } from 'react';
import { useSearchParams } from 'react-router';
import type { Role, User } from '@/api/schemas';
import { Card } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { Tabs } from '@/components/ui/tabs';
import { hasRole } from '@/auth/roles';
import { ControlPanel } from '@/features/control/ControlPanel';
import { QueueHoldControl } from '@/features/control/QueueHoldControl';
import { JunctionSettingsDialog } from '@/features/junctions/JunctionSettingsDialog';
import type { useJunctionStream } from '@/realtime/useJunctionStream';
import { useMonotonicNow } from '@/realtime/useNow';
import { AlertsPanel, FailSafeBanner } from './AlertsPanel';
import { IntersectionView } from './IntersectionView';
import { LiveAnnouncer } from './LiveAnnouncer';
import { QueuePanel } from './QueuePanel';
import { SignalsTable } from './SignalsTable';
import { StatusPanel } from './StatusPanel';

// Heavy, rarely-first-used tabs are split out of the main bundle.
const AuditPanel = lazy(() => import('@/features/audit/AuditPanel').then((m) => ({ default: m.AuditPanel })));
const SimulationPanel = lazy(() => import('@/features/simulation/SimulationPanel').then((m) => ({ default: m.SimulationPanel })));

type Stream = ReturnType<typeof useJunctionStream>;
const TAB_VALUES = ['control', 'simulation', 'audit'];

function TabFallback() {
  return <Skeleton className="h-48 w-full" />;
}

export function LiveView({ stream, user }: { stream: Stream; user: User }) {
  const { held, status, subscribeAudit } = stream;
  const now = useMonotonicNow(250);
  const [params, setParams] = useSearchParams();
  const requested = params.get('tab');
  const tab = requested && TAB_VALUES.includes(requested) ? requested : 'control';
  const canOperate = hasRole(user, 'OPERATOR' satisfies Role);
  const isAdmin = hasRole(user, 'ADMIN' satisfies Role);

  if (status === 'gone') {
    return (
      <Card>
        <p role="alert" className="text-sm font-semibold text-red-800">
          This junction no longer exists. Pick another one from the list.
        </p>
      </Card>
    );
  }
  if (!held) {
    return (
      <div className="grid gap-4 lg:grid-cols-12" role="status" aria-label="Loading junction">
        <Skeleton className="h-96 lg:col-span-7" />
        <Skeleton className="h-96 lg:col-span-5" />
      </div>
    );
  }

  const { snapshot } = held;
  const failSafe = snapshot.state.mode === 'FAIL_SAFE' || snapshot.state.alerts.some((a) => a.code === 'FAIL_SAFE');

  return (
    <div>
      <LiveAnnouncer snapshot={snapshot} />
      {failSafe ? <FailSafeBanner /> : null}
      <div className="grid gap-4 lg:grid-cols-12">
        <Card
          title={`Junction ${snapshot.code}: ${snapshot.name}`}
          actions={isAdmin ? <JunctionSettingsDialog snapshot={snapshot} /> : undefined}
          className="lg:col-span-7"
        >
          <IntersectionView snapshot={snapshot} />
          <div className="mt-4">
            <SignalsTable snapshot={snapshot} />
          </div>
        </Card>
        <div className="space-y-4 lg:col-span-5">
          <Card title="Status"><StatusPanel held={held} now={now} /></Card>
          <Card title="Alerts"><AlertsPanel alerts={snapshot.state.alerts} /></Card>
          <Card title="Queues"><QueuePanel held={held} now={now} /></Card>
        </div>
      </div>
      <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
        <Tabs
          value={tab}
          onValueChange={(v) => setParams((p) => { const next = new URLSearchParams(p); next.set('tab', v); return next; }, { replace: true })}
          tabs={[
            { value: 'control', label: 'Control', content: (
                <div className="space-y-4">
                  <ControlPanel snapshot={snapshot} canOperate={canOperate} role={user.role} />
                  <QueueHoldControl held={held} now={now} canOperate={canOperate} role={user.role} />
                </div>
              ),
            },
            { value: 'simulation', label: 'Simulation', content: <Suspense fallback={<TabFallback />}><SimulationPanel snapshot={snapshot} canOperate={canOperate} /></Suspense> },
            { value: 'audit', label: 'Audit log', content: <Suspense fallback={<TabFallback />}><AuditPanel snapshot={snapshot} subscribeAudit={subscribeAudit} /></Suspense> },
          ]}
        />
      </div>
    </div>
  );
}
