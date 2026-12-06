import { z } from 'zod';

/** Zod schemas for every response the console relies on. Parsed at the boundary: a mismatch fails visibly. */
export const MODES = ['AUTOMATIC', 'MANUAL', 'EMERGENCY', 'DEGRADED', 'FAIL_SAFE'] as const;
export const modeSchema = z.enum(MODES);
export const phaseSchema = z.enum(['GREEN', 'YELLOW', 'ALL_RED']);
export const signalSchema = z.enum(['RED', 'YELLOW', 'GREEN']);
export const controllerStatusSchema = z.enum(['ONLINE', 'OFFLINE', 'UNKNOWN']);
export const roleSchema = z.enum(['VIEWER', 'OPERATOR', 'ADMIN']);

export type Mode = z.infer<typeof modeSchema>;
export type Signal = z.infer<typeof signalSchema>;
export type Role = z.infer<typeof roleSchema>;

export const userSchema = z.object({ id: z.number(), email: z.string(), role: roleSchema });
export type User = z.infer<typeof userSchema>;

export const tokenSchema = z.object({ access: z.string().min(1), expires_in: z.number(), user: userSchema });
export type TokenData = z.infer<typeof tokenSchema>;

export const ticketSchema = z.object({ ticket: z.string().min(1), expires_in: z.number() });

const signalMap = z.record(z.string(), signalSchema);

const timingsSchema = z.object({
  yellow_seconds: z.number(),
  all_red_seconds: z.number(),
  min_green_seconds: z.number(),
  max_green_seconds: z.number(),
  ack_timeout_seconds: z.number(),
  recall_seconds: z.number(),
  /** 0 = waiting vehicles never expire as sensor ghosts. */
  presence_max_seconds: z.number().int(),
});

export const phaseGroupSchema = z.object({ name: z.string(), directions: z.array(z.string()) });
export type PhaseGroup = z.infer<typeof phaseGroupSchema>;

export const alertSchema = z.object({ code: z.string(), since: z.string() });
export type Alert = z.infer<typeof alertSchema>;

export const stateSchema = z.object({
  version: z.number().int(),
  mode: modeSchema,
  phase: phaseSchema,
  active_group: z.string().nullable(),
  target_group: z.string().nullable(),
  desired_signals: signalMap,
  actual_signals: signalMap,
  controller_status: controllerStatusSchema,
  phase_started_at: z.string(),
  next_wakeup_at: z.string().nullable(),
  manual: z.object({ group: z.string().nullable(), expires_at: z.string().nullable() }),
  emergency: z.object({ group: z.string().nullable() }),
  pending_command: z
    .object({ command_id: z.number(), issued_at: z.string(), ack_deadline: z.string() })
    .nullable(),
  degraded_reason: z.string().nullable(),
  /** While set (and in the future) ghost-vehicle expiry is paused by an operator. */
  queue_hold_until: z.string().nullable(),
  alerts: z.array(alertSchema),
});

export const snapshotSchema = z.object({
  id: z.string(),
  code: z.string(),
  name: z.string(),
  config: z.object({
    phase_groups: z.array(phaseGroupSchema),
    timings: timingsSchema,
    controller_mode: z.enum(['AUTO', 'MANUAL']),
  }),
  state: stateSchema,
  queues: z.record(
    z.string(),
    z.object({ count: z.number(), weighted: z.number(), oldest_wait_seconds: z.number() }),
  ),
  server_time: z.string(),
});
export type Snapshot = z.infer<typeof snapshotSchema>;

export const junctionListItemSchema = z.object({
  id: z.string(),
  code: z.string(),
  name: z.string(),
  mode: modeSchema,
  controller_status: controllerStatusSchema,
  updated_at: z.string(),
});
export type JunctionListItem = z.infer<typeof junctionListItemSchema>;

export const commandResultSchema = z.object({
  command_id: z.number(),
  outcome: z.enum(['ACCEPTED', 'NOOP']),
  replayed: z.boolean(),
  state: z.record(z.string(), z.unknown()),
});
export type CommandResult = z.infer<typeof commandResultSchema>;

export const TELEMETRY_OUTCOMES = ['APPLIED', 'IGNORED_STALE', 'IGNORED_REDUNDANT', 'IGNORED_INCONSISTENT'] as const;
export const telemetryResultSchema = z.object({
  event_id: z.string(),
  outcome: z.enum(TELEMETRY_OUTCOMES),
  duplicate: z.boolean(),
  queue_counts: z.record(z.string(), z.number()),
  mode: z.string(),
  version: z.number(),
});
export type TelemetryResult = z.infer<typeof telemetryResultSchema>;

export const ackResultSchema = z.object({
  command_id: z.number(),
  status: z.string(),
  outcome: z.string(),
  mode: z.string(),
  version: z.number(),
  late: z.boolean(),
});
export type AckResult = z.infer<typeof ackResultSchema>;

export const auditItemSchema = z.object({
  id: z.number(),
  occurred_at: z.string(),
  event_type: z.string(),
  direction: z.string().nullable(),
  mode: z.string().nullable(),
  actor_type: z.string(),
  actor_id: z.string().nullable(),
  correlation_id: z.string().nullable(),
  state_version: z.number(),
  payload: z.record(z.string(), z.unknown()),
});
export type AuditItem = z.infer<typeof auditItemSchema>;

export const historySchema = z.object({
  items: z.array(auditItemSchema),
  next_cursor: z.number().nullable(),
});
export type HistoryPage = z.infer<typeof historySchema>;

export const healthSchema = z.object({ status: z.string() });

/** Responses with no `data` (logout, password change, session revoke): only the envelope's message matters. */
export const emptySchema = z.undefined();

export const sessionSchema = z.object({
  id: z.string(),
  user_agent: z.string(),
  created_at: z.string(),
  last_seen_at: z.string(),
  current: z.boolean(),
});
export type SessionInfo = z.infer<typeof sessionSchema>;

export const scopeSchema = z.enum(['TELEMETRY', 'CONTROLLER']);
export type Scope = z.infer<typeof scopeSchema>;

export const userItemSchema = z.object({
  id: z.number().int(),
  email: z.string(),
  role: roleSchema,
  is_active: z.boolean(),
  created_at: z.string(),
  /** Only present on the list endpoint. */
  active_sessions: z.number().int().optional(),
});
export type UserItem = z.infer<typeof userItemSchema>;

const pageShape = { total: z.number().int(), limit: z.number().int(), offset: z.number().int() };

export const userPageSchema = z.object({ items: z.array(userItemSchema), ...pageShape });
export type UserPage = z.infer<typeof userPageSchema>;

export const deviceItemSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  scope: scopeSchema,
  key_prefix: z.string(),
  is_active: z.boolean(),
  created_at: z.string(),
});
export type DeviceItem = z.infer<typeof deviceItemSchema>;

/** The create response is the ONLY place the full key ever appears. */
export const deviceCreatedSchema = deviceItemSchema.extend({ key: z.string().min(1) });
export type DeviceCreated = z.infer<typeof deviceCreatedSchema>;

export const devicePageSchema = z.object({ items: z.array(deviceItemSchema), ...pageShape });
export type DevicePage = z.infer<typeof devicePageSchema>;

/** WebSocket frames. Unknown `type`s are ignored by the stream, not treated as errors. */
export const wsMessageSchema = z.discriminatedUnion('type', [
  z.object({ type: z.literal('snapshot'), version: z.number(), data: snapshotSchema }),
  z.object({ type: z.literal('audit'), data: auditItemSchema }),
  z.object({ type: z.literal('heartbeat'), server_time: z.string() }),
]);

export const errorEnvelopeSchema = z.object({
  success: z.literal(false).optional(),
  message: z.string().optional(),
  error: z.object({
    code: z.string(),
    fields: z.unknown().optional(),
    extra: z.record(z.string(), z.unknown()).optional(),
  }),
});
