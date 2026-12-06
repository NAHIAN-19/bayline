import { useId } from 'react';
import type { Snapshot } from '@/api/schemas';
import { divergentDirections, allDirections } from '@/lib/topology';
import { computeArms, VIEW_SIZE } from './layout';
import { SignalLight } from './SignalLight';

const CENTER = VIEW_SIZE / 2;

/**
 * Drawn entirely from config.phase_groups: arms are spread evenly around a circle, each labelled with its direction and
 * group, with two indicators per arm (inner = desired by the engine, outer = actual from the controller).
 */
export function IntersectionView({ snapshot }: { snapshot: Snapshot }) {
  const titleId = useId();
  const { config, state } = snapshot;
  const arms = computeArms(config.phase_groups);
  const diverged = new Set(divergentDirections(allDirections(config.phase_groups), state.desired_signals, state.actual_signals));
  const awaitingAck = state.pending_command !== null;

  return (
    <div>
      {diverged.size > 0 ? (
        <div
          role="status"
          data-testid="divergence-banner"
          className={`mb-3 rounded-md border-2 p-3 text-sm font-semibold ${
            awaitingAck ? 'border-amber-500 bg-amber-50 text-amber-950' : 'border-red-600 bg-red-50 text-red-900'
          }`}
        >
          {awaitingAck ? 'Waiting for the controller to confirm' : 'DIVERGENCE: controller differs from the engine'} on{' '}
          {[...diverged].join(', ')}.{' '}
          <span className="font-normal">
            {awaitingAck
              ? 'Desired changed; actual follows once the controller ACKs.'
              : 'The controller is not showing what the engine asked for. Trust the Actual signals on the road.'}
          </span>
        </div>
      ) : null}
      <svg viewBox={`0 0 ${VIEW_SIZE} ${VIEW_SIZE}`} role="group" aria-labelledby={titleId} className="mx-auto block h-auto w-full max-w-[34rem]">
        <title id={titleId}>{`Junction ${snapshot.code}: ${arms.length} approaches. Inner indicator is desired, outer is actual.`}</title>
        <rect width={VIEW_SIZE} height={VIEW_SIZE} rx="12" fill="#e2e8f0" />
        {arms.map((arm) => (
          <g key={`road-${arm.direction}`} transform={`rotate(${arm.angle} ${CENTER} ${CENTER})`} aria-hidden="true">
            <rect x={CENTER - 24} y="14" width="48" height={CENTER - 14} fill="#475569" />
            <line x1={CENTER} y1="20" x2={CENTER} y2={CENTER - 40} stroke="#e2e8f0" strokeWidth="2" strokeDasharray="8 8" />
          </g>
        ))}
        <circle cx={CENTER} cy={CENTER} r="46" fill="#334155" />
        <text x={CENTER} y={CENTER - 6} textAnchor="middle" fill="#fff" fontSize="13" fontWeight="700">
          {state.phase.replace('_', ' ')}
        </text>
        <text x={CENTER} y={CENTER + 12} textAnchor="middle" fill="#cbd5e1" fontSize="12">
          {state.active_group ?? '-'}
        </text>
        {arms.map((arm) => {
          const bad = diverged.has(arm.direction);
          const ring = awaitingAck ? '#d97706' : '#dc2626';
          return (
            <g key={arm.direction} data-arm={arm.direction} data-group={arm.group} data-divergent={bad ? 'true' : 'false'}>
              <title>{`${arm.direction} (group ${arm.group})`}</title>
              {bad && (
                <g data-testid={`divergence-${arm.direction}`}>
                  <circle cx={arm.desired.x} cy={arm.desired.y} r="21" fill="none" stroke={ring} strokeWidth="3" strokeDasharray="5 3" />
                  <circle cx={arm.actual.x} cy={arm.actual.y} r="21" fill="none" stroke={ring} strokeWidth="3" strokeDasharray="5 3" />
                  <text
                    x={(arm.desired.x + arm.actual.x) / 2 + (arm.angle > 180 ? -26 : 26)}
                    y={(arm.desired.y + arm.actual.y) / 2}
                    textAnchor="middle"
                    dominantBaseline="central"
                    fontSize="20"
                    fontWeight="800"
                    fill={ring}
                  >
                    ≠
                  </text>
                </g>
              )}
              <SignalLight x={arm.desired.x} y={arm.desired.y} state={state.desired_signals[arm.direction]} caption={`${arm.direction} desired`} />
              <SignalLight x={arm.actual.x} y={arm.actual.y} state={state.actual_signals[arm.direction]} caption={`${arm.direction} actual`} />
              <text x={arm.label.x} y={arm.label.y} textAnchor="middle" dominantBaseline="central" fontSize="16" fontWeight="800" fill="#0f172a">
                {arm.direction}
              </text>
              <g transform={`translate(${arm.groupTag.x} ${arm.groupTag.y})`}>
                <rect x="-27" y="-8" width="54" height="16" rx="8" fill="#fff" stroke={arm.color} strokeWidth="2" />
                <text textAnchor="middle" dominantBaseline="central" fontSize="10" fontWeight="700" fill={arm.color}>
                  {arm.group.slice(0, 8)}
                </text>
              </g>
            </g>
          );
        })}
      </svg>
      <p className="mt-2 text-center text-xs text-slate-600">
        Inner indicator = Desired (engine). Outer indicator = Actual (controller). Chip on each arm = its phase group.
      </p>
    </div>
  );
}
