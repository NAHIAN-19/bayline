import type { PhaseGroup, Signal } from '@/api/schemas';

export interface DirectionInfo {
  direction: string;
  group: string;
  groupIndex: number;
}

/**
 * Every direction of the junction, interleaved round-robin across groups (first direction of each group, then the
 * second of each...). This spreads the members of one group around the intersection and works for any topology.
 */
export function interleavedDirections(groups: PhaseGroup[]): DirectionInfo[] {
  const out: DirectionInfo[] = [];
  const longest = Math.max(0, ...groups.map((g) => g.directions.length));
  for (let round = 0; round < longest; round++) {
    groups.forEach((g, groupIndex) => {
      const direction = g.directions[round];
      if (direction !== undefined) out.push({ direction, group: g.name, groupIndex });
    });
  }
  return out;
}

/** Directions in configuration order (group by group). */
export function allDirections(groups: PhaseGroup[]): string[] {
  return groups.flatMap((g) => g.directions);
}

export function groupOfDirection(groups: PhaseGroup[], direction: string): string | null {
  return groups.find((g) => g.directions.includes(direction))?.name ?? null;
}

/** Directions whose desired and actual signals differ (a missing actual counts as different). */
export function divergentDirections(
  directions: string[],
  desired: Record<string, Signal>,
  actual: Record<string, Signal>,
): string[] {
  return directions.filter((d) => desired[d] !== actual[d]);
}

/** Names of the groups that show at least one GREEN. More than one is a safety violation. */
export function greenGroups(groups: PhaseGroup[], signals: Record<string, Signal>): string[] {
  return groups.filter((g) => g.directions.some((d) => signals[d] === 'GREEN')).map((g) => g.name);
}
