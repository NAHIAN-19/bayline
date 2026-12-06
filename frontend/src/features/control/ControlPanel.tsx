import { useState } from 'react';
import { api, type CommandBody } from '@/api/endpoints';
import { isApiError } from '@/api/errors';
import type { CommandResult, Snapshot } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input } from '@/components/ui/field';
import { LIMITS } from '@/lib/config';
import { fieldErrors } from '@/lib/errors';
import { uuid } from '@/lib/id';
import { withSameKeyRetry, type RetryOptions } from '@/lib/retry';
import { useGuardedMutation } from '@/lib/useGuardedMutation';

function retryMessage(error: unknown): string {
  if (isApiError(error) && error.code === 'JUNCTION_BUSY') return 'Junction busy, retrying with the same request key...';
  if (isApiError(error) && error.isNetwork) return 'Connection problem, retrying with the same request key...';
  return 'Server error, retrying with the same request key...';
}

function resultMessage(r: CommandResult): string {
  const base =
    r.outcome === 'ACCEPTED'
      ? `Accepted (command #${r.command_id}). The junction clears through YELLOW and ALL RED before any new GREEN.`
      : 'No change: that request is already in effect.';
  return r.replayed ? `${base} (This was a replay of an identical earlier request; nothing was applied twice.)` : base;
}

interface Props {
  snapshot: Snapshot;
  canOperate: boolean;
  role: string;
  /** Test hook: shrink the retry delays. */
  retryOptions?: RetryOptions;
}

export function ControlPanel({ snapshot, canOperate, role, retryOptions }: Props) {
  const [ttl, setTtl] = useState('');
  const [ttlProblem, setTtlProblem] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);

  const command = useGuardedMutation(async (body: CommandBody) => {
    const key = uuid(); // one key per user action: every retry of this action carries the SAME key
    setNote(null);
    setResult(null);
    try {
      const res = await withSameKeyRetry(() => api.sendCommand(snapshot.id, body, key), {
        ...retryOptions,
        onRetry: (_n, e) => setNote(retryMessage(e)),
      });
      setResult(resultMessage(res.data));
      return res;
    } finally {
      setNote(null);
    }
  });

  const requestGreen = (direction: string) => {
    const trimmed = ttl.trim();
    if (trimmed !== '') {
      const n = Number(trimmed);
      if (!Number.isInteger(n) || n < LIMITS.ttlMin || n > LIMITS.ttlMax) {
        setTtlProblem(`Hold time must be a whole number from ${LIMITS.ttlMin} to ${LIMITS.ttlMax} seconds.`);
        return;
      }
    }
    setTtlProblem(null);
    void command.run({ type: 'MANUAL_GREEN_REQUEST', direction, ...(trimmed ? { ttl_seconds: Number(trimmed) } : {}) });
  };

  const server = fieldErrors(command.error);
  const disabled = !canOperate || command.blocked;
  const label = command.pending ? 'Sending...' : command.cooldown > 0 ? `Wait ${command.cooldown} s` : null;

  return (
    <div className="space-y-4">
      {!canOperate ? (
        <p role="status" className="rounded-md border border-slate-300 bg-slate-50 p-3 text-sm">
          Your role ({role}) is read-only. An OPERATOR or ADMIN is needed to send commands.
        </p>
      ) : null}

      <Field
        label="Hold time (seconds, optional)"
        hint={`${LIMITS.ttlMin} to ${LIMITS.ttlMax}. Blank uses the server default (60). The hold expires on its own.`}
        error={ttlProblem ?? server.ttl_seconds}
        className="max-w-xs"
      >
        {(f) => (
          <Input
            id={f.id}
            type="number"
            inputMode="numeric"
            min={LIMITS.ttlMin}
            max={LIMITS.ttlMax}
            value={ttl}
            onChange={(e) => setTtl(e.target.value)}
            invalid={f.invalid}
            aria-describedby={f.describedBy}
            disabled={!canOperate}
          />
        )}
      </Field>

      <div className="space-y-3">
        {snapshot.config.phase_groups.map((g) => (
          <div key={g.name}>
            <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-600">
              Group {g.name} (whole group turns green together)
            </p>
            <div className="flex flex-wrap gap-2">
              {g.directions.map((d) => (
                <Button key={d} variant="primary" disabled={disabled} onClick={() => requestGreen(d)}>
                  Request green for {d}
                </Button>
              ))}
            </div>
          </div>
        ))}
      </div>
      {server.direction ? <p role="alert" className="text-xs font-medium text-red-700">Direction: {server.direction.join(' ')}</p> : null}
      {server.type ? <p role="alert" className="text-xs font-medium text-red-700">Type: {server.type.join(' ')}</p> : null}
      {server.non_field_errors ? <p role="alert" className="text-xs font-medium text-red-700">{server.non_field_errors.join(' ')}</p> : null}

      <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3">
        <Button disabled={disabled} onClick={() => void command.run({ type: 'RETURN_TO_AUTOMATIC' })}>
          Return to automatic
        </Button>
        {label ? <span className="text-sm text-slate-700" role="status">{label}</span> : null}
      </div>

      {note ? <p role="status" className="rounded-md border border-amber-300 bg-amber-50 p-2 text-sm text-amber-900">{note}</p> : null}
      {result && !command.error ? <p role="status" className="rounded-md border border-green-300 bg-green-50 p-2 text-sm text-green-900">{result}</p> : null}
      <ErrorNotice error={command.error} />
    </div>
  );
}
