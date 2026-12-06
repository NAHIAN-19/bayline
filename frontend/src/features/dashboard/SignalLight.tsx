import type { Signal } from '@/api/schemas';
import { SIGNAL_META } from './signalMeta';

/** Colour AND shape AND letter: circle+G, triangle+Y, square+R. */
export function SignalLight({ x, y, state, caption }: { x: number; y: number; state: Signal | undefined; caption: string }) {
  const meta = SIGNAL_META[state ?? 'UNKNOWN'];
  const letter = state ? state.charAt(0) : '?';
  return (
    <g transform={`translate(${x} ${y})`} data-signal={state ?? 'UNKNOWN'} role="img" aria-label={`${caption}: ${meta.label}`}>
      <title>{`${caption}: ${meta.label}`}</title>
      {state === 'GREEN' && <circle r="14" fill={meta.fill} stroke="#052e16" strokeWidth="1.5" />}
      {state === 'YELLOW' && <polygon points="0,-16 15,12 -15,12" fill={meta.fill} stroke="#713f12" strokeWidth="1.5" />}
      {state === 'RED' && <rect x="-13" y="-13" width="26" height="26" rx="3" fill={meta.fill} stroke="#450a0a" strokeWidth="1.5" />}
      {state === undefined && <circle r="14" fill={meta.fill} stroke="#64748b" strokeDasharray="3 2" strokeWidth="1.5" />}
      <text
        y={state === 'YELLOW' ? 5 : 0}
        textAnchor="middle"
        dominantBaseline={state === 'YELLOW' ? 'auto' : 'central'}
        fontSize="13"
        fontWeight="700"
        fill={meta.ink}
      >
        {letter}
      </text>
    </g>
  );
}
