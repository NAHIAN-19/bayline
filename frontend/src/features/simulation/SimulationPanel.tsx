import type { Snapshot } from '@/api/schemas';
import { Card } from '@/components/ui/card';
import { ControllerSim } from './ControllerSim';
import { StressTest } from './StressTest';
import { TelemetrySim } from './TelemetrySim';

export function SimulationPanel({ snapshot, canOperate }: { snapshot: Snapshot; canOperate: boolean }) {
  return (
    <div className="space-y-4">
      {!canOperate ? (
        <p role="status" className="rounded-md border border-slate-300 bg-slate-50 p-3 text-sm">
          Simulation sends real requests and needs the OPERATOR or ADMIN role.
        </p>
      ) : null}
      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Telemetry (vehicle sensors)"><TelemetrySim snapshot={snapshot} canOperate={canOperate} /></Card>
        <Card title="Controller simulation"><ControllerSim snapshot={snapshot} canOperate={canOperate} /></Card>
      </div>
      <Card title="Concurrent stress test"><StressTest snapshot={snapshot} canOperate={canOperate} /></Card>
    </div>
  );
}
