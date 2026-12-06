import { useState } from 'react';
import { api, type TelemetryBody } from '@/api/endpoints';
import type { Snapshot, TelemetryResult } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { uuid } from '@/lib/id';
import { withSameKeyRetry, type RetryOptions } from '@/lib/retry';
import { toOffsetIso } from '@/lib/time';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import { allDirections } from '@/lib/topology';

const VEHICLE_TYPES = ['EMERGENCY', 'TRUCK', 'FORKLIFT', 'EMPLOYEE_VEHICLE'] as const;

const OUTCOME_TEXT: Record<TelemetryResult['outcome'], string> = {
  APPLIED: 'applied: the queue changed',
  IGNORED_STALE: "ignored: older than this vehicle's latest sequence number",
  IGNORED_REDUNDANT: 'ignored: arrival while already present, or clear while absent',
  IGNORED_INCONSISTENT: 'ignored: cleared from a different direction than it arrived',
};

interface LogEntry {
  id: string;
  label: string;
  status: number;
  result: TelemetryResult;
}

export function TelemetrySim({ snapshot, canOperate, retryOptions }: { snapshot: Snapshot; canOperate: boolean; retryOptions?: RetryOptions }) {
  const directions = allDirections(snapshot.config.phase_groups);
  const [direction, setDirection] = useState('');
  const [vehicleType, setVehicleType] = useState<(typeof VEHICLE_TYPES)[number]>('TRUCK');
  const [eventType, setEventType] = useState<TelemetryBody['event_type']>('VEHICLE_ARRIVED');
  const [vehicleId, setVehicleId] = useState('TRUCK-1');
  const [sequence, setSequence] = useState('1');
  const [seqByVehicle, setSeqByVehicle] = useState<Record<string, number>>({});
  const [last, setLast] = useState<TelemetryBody | null>(null);
  const [log, setLog] = useState<LogEntry[]>([]);

  const effectiveDirection = directions.includes(direction) ? direction : (directions[0] ?? '');

  const send = useGuardedMutation(async (args: { label: string; body: TelemetryBody }) => {
    // event_id lives in `body` and is NOT regenerated per attempt, so a retry after a network error is idempotent.
    const res = await withSameKeyRetry(() => api.sendTelemetry(args.body), retryOptions);
    setLog((prev) => [{ id: uuid(), label: args.label, status: res.status, result: res.data }, ...prev].slice(0, 6));
    return res;
  });

  const seqNumber = Number(sequence);
  const seqProblem = !/^\d+$/.test(sequence.trim()) || seqNumber > Number.MAX_SAFE_INTEGER ? 'Sequence must be a whole number, 0 or more.' : null;

  const buildBody = (over: Partial<TelemetryBody>): TelemetryBody => ({
    event_id: uuid(),
    junction_id: snapshot.id,
    direction: effectiveDirection,
    vehicle_id: vehicleId.trim(),
    vehicle_type: vehicleType,
    event_type: eventType,
    sequence_no: seqNumber,
    timestamp: toOffsetIso(new Date()),
    ...over,
  });

  const sendNew = async () => {
    if (seqProblem || vehicleId.trim() === '') return;
    const body = buildBody({});
    const res = await send.run({ label: `${eventType === 'VEHICLE_ARRIVED' ? 'Arrive' : 'Clear'} ${body.vehicle_id} @ ${body.direction} #${body.sequence_no}`, body });
    if (res) {
      setLast(body);
      setSeqByVehicle((m) => ({ ...m, [body.vehicle_id]: Math.max(m[body.vehicle_id] ?? 0, body.sequence_no) }));
      setSequence(String(body.sequence_no + 1));
    }
  };

  const sendDuplicate = () => {
    if (last) void send.run({ label: `Duplicate of ${last.vehicle_id} #${last.sequence_no} (same event_id)`, body: last });
  };

  const sendStale = () => {
    if (!last) return;
    const highest = seqByVehicle[last.vehicle_id] ?? last.sequence_no;
    const body: TelemetryBody = { ...last, event_id: uuid(), sequence_no: Math.max(0, highest - 1), timestamp: toOffsetIso(new Date()) };
    void send.run({ label: `Stale ${body.vehicle_id} #${body.sequence_no} (latest is ${highest})`, body });
  };

  const server = fieldErrors(send.error);
  const disabled = !canOperate || send.blocked;

  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Field label="Direction" error={server.direction}>
          {(f) => (
            <Select id={f.id} value={effectiveDirection} onChange={(e) => setDirection(e.target.value)} disabled={!canOperate}>
              {directions.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Vehicle type" error={server.vehicle_type}>
          {(f) => (
            <Select id={f.id} value={vehicleType} onChange={(e) => setVehicleType(e.target.value as (typeof VEHICLE_TYPES)[number])} disabled={!canOperate}>
              {VEHICLE_TYPES.map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Event">
          {(f) => (
            <Select id={f.id} value={eventType} onChange={(e) => setEventType(e.target.value as TelemetryBody['event_type'])} disabled={!canOperate}>
              <option value="VEHICLE_ARRIVED">Arrive</option>
              <option value="VEHICLE_CLEARED">Clear</option>
            </Select>
          )}
        </Field>
        <Field label="Vehicle id" error={server.vehicle_id}>
          {(f) => (
            <Input
              id={f.id}
              value={vehicleId}
              maxLength={64}
              onChange={(e) => {
                setVehicleId(e.target.value);
                setSequence(String((seqByVehicle[e.target.value.trim()] ?? 0) + 1));
              }}
              disabled={!canOperate}
            />
          )}
        </Field>
        <Field label="Sequence no." hint="Per vehicle. Edit it to send an out-of-order event." error={seqProblem ?? server.sequence_no}>
          {(f) => <Input id={f.id} inputMode="numeric" value={sequence} onChange={(e) => setSequence(e.target.value)} invalid={f.invalid} aria-describedby={f.describedBy} disabled={!canOperate} />}
        </Field>
      </div>

      <div className="flex flex-wrap gap-2">
        <Button variant="primary" disabled={disabled || !!seqProblem || vehicleId.trim() === ''} onClick={() => void sendNew()}>
          Send event
        </Button>
        <Button disabled={disabled || !last} onClick={sendDuplicate}>Send duplicate of last event</Button>
        <Button disabled={disabled || !last} onClick={sendStale}>Send stale event (older sequence)</Button>
        {send.cooldown > 0 ? <span role="status" className="self-center text-sm">Wait {send.cooldown} s</span> : null}
      </div>

      <ErrorNotice error={send.error} />
      {server.non_field_errors ? <p role="alert" className="text-xs font-medium text-red-700">{server.non_field_errors.join(' ')}</p> : null}

      {log.length > 0 ? (
        <ul className="space-y-1 text-sm" aria-label="Telemetry results">
          {log.map((e) => (
            <li key={e.id} className="rounded border border-slate-200 p-2" data-testid="telemetry-result">
              <span className="font-semibold">{e.label}</span>: HTTP {e.status},{' '}
              <strong>{e.result.duplicate ? `DUPLICATE (stored outcome ${e.result.outcome})` : e.result.outcome}</strong>
              <span className="text-slate-600"> {e.result.duplicate ? ' - this event_id was already processed; nothing applied twice.' : ` - ${OUTCOME_TEXT[e.result.outcome]}`}</span>
              <span className="block text-xs text-slate-600">
                mode {e.result.mode}, version {e.result.version}, queues {Object.entries(e.result.queue_counts).map(([d, n]) => `${d}:${n}`).join(' ')}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
