import type { Signal, Snapshot } from '@/api/schemas';

export const THREE_GROUPS = [
  { name: 'NORTH', directions: ['NORTH'] },
  { name: 'CROSS', directions: ['EAST', 'WEST'] },
  { name: 'RAMP', directions: ['RAMP'] },
];

export function signals(groups: typeof THREE_GROUPS, value: Signal): Record<string, Signal> {
  return Object.fromEntries(groups.flatMap((g) => g.directions).map((d) => [d, value]));
}

type Overrides = {
  version?: number;
  groups?: typeof THREE_GROUPS;
  desired?: Record<string, Signal>;
  actual?: Record<string, Signal>;
  mode?: Snapshot['state']['mode'];
  serverTime?: string;
  nextWakeupAt?: string | null;
  pending?: Snapshot['state']['pending_command'];
  controllerMode?: 'AUTO' | 'MANUAL';
  queueHoldUntil?: string | null;
  presenceMaxSeconds?: number;
  alerts?: Snapshot['state']['alerts'];
};

/** A valid snapshot for a 3-group junction (NORTH / EAST+WEST / RAMP): nothing in it is N/S/E/W. */
export function makeSnapshot(o: Overrides = {}): Snapshot {
  const groups = o.groups ?? THREE_GROUPS;
  return {
    id: '0b9f7c1e-0f5a-4c53-8a2e-3a6c1d9f1a10',
    code: 'T3',
    name: 'Three group test junction',
    config: {
      phase_groups: groups,
      timings: { yellow_seconds: 5, all_red_seconds: 2, min_green_seconds: 10, max_green_seconds: 60, ack_timeout_seconds: 5, recall_seconds: 30, presence_max_seconds: o.presenceMaxSeconds ?? 1800 },
      controller_mode: o.controllerMode ?? 'AUTO',
    },
    state: {
      version: o.version ?? 1,
      mode: o.mode ?? 'AUTOMATIC',
      phase: 'GREEN',
      active_group: groups[0]?.name ?? null,
      target_group: null,
      desired_signals: o.desired ?? signals(groups, 'RED'),
      actual_signals: o.actual ?? signals(groups, 'RED'),
      controller_status: 'ONLINE',
      phase_started_at: '2026-12-07T04:00:00Z',
      next_wakeup_at: o.nextWakeupAt === undefined ? '2026-12-07T04:00:30Z' : o.nextWakeupAt,
      manual: { group: null, expires_at: null },
      emergency: { group: null },
      pending_command: o.pending ?? null,
      degraded_reason: null,
      queue_hold_until: o.queueHoldUntil ?? null,
      alerts: o.alerts ?? [],
    },
    queues: {},
    server_time: o.serverTime ?? '2026-12-07T04:00:00Z',
  };
}
