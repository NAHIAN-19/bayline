import { z } from 'zod';
import { request, requestWithMeta, type ApiResult } from './client';
import {
  ackResultSchema,
  commandResultSchema,
  deviceCreatedSchema,
  deviceItemSchema,
  devicePageSchema,
  emptySchema,
  healthSchema,
  historySchema,
  junctionListItemSchema,
  sessionSchema,
  snapshotSchema,
  telemetryResultSchema,
  ticketSchema,
  tokenSchema,
  userItemSchema,
  userPageSchema,
  userSchema,
  type AckResult,
  type CommandResult,
  type DeviceCreated,
  type DeviceItem,
  type DevicePage,
  type HistoryPage,
  type JunctionListItem,
  type Mode,
  type Role,
  type Scope,
  type SessionInfo,
  type Snapshot,
  type TelemetryResult,
  type UserItem,
  type UserPage,
} from './schemas';

export type HistorySort = 'newest' | 'oldest';

export interface HistoryFilters {
  event_type?: string[];
  direction?: string;
  mode?: string;
  from?: string;
  to?: string;
  actor_type?: string;
  /** Case-insensitive substring over event type, direction, actor and details (max 80 characters). */
  search?: string;
  /** Log order, server default `newest`. Cursors work in both orders. */
  sort?: HistorySort;
}

export const JUNCTION_SORTS = ['code', '-code', 'name', '-name', 'mode', '-mode', 'updated_at', '-updated_at'] as const;
export type JunctionSort = (typeof JUNCTION_SORTS)[number];

export interface JunctionListParams {
  search?: string;
  mode?: Mode;
  controller_status?: 'ONLINE' | 'OFFLINE' | 'UNKNOWN';
  sort?: JunctionSort;
  limit?: number;
}

export interface Page {
  limit?: number;
  offset?: number;
}

export const USER_SORTS = ['email', '-email', 'role', '-role', 'created_at', '-created_at'] as const;
export type UserSort = (typeof USER_SORTS)[number];
export interface UserListParams extends Page {
  search?: string;
  role?: Role;
  is_active?: boolean;
  sort?: UserSort;
}

export const DEVICE_SORTS = ['name', '-name', 'scope', '-scope', 'created_at', '-created_at'] as const;
export type DeviceSort = (typeof DEVICE_SORTS)[number];
export interface DeviceListParams extends Page {
  search?: string;
  scope?: Scope;
  is_active?: boolean;
  sort?: DeviceSort;
}

/** Only the fields you send change. Phase groups cannot be edited. */
export interface UpdateJunctionBody {
  name?: string;
  controller_mode?: 'AUTO' | 'MANUAL';
  timings?: Partial<Record<TimingApiKey, number>>;
}
export type TimingApiKey =
  | 'yellow_seconds'
  | 'all_red_seconds'
  | 'min_green_seconds'
  | 'max_green_seconds'
  | 'ack_timeout_seconds'
  | 'recall_seconds'
  | 'presence_max_seconds';

export interface CreateUserBody {
  email: string;
  password: string;
  role: Role;
}
export interface UpdateUserBody {
  role?: Role;
  is_active?: boolean;
  password?: string;
}
export interface CreateDeviceBody {
  name: string;
  scope: Scope;
}
export interface UpdateDeviceBody {
  name?: string;
  is_active?: boolean;
}
export interface ChangePasswordBody {
  current_password: string;
  new_password: string;
}

const bool = (v: boolean | undefined) => (v === undefined ? undefined : String(v));

export interface CreateJunctionBody {
  code: string;
  name: string;
  phase_groups: Array<{ name: string; directions: string[] }>;
  timings?: Record<string, number>;
  controller_mode: 'AUTO' | 'MANUAL';
}

export type CommandBody =
  | { type: 'MANUAL_GREEN_REQUEST'; direction: string; ttl_seconds?: number }
  | { type: 'RETURN_TO_AUTOMATIC' };

export interface TelemetryBody {
  event_id: string;
  junction_id: string;
  direction: string;
  vehicle_id: string;
  vehicle_type: 'EMERGENCY' | 'TRUCK' | 'FORKLIFT' | 'EMPLOYEE_VEHICLE';
  event_type: 'VEHICLE_ARRIVED' | 'VEHICLE_CLEARED';
  sequence_no: number;
  timestamp: string;
}

export interface AckBody {
  junction_id: string;
  command_id: number;
  result: 'ACK' | 'NACK' | 'OFFLINE';
  reported_signals?: Record<string, 'RED' | 'YELLOW' | 'GREEN'>;
}

export const api = {
  login: (email: string, password: string) =>
    request('/api/auth/login', { method: 'POST', body: { email, password }, schema: tokenSchema, auth: false }),
  me: () => request('/api/auth/me', { schema: userSchema }),
  wsTicket: () => request('/api/auth/ws-ticket', { method: 'POST', schema: ticketSchema }),
  health: () => request('/api/health', { schema: healthSchema, auth: false }),

  listJunctions: (params: JunctionListParams = {}, signal?: AbortSignal): Promise<JunctionListItem[]> =>
    request('/api/junctions', {
      schema: z.array(junctionListItemSchema),
      signal,
      query: {
        search: params.search || undefined,
        mode: params.mode,
        controller_status: params.controller_status,
        sort: params.sort,
        limit: params.limit,
      },
    }),
  getSnapshot: (id: string, signal?: AbortSignal): Promise<Snapshot> =>
    request(`/api/junctions/${id}`, { schema: snapshotSchema, signal }),
  createJunction: (body: CreateJunctionBody): Promise<Snapshot> =>
    request('/api/junctions', { method: 'POST', body, schema: snapshotSchema }),
  updateJunction: (id: string, body: UpdateJunctionBody): Promise<Snapshot> =>
    request(`/api/junctions/${id}`, { method: 'PATCH', body, schema: snapshotSchema }),
  /** OPERATOR+: pause ghost-vehicle expiry for `ttl_seconds` (60-14400, server default 1800). Returns the new snapshot. */
  setQueueHold: (id: string, ttlSeconds?: number): Promise<Snapshot> =>
    request(`/api/junctions/${id}/queue-hold`, {
      method: 'PUT',
      body: ttlSeconds === undefined ? {} : { ttl_seconds: ttlSeconds },
      schema: snapshotSchema,
    }),
  releaseQueueHold: (id: string): Promise<Snapshot> =>
    request(`/api/junctions/${id}/queue-hold`, { method: 'DELETE', schema: snapshotSchema }),

  sendCommand: (id: string, body: CommandBody, idempotencyKey: string): Promise<ApiResult<CommandResult>> =>
    requestWithMeta(`/api/junctions/${id}/commands`, {
      method: 'POST',
      body,
      headers: { 'Idempotency-Key': idempotencyKey },
      schema: commandResultSchema,
    }),
  sendTelemetry: (body: TelemetryBody): Promise<ApiResult<TelemetryResult>> =>
    requestWithMeta('/api/telemetry/events', { method: 'POST', body, schema: telemetryResultSchema }),
  sendAck: (body: AckBody): Promise<ApiResult<AckResult>> =>
    requestWithMeta('/api/controller/ack', { method: 'POST', body, schema: ackResultSchema }),

  history: (id: string, filters: HistoryFilters, cursor: number | undefined, signal?: AbortSignal): Promise<HistoryPage> =>
    request(`/api/junctions/${id}/history`, {
      schema: historySchema,
      signal,
      query: {
        event_type: filters.event_type?.length ? filters.event_type : undefined,
        direction: filters.direction || undefined,
        mode: filters.mode || undefined,
        from: filters.from || undefined,
        to: filters.to || undefined,
        actor_type: filters.actor_type || undefined,
        search: filters.search?.trim() || undefined,
        sort: filters.sort && filters.sort !== 'newest' ? filters.sort : undefined,
        cursor,
        limit: 50,
      },
    }),

  // ---- account ---------------------------------------------------------------------------------------------
  sessions: (): Promise<SessionInfo[]> => request('/api/auth/sessions', { schema: z.array(sessionSchema) }),
  revokeSession: (id: string): Promise<undefined> =>
    request(`/api/auth/sessions/${encodeURIComponent(id)}`, { method: 'DELETE', schema: emptySchema }),
  /** A wrong current password is 401 INVALID_CREDENTIALS (not an expired session). Success ends EVERY session. */
  changePassword: (body: ChangePasswordBody): Promise<undefined> =>
    request('/api/auth/password', { method: 'POST', body, schema: emptySchema }),

  // ---- administration (ADMIN) -------------------------------------------------------------------------------
  listUsers: (p: UserListParams = {}, signal?: AbortSignal): Promise<UserPage> =>
    request('/api/users', {
      schema: userPageSchema,
      signal,
      query: { search: p.search || undefined, role: p.role, is_active: bool(p.is_active), sort: p.sort, limit: p.limit, offset: p.offset },
    }),
  createUser: (body: CreateUserBody): Promise<UserItem> => request('/api/users', { method: 'POST', body, schema: userItemSchema }),
  updateUser: (id: number, body: UpdateUserBody): Promise<UserItem> =>
    request(`/api/users/${id}`, { method: 'PATCH', body, schema: userItemSchema }),
  listDevices: (p: DeviceListParams = {}, signal?: AbortSignal): Promise<DevicePage> =>
    request('/api/devices', {
      schema: devicePageSchema,
      signal,
      query: { search: p.search || undefined, scope: p.scope, is_active: bool(p.is_active), sort: p.sort, limit: p.limit, offset: p.offset },
    }),
  /** The returned `key` is shown ONCE; only its hash is stored. */
  createDevice: (body: CreateDeviceBody): Promise<DeviceCreated> =>
    request('/api/devices', { method: 'POST', body, schema: deviceCreatedSchema }),
  updateDevice: (id: number, body: UpdateDeviceBody): Promise<DeviceItem> =>
    request(`/api/devices/${id}`, { method: 'PATCH', body, schema: deviceItemSchema }),
};
