import type { PhaseGroup } from '@/api/schemas';
import { interleavedDirections } from '@/lib/topology';

export const VIEW_SIZE = 480;
const CENTER = VIEW_SIZE / 2;

export const GROUP_COLORS = ['#2563eb', '#c026d3', '#ea580c', '#0d9488', '#7c3aed', '#be123c', '#4d7c0f', '#0369a1'] as const;

export interface Point {
  x: number;
  y: number;
}

export interface Arm {
  direction: string;
  group: string;
  groupIndex: number;
  /** Degrees clockwise from the top. */
  angle: number;
  color: string;
  desired: Point;
  actual: Point;
  label: Point;
  groupTag: Point;
}

function polar(angleDeg: number, radius: number): Point {
  const a = (angleDeg * Math.PI) / 180;
  return { x: CENTER + radius * Math.sin(a), y: CENTER - radius * Math.cos(a) };
}

/** One arm per direction, spaced evenly around the circle. Topology comes only from `groups`. */
export function computeArms(groups: PhaseGroup[]): Arm[] {
  const dirs = interleavedDirections(groups);
  const n = dirs.length;
  return dirs.map((d, i) => {
    const angle = (i * 360) / n;
    return {
      ...d,
      angle,
      color: GROUP_COLORS[d.groupIndex % GROUP_COLORS.length] ?? '#334155',
      desired: polar(angle, 100),
      actual: polar(angle, 142),
      label: polar(angle, 188),
      groupTag: polar(angle, 208),
    };
  });
}
