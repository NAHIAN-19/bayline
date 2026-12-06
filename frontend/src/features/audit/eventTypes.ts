/** Mirrors the `event_type` enum of GET /api/junctions/{id}/history in openapi.yaml. */
export const EVENT_TYPES = [
  'VEHICLE_ARRIVED',
  'VEHICLE_CLEARED',
  'VEHICLE_EVENT_IGNORED',
  'VEHICLE_EXPIRED',
  'PHASE_CHANGED',
  'MODE_CHANGED',
  'COMMAND_ACCEPTED',
  'COMMAND_REJECTED',
  'CONTROLLER_COMMAND_SENT',
  'CONTROLLER_ACK',
  'CONTROLLER_NACK',
  'CONTROLLER_OFFLINE',
  'CONTROLLER_TIMEOUT',
  'LATE_ACK',
  'DESIRED_ACTUAL_DIVERGENCE',
  'EMERGENCY_PREEMPT',
  'EMERGENCY_DURING_FAIL_SAFE',
  'MANUAL_OVERRIDDEN_BY_EMERGENCY',
  'MANUAL_EXPIRED',
  'FAIL_SAFE_ENTERED',
  'RECOVERY_RESUMED',
  'JUNCTION_CREATED',
  'JUNCTION_UPDATED',
  'QUEUE_HOLD_SET',
  'QUEUE_HOLD_RELEASED',
] as const;

/** Mirrors the `actor_type` enum of the history endpoint. */
export const ACTOR_TYPES = ['OPERATOR', 'DEVICE', 'SYSTEM'] as const;

const WARN = new Set(['COMMAND_REJECTED', 'CONTROLLER_NACK', 'CONTROLLER_OFFLINE', 'CONTROLLER_TIMEOUT', 'DESIRED_ACTUAL_DIVERGENCE', 'VEHICLE_EXPIRED', 'EMERGENCY_DURING_FAIL_SAFE']);
const ALERT = new Set(['FAIL_SAFE_ENTERED']);
const INFO = new Set(['JUNCTION_CREATED', 'JUNCTION_UPDATED', 'QUEUE_HOLD_SET', 'QUEUE_HOLD_RELEASED']);

/** Badge tone for an event type. Unknown (future) types fall back to neutral instead of breaking the table. */
export function eventTone(type: string): 'neutral' | 'amber' | 'red' | 'blue' {
  if (ALERT.has(type)) return 'red';
  if (WARN.has(type)) return 'amber';
  if (INFO.has(type)) return 'blue';
  return 'neutral';
}

/** `QUEUE_HOLD_SET` -> `Queue hold set`. */
export function eventLabel(type: string): string {
  const words = type.toLowerCase().replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}
