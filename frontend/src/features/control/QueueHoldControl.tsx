import { useState } from 'react';
import { api } from '@/api/endpoints';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { formatSeconds } from '@/lib/time';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import { secondsUntil, type HeldSnapshot } from '@/realtime/snapshotStore';

/** 60-14400 s on the wire (`ttl_seconds`); the form speaks minutes. */
const MIN_MINUTES = 1;
const MAX_MINUTES = 240;

interface Props {
  held: HeldSnapshot;
  now: number;
  canOperate: boolean;
  role: string;
}

/**
 * Incident hold: while it lasts, vehicles that have waited a long time are not written off as sensor ghosts. It never
 * changes a signal. OPERATOR and ADMIN only (the controls are disabled for a VIEWER; the server refuses them anyway).
 */
export function QueueHoldControl({ held, now, canOperate, role }: Props) {
  const { snapshot } = held;
  const [minutes, setMinutes] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);

  const left = secondsUntil(held, snapshot.state.queue_hold_until, now);
  const active = left !== null && left > 0;
  const presenceMax = snapshot.config.timings.presence_max_seconds;

  const setHold = useGuardedMutation(async (ttlSeconds: number | undefined) => {
    setResult(null);
    const next = await api.setQueueHold(snapshot.id, ttlSeconds);
    setResult(next.state.queue_hold_until ? 'Hold set. Waiting vehicles will not be expired until it ends.' : 'Hold request accepted.');
    return next;
  });
  const release = useGuardedMutation(async () => {
    setResult(null);
    const next = await api.releaseQueueHold(snapshot.id);
    setResult('Hold released. Waiting vehicles get a fresh expiry window.');
    return next;
  });

  const submit = () => {
    const trimmed = minutes.trim();
    if (trimmed !== '') {
      const n = Number(trimmed);
      if (!Number.isInteger(n) || n < MIN_MINUTES || n > MAX_MINUTES) {
        setProblem(`Hold length must be a whole number of minutes from ${MIN_MINUTES} to ${MAX_MINUTES}.`);
        return;
      }
    }
    setProblem(null);
    void setHold.run(trimmed === '' ? undefined : Number(trimmed) * 60);
  };

  const server = fieldErrors(setHold.error);
  const busy = setHold.blocked || release.blocked;
  const disabled = !canOperate || busy;
  const cooldown = Math.max(setHold.cooldown, release.cooldown);
  const label = setHold.pending || release.pending ? 'Sending...' : cooldown > 0 ? `Wait ${cooldown} s` : null;

  return (
    <section className="space-y-3 border-t border-slate-100 pt-4" aria-labelledby="queue-hold-title">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="queue-hold-title" className="text-sm font-semibold">Queue hold (incident)</h3>
        {active ? (
          <span role="status" data-testid="queue-hold-countdown">
            <Badge tone="blue">Active, ends in {formatSeconds(left)}</Badge>
          </span>
        ) : (
          <Badge>Not active</Badge>
        )}
      </div>
      <p className="text-sm text-slate-700">
        {presenceMax === 0
          ? 'Ghost-vehicle expiry is switched off for this junction, so a hold changes nothing here.'
          : `Vehicles reported present for more than ${formatSeconds(presenceMax)} while the junction is AUTOMATIC are dropped as sensor ghosts. Use a hold when vehicles are really stuck (accident, roadworks) to keep their queue. Signals are never changed.`}
      </p>
      {!canOperate ? (
        <p role="status" className="rounded-md border border-slate-300 bg-slate-50 p-3 text-sm">
          Your role ({role}) is read-only. An OPERATOR or ADMIN is needed to set or release a hold.
        </p>
      ) : null}
      <Field
        label="Hold length (minutes, optional)"
        hint={`${MIN_MINUTES} to ${MAX_MINUTES}. Blank uses the server default (30). The hold ends by itself.`}
        error={problem ?? server.ttl_seconds}
        className="max-w-xs"
      >
        {(f) => (
          <Input
            id={f.id}
            type="number"
            inputMode="numeric"
            min={MIN_MINUTES}
            max={MAX_MINUTES}
            value={minutes}
            onChange={(e) => setMinutes(e.target.value)}
            invalid={f.invalid}
            aria-describedby={f.describedBy}
            disabled={!canOperate}
          />
        )}
      </Field>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" disabled={disabled} onClick={submit}>
          {active ? 'Extend hold' : 'Hold queue'}
        </Button>
        {active ? (
          <Button disabled={disabled} onClick={() => void release.run(undefined)}>
            Release hold
          </Button>
        ) : null}
        {label ? <span className="text-sm text-slate-700" role="status">{label}</span> : null}
      </div>
      {result && !setHold.error && !release.error ? (
        <p role="status" className="rounded-md border border-green-300 bg-green-50 p-2 text-sm text-green-900">{result}</p>
      ) : null}
      <ErrorNotice error={setHold.error ?? release.error} />
    </section>
  );
}
