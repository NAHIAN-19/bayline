import { describe, expect, it } from 'vitest';
import { makeSnapshot } from '@/test/factories';
import {
  alertSchema,
  auditItemSchema,
  deviceCreatedSchema,
  deviceItemSchema,
  emptySchema,
  sessionSchema,
  snapshotSchema,
  userItemSchema,
  userPageSchema,
  wsMessageSchema,
} from './schemas';

describe('snapshot schema', () => {
  it('accepts presence_max_seconds (0 = never) and a nullable queue_hold_until', () => {
    const base = makeSnapshot();
    expect(snapshotSchema.safeParse(base).success).toBe(true);
    const held = makeSnapshot({ queueHoldUntil: '2026-12-07T04:30:00Z', presenceMaxSeconds: 0 });
    const parsed = snapshotSchema.parse(held);
    expect(parsed.config.timings.presence_max_seconds).toBe(0);
    expect(parsed.state.queue_hold_until).toBe('2026-12-07T04:30:00Z');
  });

  it('rejects a snapshot that lacks the new fields (the contract requires them)', () => {
    const snap = makeSnapshot();
    const { presence_max_seconds: _p, ...timings } = snap.config.timings;
    void _p;
    expect(snapshotSchema.safeParse({ ...snap, config: { ...snap.config, timings } }).success).toBe(false);
    const { queue_hold_until: _q, ...state } = snap.state;
    void _q;
    expect(snapshotSchema.safeParse({ ...snap, state }).success).toBe(false);
  });

  it('accepts the QUEUE_HOLD alert and an alert code it has never heard of', () => {
    const snap = makeSnapshot({ alerts: [{ code: 'QUEUE_HOLD', since: '2026-12-07T04:30:00Z' }, { code: 'SOMETHING_NEW', since: '2026-12-07T04:00:00Z' }] });
    expect(snapshotSchema.safeParse(snap).success).toBe(true);
    expect(alertSchema.safeParse({ code: 'QUEUE_HOLD', since: 'x' }).success).toBe(true);
  });

  it('accepts a pushed snapshot frame with the new fields', () => {
    const snap = makeSnapshot({ queueHoldUntil: '2026-12-07T04:30:00Z' });
    expect(wsMessageSchema.safeParse({ type: 'snapshot', version: 1, data: snap }).success).toBe(true);
  });
});

describe('audit schema', () => {
  const item = (event_type: string) => ({
    id: 1,
    occurred_at: '2026-12-07T04:00:00Z',
    event_type,
    direction: null,
    mode: null,
    actor_type: 'OPERATOR',
    actor_id: '7',
    correlation_id: null,
    state_version: 3,
    payload: {},
  });
  it.each(['VEHICLE_EXPIRED', 'QUEUE_HOLD_SET', 'QUEUE_HOLD_RELEASED', 'JUNCTION_UPDATED', 'EVENT_FROM_THE_FUTURE'])('accepts event type %s', (t) => {
    expect(auditItemSchema.safeParse(item(t)).success).toBe(true);
  });
});

describe('account and admin schemas', () => {
  it('parses a session', () => {
    const s = { id: 'abc', user_agent: 'Firefox', created_at: 'a', last_seen_at: 'b', current: true };
    expect(sessionSchema.safeParse(s).success).toBe(true);
    expect(sessionSchema.safeParse({ ...s, current: 'yes' }).success).toBe(false);
  });

  it('parses a user page; active_sessions is optional; an unknown role is refused', () => {
    const u = { id: 1, email: 'a@b.co', role: 'ADMIN', is_active: true, created_at: 'x' };
    expect(userItemSchema.safeParse(u).success).toBe(true);
    expect(userPageSchema.safeParse({ items: [{ ...u, active_sessions: 2 }], total: 1, limit: 20, offset: 0 }).success).toBe(true);
    expect(userItemSchema.safeParse({ ...u, role: 'ROOT' }).success).toBe(false);
    expect(userPageSchema.safeParse({ items: [u], limit: 20, offset: 0 }).success).toBe(false);
  });

  it('a created device carries the one-time key; a listed device must not require it', () => {
    const d = { id: 1, name: 'gate', scope: 'TELEMETRY', key_prefix: 'abcd1234', is_active: true, created_at: 'x' };
    expect(deviceItemSchema.safeParse(d).success).toBe(true);
    expect(deviceCreatedSchema.safeParse(d).success).toBe(false);
    expect(deviceCreatedSchema.parse({ ...d, key: 'bl_abcd1234_secret' }).key).toBe('bl_abcd1234_secret');
    expect(deviceItemSchema.safeParse({ ...d, scope: 'ADMIN' }).success).toBe(false);
  });

  it('the empty schema accepts only "no data"', () => {
    expect(emptySchema.safeParse(undefined).success).toBe(true);
    expect(emptySchema.safeParse({}).success).toBe(false);
  });
});
