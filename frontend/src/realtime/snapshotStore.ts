import type { Snapshot } from '@/api/schemas';

/** A snapshot plus the monotonic clock reading (performance.now()) at which it arrived. */
export interface HeldSnapshot {
  snapshot: Snapshot;
  receivedAt: number;
}

/**
 * Version guard. Returns the held snapshot unchanged (same reference) unless the incoming one is strictly newer, so a
 * late poll response or a reordered frame can never roll the display back.
 */
export function applySnapshot(
  current: HeldSnapshot | null,
  incoming: Snapshot,
  receivedAt: number,
): HeldSnapshot | null {
  if (current && incoming.state.version <= current.snapshot.state.version) return current;
  return { snapshot: incoming, receivedAt };
}

/**
 * Seconds from "now" until `targetIso`, using the SERVER's clock for the span (`target - server_time`, both stamped by
 * the server) and the local MONOTONIC clock only for the time elapsed since receipt. The client wall clock is never
 * consulted, so a skewed laptop clock cannot distort the countdown.
 */
export function secondsUntil(held: HeldSnapshot, targetIso: string | null, nowMono: number): number | null {
  if (!targetIso) return null;
  const target = Date.parse(targetIso);
  const server = Date.parse(held.snapshot.server_time);
  if (Number.isNaN(target) || Number.isNaN(server)) return null;
  const elapsed = (nowMono - held.receivedAt) / 1000;
  return Math.max(0, (target - server) / 1000 - elapsed);
}
