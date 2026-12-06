import type { ReactNode } from 'react';
import { Badge, type Tone } from '@/components/ui/badge';
import type { Mode, Snapshot } from '@/api/schemas';
import { formatSeconds } from '@/lib/time';
import { secondsUntil, type HeldSnapshot } from '@/realtime/snapshotStore';

const MODE_TONE: Record<Mode, Tone> = { AUTOMATIC: 'green', MANUAL: 'blue', EMERGENCY: 'red', DEGRADED: 'amber', FAIL_SAFE: 'red' };
const CONTROLLER_TONE: Record<Snapshot['state']['controller_status'], Tone> = { ONLINE: 'green', OFFLINE: 'red', UNKNOWN: 'amber' };

export function ModeBadge({ mode }: { mode: Mode }) {
  const loud = mode === 'FAIL_SAFE';
  return (
    <span
      data-testid="mode-badge"
      className={
        loud
          ? 'bl-pulse inline-flex items-center rounded border-2 border-red-900 bg-red-700 px-2.5 py-1 text-sm font-extrabold tracking-wide text-white'
          : undefined
      }
    >
      {loud ? 'FAIL-SAFE' : <Badge tone={MODE_TONE[mode]} className="px-2.5 py-1 text-sm">{mode}</Badge>}
    </span>
  );
}

function Item({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-0.5 text-sm font-semibold">{children}</dd>
    </div>
  );
}

export function StatusPanel({ held, now }: { held: HeldSnapshot; now: number }) {
  const { state } = held.snapshot;
  const next = secondsUntil(held, state.next_wakeup_at, now);
  const ack = state.pending_command ? secondsUntil(held, state.pending_command.ack_deadline, now) : null;
  const manualLeft = state.manual.group ? secondsUntil(held, state.manual.expires_at, now) : null;
  const holdLeft = secondsUntil(held, state.queue_hold_until, now);
  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3 lg:grid-cols-2 xl:grid-cols-3">
      <Item label="Mode"><ModeBadge mode={state.mode} /></Item>
      <Item label="Phase (desired)">{state.phase.replace('_', ' ')}</Item>
      <Item label="Active group">{state.active_group ?? 'none'}</Item>
      <Item label="Target group">{state.target_group ?? 'none'}</Item>
      <Item label="Controller">
        <Badge tone={CONTROLLER_TONE[state.controller_status]}>{state.controller_status}</Badge>
      </Item>
      <Item label="Next deadline">
        <span data-testid="next-countdown">{next === null ? 'nothing scheduled' : `in ${formatSeconds(next)}`}</span>
      </Item>
      {state.manual.group ? (
        <Item label="Manual hold">
          {state.manual.group}
          {manualLeft !== null ? ` (ends in ${formatSeconds(manualLeft)})` : ''}
        </Item>
      ) : null}
      {holdLeft !== null && holdLeft > 0 ? (
        <Item label="Queue hold">
          <span data-testid="queue-hold-status">
            <Badge tone="blue">ends in {formatSeconds(holdLeft)}</Badge>
          </span>
        </Item>
      ) : null}
      {state.emergency.group ? <Item label="Emergency group"><Badge tone="red">{state.emergency.group}</Badge></Item> : null}
      {state.degraded_reason ? <Item label="Degraded reason">{state.degraded_reason}</Item> : null}
      <div className="col-span-full">
        <dt className="text-xs uppercase tracking-wide text-slate-500">Pending controller command</dt>
        <dd className="mt-0.5 text-sm font-semibold" data-testid="pending-command">
          {state.pending_command ? (
            <Badge tone="amber">
              #{state.pending_command.command_id} awaiting ACK
              {ack !== null ? `, deadline in ${formatSeconds(ack)}` : ''}
              {ack === 0 ? ' (overdue)' : ''}
            </Badge>
          ) : (
            <span className="font-normal text-slate-600">none: controller is up to date</span>
          )}
        </dd>
      </div>
    </dl>
  );
}
