import { useEffect, useEffectEvent, useState } from 'react';
import { api, type AckBody } from '@/api/endpoints';
import type { AckResult, Snapshot } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { withSameKeyRetry, type RetryOptions } from '@/lib/retry';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import { divergentSignals } from './controllerSim';

export function ControllerSim({ snapshot, canOperate, retryOptions }: { snapshot: Snapshot; canOperate: boolean; retryOptions?: RetryOptions }) {
  const { config, state } = snapshot;
  const manual = config.controller_mode === 'MANUAL';
  const pending = state.pending_command;
  const [last, setLast] = useState<AckResult | null>(null);
  const [delay, setDelay] = useState<{ commandId: number; left: number } | null>(null);

  // ACKs are idempotent per command_id, so retrying after a network error is safe.
  const ack = useGuardedMutation(async (body: AckBody) => {
    const res = await withSameKeyRetry(() => api.sendAck(body), retryOptions);
    setLast(res.data);
    return res;
  });

  const sendDelayed = useEffectEvent((commandId: number) => {
    void ack.run({ junction_id: snapshot.id, command_id: commandId, result: 'ACK' });
  });

  useEffect(() => {
    if (!delay) return;
    const timer = setTimeout(() => {
      if (delay.left <= 1) {
        setDelay(null);
        sendDelayed(delay.commandId);
      } else {
        setDelay({ ...delay, left: delay.left - 1 });
      }
    }, 1000);
    return () => clearTimeout(timer);
  }, [delay]);

  const send = (result: AckBody['result'], reported?: AckBody['reported_signals']) => {
    if (!pending) return;
    void ack.run({ junction_id: snapshot.id, command_id: pending.command_id, result, ...(reported ? { reported_signals: reported } : {}) });
  };

  const waitSeconds = config.timings.ack_timeout_seconds + 1;
  const disabled = !canOperate || !manual || !pending || ack.blocked || delay !== null;

  return (
    <div className="space-y-3">
      {!manual ? (
        <p role="status" className="rounded-md border border-blue-300 bg-blue-50 p-3 text-sm text-blue-950">
          This junction's controller is in <strong>AUTO</strong> mode: the simulated controller acknowledges every command by itself, so
          there is nothing to send here. Create a junction with controller mode <strong>MANUAL</strong> to answer commands by hand.
        </p>
      ) : pending ? (
        <p className="text-sm">
          Command <strong>#{pending.command_id}</strong> is waiting for the controller. Choose how the simulated controller answers.
        </p>
      ) : (
        <p className="text-sm text-slate-700">No command is waiting for an acknowledgement right now.</p>
      )}

      <div className="flex flex-wrap gap-2">
        <Button variant="primary" disabled={disabled} onClick={() => send('ACK')}>ACK</Button>
        <Button disabled={disabled} onClick={() => send('NACK')}>NACK</Button>
        <Button disabled={disabled} onClick={() => send('OFFLINE')}>OFFLINE</Button>
        <Button disabled={disabled} onClick={() => pending && setDelay({ commandId: pending.command_id, left: waitSeconds })}>
          Delayed ACK
        </Button>
        <Button disabled={disabled} onClick={() => send('ACK', divergentSignals(state.desired_signals))}>Divergent ACK</Button>
      </div>
      <p className="text-xs text-slate-600">
        Delayed ACK waits ack timeout + 1 s ({waitSeconds} s) and then sends an ACK, so it arrives late. Divergent ACK reports signals
        that differ from what was commanded.
      </p>

      {delay ? (
        <p role="status" className="flex flex-wrap items-center gap-3 text-sm">
          Sending a late ACK for #{delay.commandId} in {delay.left} s...
          <Button size="sm" onClick={() => setDelay(null)}>Cancel</Button>
        </p>
      ) : null}
      {ack.cooldown > 0 ? <p role="status" className="text-sm">Wait {ack.cooldown} s</p> : null}
      <ErrorNotice error={ack.error} />
      {last && !ack.error ? (
        <p role="status" className="rounded-md border border-slate-200 p-2 text-sm" data-testid="ack-result">
          Command #{last.command_id}: <strong>{last.outcome}</strong> (status {last.status}
          {last.late ? ', arrived late' : ''}); junction mode {last.mode}, version {last.version}.
        </p>
      ) : null}
    </div>
  );
}
