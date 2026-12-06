import { z } from 'zod';
import { request, requestWithMeta, type ApiResult } from './client';
import {
  ackResultSchema,
  commandResultSchema,
  healthSchema,
  historySchema,
  junctionListItemSchema,
  snapshotSchema,
  telemetryResultSchema,
  ticketSchema,
  tokenSchema,
  userSchema,
  type AckResult,
  type CommandResult,
  type HistoryPage,
  type JunctionListItem,
  type Snapshot,
  type TelemetryResult,
} from './schemas';

export interface HistoryFilters {
  event_type?: string[];
  direction?: string;
  mode?: string;
  from?: string;
  to?: string;
}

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

  listJunctions: (signal?: AbortSignal): Promise<JunctionListItem[]> =>
    request('/api/junctions', { schema: z.array(junctionListItemSchema), signal }),
  getSnapshot: (id: string, signal?: AbortSignal): Promise<Snapshot> =>
    request(`/api/junctions/${id}`, { schema: snapshotSchema, signal }),
  createJunction: (body: CreateJunctionBody): Promise<Snapshot> =>
    request('/api/junctions', { method: 'POST', body, schema: snapshotSchema }),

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
        cursor,
        limit: 50,
      },
    }),
};
