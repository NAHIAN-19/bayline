import { useState } from 'react';
import { api, type TelemetryBody } from '@/api/endpoints';
import { isApiError } from '@/api/errors';
import type { Snapshot } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { Field, Input, Select } from '@/components/ui/field';
import { LIMITS } from '@/lib/config';
import { uuid } from '@/lib/id';
import { notifyRateLimited } from '@/lib/notify';
import { toOffsetIso } from '@/lib/time';
import { useCooldown } from '@/lib/useCooldown';
import { evaluateStress, SCENARIOS, type Scenario, type StressRow, type Verdict } from './stress';

type Job = Omit<StressRow, 'index' | 'status' | 'code' | 'duplicate' | 'ok' | 'retryAfter'> & {
  fire: () => Promise<{ status: number; code: string; duplicate: boolean }>;
};

function telemetry(snapshot: Snapshot, over: Partial<TelemetryBody>): TelemetryBody {
  return {
    event_id: uuid(),
    junction_id: snapshot.id,
    direction: snapshot.config.phase_groups[0]?.directions[0] ?? '',
    vehicle_id: `STRESS-${uuid().slice(0, 6)}`,
    vehicle_type: 'TRUCK',
    event_type: 'VEHICLE_ARRIVED',
    sequence_no: 1,
    timestamp: toOffsetIso(new Date()),
    ...over,
  };
}

function sendTelemetry(body: TelemetryBody): Job['fire'] {
  return async () => {
    const res = await api.sendTelemetry(body);
    return { status: res.status, code: res.data.outcome, duplicate: res.data.duplicate };
  };
}

function sendGreen(snapshot: Snapshot, direction: string): Job['fire'] {
  return async () => {
    const res = await api.sendCommand(snapshot.id, { type: 'MANUAL_GREEN_REQUEST', direction }, uuid()); // fresh key each
    return { status: res.status, code: res.data.outcome, duplicate: false };
  };
}

function buildJobs(scenario: Scenario, snapshot: Snapshot, count: number): Job[] {
  const groups = snapshot.config.phase_groups;
  if (scenario === 'CONFLICTING_MANUAL') {
    return Array.from({ length: count }, (_, i) => {
      const g = groups[i % groups.length];
      const direction = g?.directions[0] ?? '';
      return { label: `Manual green ${direction} (group ${g?.name ?? '?'})`, kind: 'command' as const, fire: sendGreen(snapshot, direction) };
    });
  }
  if (scenario === 'SAME_EVENT') {
    const body = telemetry(snapshot, {});
    return Array.from({ length: count }, () => ({
      label: `Arrival ${body.vehicle_id} @ ${body.direction} (event ${body.event_id.slice(0, 8)})`,
      kind: 'telemetry' as const,
      fire: sendTelemetry(body),
    }));
  }
  const dirs = groups.map((g) => g.directions[0] ?? '');
  const first = telemetry(snapshot, { direction: dirs[0], vehicle_type: 'TRUCK' });
  const lastDir = dirs[dirs.length - 1] ?? '';
  return [
    { label: `TRUCK arrival @ ${first.direction}`, kind: 'telemetry', role: 'first', fire: sendTelemetry(first) },
    { label: `EMERGENCY arrival @ ${lastDir}`, kind: 'telemetry', fire: sendTelemetry(telemetry(snapshot, { direction: lastDir, vehicle_type: 'EMERGENCY' })) },
    { label: `Manual green ${dirs[0]}`, kind: 'command', fire: sendGreen(snapshot, dirs[0] ?? '') },
    { label: `FORKLIFT arrival @ ${dirs[1] ?? dirs[0]}`, kind: 'telemetry', fire: sendTelemetry(telemetry(snapshot, { direction: dirs[1] ?? dirs[0], vehicle_type: 'FORKLIFT' })) },
    { label: 'DUPLICATE of the first event', kind: 'telemetry', role: 'duplicate-of-first', fire: sendTelemetry(first) },
  ];
}

async function runJob(job: Job, index: number): Promise<StressRow> {
  const base = { index, label: job.label, kind: job.kind, role: job.role };
  try {
    const r = await job.fire();
    return { ...base, ...r, ok: true };
  } catch (e) {
    if (isApiError(e)) return { ...base, status: e.status, code: e.code, duplicate: false, ok: false, retryAfter: e.retryAfter };
    return { ...base, status: 0, code: 'ERROR', duplicate: false, ok: false };
  }
}

export function StressTest({ snapshot, canOperate }: { snapshot: Snapshot; canOperate: boolean }) {
  const [scenario, setScenario] = useState<Scenario>('CONFLICTING_MANUAL');
  const [countText, setCountText] = useState(String(LIMITS.stressDefault));
  const [running, setRunning] = useState(false);
  const [rows, setRows] = useState<StressRow[]>([]);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const cooldown = useCooldown();

  const count = Math.min(LIMITS.stressMax, Math.max(1, Math.trunc(Number(countText)) || 1));
  const fixedSize = scenario === 'MIXED';

  const run = async () => {
    setRunning(true);
    setVerdict(null);
    try {
      const jobs = buildJobs(scenario, snapshot, count);
      const results = await Promise.all(jobs.map((job, i) => runJob(job, i + 1))); // truly simultaneous
      let snap: Snapshot | null = null;
      try {
        snap = await api.getSnapshot(snapshot.id);
      } catch {
        snap = null;
      }
      setRows(results);
      setVerdict(evaluateStress(scenario, results, snap));
      const wait = Math.max(0, ...results.map((r) => r.retryAfter ?? 0));
      if (results.some((r) => r.code === 'RATE_LIMITED')) {
        cooldown.start(wait || 5);
        notifyRateLimited(wait || 5);
      }
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-700">{SCENARIOS[scenario].description}</p>
      <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
        <Field label="Scenario">
          {(f) => (
            <Select id={f.id} value={scenario} onChange={(e) => setScenario(e.target.value as Scenario)} disabled={running}>
              {Object.entries(SCENARIOS).map(([k, v]) => (
                <option key={k} value={k}>{v.label}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={`Simultaneous requests (1-${LIMITS.stressMax})`}>
          {(f) => (
            <Input id={f.id} type="number" min={1} max={LIMITS.stressMax} value={fixedSize ? '5' : countText} disabled={fixedSize || running} onChange={(e) => setCountText(e.target.value)} />
          )}
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="danger" disabled={!canOperate || running || cooldown.active} onClick={() => void run()}>
          {running ? 'Firing...' : cooldown.active ? `Wait ${cooldown.remaining} s` : 'Run concurrent stress test'}
        </Button>
        <span className="text-xs text-slate-600">This sends real requests; it changes the junction like any operator action.</span>
      </div>

      {verdict ? (
        <p
          role="status"
          data-testid="stress-verdict"
          className={`rounded-md border-2 p-3 text-sm font-semibold ${verdict.ok ? 'border-green-600 bg-green-50 text-green-900' : 'border-red-600 bg-red-50 text-red-900'}`}
        >
          {verdict.ok ? 'PASS: ' : 'CHECK: '}
          {verdict.text}
        </p>
      ) : null}

      {rows.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm" data-testid="stress-table">
            <caption className="sr-only">Stress test responses</caption>
            <thead className="text-xs uppercase text-slate-600">
              <tr>
                <th scope="col" className="py-1 pr-2">#</th>
                <th scope="col" className="py-1 pr-2">Request</th>
                <th scope="col" className="py-1 pr-2">HTTP</th>
                <th scope="col" className="py-1">Code / outcome</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.index} className="border-t border-slate-100">
                  <td className="py-1 pr-2">{r.index}</td>
                  <td className="py-1 pr-2">{r.label}</td>
                  <td className="py-1 pr-2">{r.status === 0 ? 'no response' : r.status}</td>
                  <td className={`py-1 font-semibold ${r.ok ? '' : 'text-red-800'}`}>{r.code}{r.duplicate ? ' (duplicate)' : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
