import type { Signal, Snapshot } from '@/api/schemas';
import { cn } from '@/lib/cn';
import { allDirections, divergentDirections, groupOfDirection } from '@/lib/topology';
import { SIGNAL_META } from './signalMeta';

export function SignalChip({ state }: { state: Signal | undefined }) {
  const meta = SIGNAL_META[state ?? 'UNKNOWN'];
  const tone =
    state === 'GREEN'
      ? 'border-green-700 bg-green-100 text-green-900'
      : state === 'YELLOW'
        ? 'border-yellow-600 bg-yellow-100 text-yellow-950'
        : state === 'RED'
          ? 'border-red-700 bg-red-100 text-red-900'
          : 'border-slate-400 bg-slate-100 text-slate-700';
  return (
    <span className={cn('inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-xs font-bold', tone)}>
      <span aria-hidden="true">{meta.glyph}</span>
      {meta.label}
    </span>
  );
}

/** Text twin of the diagram: two panels worth of data (Desired by the engine / Actual from the controller). */
export function SignalsTable({ snapshot }: { snapshot: Snapshot }) {
  const { config, state } = snapshot;
  const directions = allDirections(config.phase_groups);
  const bad = new Set(divergentDirections(directions, state.desired_signals, state.actual_signals));
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">Desired and actual signal per direction</caption>
        <thead className="text-xs uppercase text-slate-600">
          <tr>
            <th scope="col" className="py-1 pr-2">Direction</th>
            <th scope="col" className="py-1 pr-2">Group</th>
            <th scope="col" className="py-1 pr-2">Desired (engine)</th>
            <th scope="col" className="py-1">Actual (controller)</th>
          </tr>
        </thead>
        <tbody>
          {directions.map((d) => (
            <tr key={d} className={cn('border-t border-slate-100', bad.has(d) && 'bg-red-50')}>
              <th scope="row" className="py-1 pr-2 font-semibold">
                {d}
                {bad.has(d) ? <span className="ml-1 text-red-700"> (differs)</span> : null}
              </th>
              <td className="py-1 pr-2 text-slate-600">{groupOfDirection(config.phase_groups, d)}</td>
              <td className="py-1 pr-2"><SignalChip state={state.desired_signals[d]} /></td>
              <td className="py-1"><SignalChip state={state.actual_signals[d]} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
