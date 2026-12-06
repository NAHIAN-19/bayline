import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/api/errors';
import { connectivity } from '@/api/connectivity';
import { makeSnapshot } from '@/test/factories';
import { STREAM_TIMING, type SocketLike, type StreamDeps } from './JunctionStream';
import { useJunctionStream } from './useJunctionStream';

class FakeSocket implements SocketLike {
  onmessage: SocketLike['onmessage'] = null;
  onclose: SocketLike['onclose'] = null;
  onerror: SocketLike['onerror'] = null;
  closedWith: number | null = null;
  constructor(readonly url: string) {}
  close(code?: number) {
    this.closedWith = code ?? 1000;
  }
  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
  serverClose(code: number) {
    this.onclose?.({ code } as CloseEvent);
  }
}

const snapshotFrame = (version: number) => {
  const data = makeSnapshot({ version });
  return { type: 'snapshot', version, data };
};

function setup() {
  const sockets: FakeSocket[] = [];
  let ticketCount = 0;
  const fetchTicket = vi.fn(async () => `ticket-${++ticketCount}`);
  const fetchSnapshot = vi.fn(async () => makeSnapshot({ version: 100 }));
  const deps: StreamDeps = {
    fetchTicket,
    fetchSnapshot,
    createSocket: (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s;
    },
    buildUrl: (id, ticket) => `ws://test/ws/junctions/${id}/?ticket=${ticket}`,
    random: () => 0, // equal jitter => delay is exactly half the ceiling
  };
  const hook = renderHook(({ id }) => useJunctionStream(id, deps), { initialProps: { id: 'J1' as string | null } });
  return { sockets, fetchTicket, fetchSnapshot, hook, last: () => sockets[sockets.length - 1] as FakeSocket };
}

const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const flush = () => advance(0);

beforeEach(() => {
  vi.useFakeTimers();
  connectivity.reset();
});
afterEach(() => {
  vi.useRealTimers();
});

describe('useJunctionStream', () => {
  it('fetches a ticket, connects with it, and goes live on the first snapshot', async () => {
    const t = setup();
    await flush();
    expect(t.fetchTicket).toHaveBeenCalledTimes(1);
    expect(t.sockets).toHaveLength(1);
    expect(t.last().url).toBe('ws://test/ws/junctions/J1/?ticket=ticket-1');
    expect(t.hook.result.current.status).toBe('connecting');
    act(() => t.last().emit(snapshotFrame(3)));
    expect(t.hook.result.current.status).toBe('live');
    expect(t.hook.result.current.held?.snapshot.state.version).toBe(3);
    expect(t.fetchSnapshot).not.toHaveBeenCalled(); // no polling while live
  });

  it('applies the version guard to pushed frames', async () => {
    const t = setup();
    await flush();
    act(() => t.last().emit(snapshotFrame(5)));
    act(() => t.last().emit(snapshotFrame(4)));
    act(() => t.last().emit(snapshotFrame(5)));
    expect(t.hook.result.current.held?.snapshot.state.version).toBe(5);
    act(() => t.last().emit(snapshotFrame(6)));
    expect(t.hook.result.current.held?.snapshot.state.version).toBe(6);
  });

  it('falls back to polling every 2 s when the socket closes, and shows it globally', async () => {
    const t = setup();
    await flush();
    act(() => t.last().emit(snapshotFrame(3)));
    act(() => t.last().serverClose(1006));
    await flush();
    expect(t.hook.result.current.status).toBe('polling');
    expect(connectivity.get().streamDown).toBe(true);
    expect(t.fetchSnapshot).toHaveBeenCalledTimes(1); // immediate poll
    expect(t.hook.result.current.held?.snapshot.state.version).toBe(100); // polled data flows in
    await advance(STREAM_TIMING.pollMs);
    expect(t.fetchSnapshot).toHaveBeenCalledTimes(2);
  });

  it('reconnects with a FRESH ticket after backoff and stops polling once live again', async () => {
    const t = setup();
    await flush();
    act(() => t.last().emit(snapshotFrame(3)));
    act(() => t.last().serverClose(1006));
    await flush();
    expect(t.fetchTicket).toHaveBeenCalledTimes(1);
    await advance(STREAM_TIMING.backoffBaseMs / 2 + 1); // first backoff = 250 ms with zero jitter
    expect(t.fetchTicket).toHaveBeenCalledTimes(2);
    expect(t.last().url).toContain('ticket=ticket-2');
    act(() => t.last().emit(snapshotFrame(101)));
    expect(t.hook.result.current.status).toBe('live');
    expect(connectivity.get().streamDown).toBe(false);
    const polls = t.fetchSnapshot.mock.calls.length;
    await advance(10_000);
    expect(t.fetchSnapshot.mock.calls.length).toBe(polls);
  });

  it('backs off exponentially and never waits longer than the 15 s cap (zero jitter => half the ceiling)', async () => {
    const t = setup();
    await flush();
    const expected = [250, 500, 1000, 2000, 4000, 7500, 7500]; // ceiling 500*2^n capped at 15000, halved by equal jitter
    for (const wait of expected) {
      const before = t.sockets.length;
      act(() => t.last().serverClose(1006));
      await advance(wait - 10);
      expect(t.sockets.length).toBe(before); // not yet
      await advance(20);
      expect(t.sockets.length).toBe(before + 1); // now
    }
  });

  it('treats a stream with no frames (heartbeats included) for ~35 s as dead and reconnects', async () => {
    const t = setup();
    await flush();
    const first = t.last();
    act(() => first.emit(snapshotFrame(3)));
    await advance(STREAM_TIMING.deadAfterMs - 1000);
    expect(t.hook.result.current.status).toBe('live');
    await advance(1500);
    expect(first.closedWith).not.toBeNull(); // we closed it
    expect(t.hook.result.current.status).toBe('polling');
    await advance(STREAM_TIMING.backoffBaseMs);
    expect(t.sockets).toHaveLength(2);
    expect(t.last().url).toContain('ticket-2');
  });

  it('heartbeats keep the stream alive', async () => {
    const t = setup();
    await flush();
    act(() => t.last().emit(snapshotFrame(3)));
    for (let i = 0; i < 4; i++) {
      await advance(15_000);
      act(() => t.last().emit({ type: 'heartbeat', server_time: '2026-12-07T04:00:00Z' }));
    }
    expect(t.hook.result.current.status).toBe('live');
    expect(t.sockets).toHaveLength(1);
  });

  it('on close 4401 fetches a new ticket immediately (no backoff) and reconnects', async () => {
    const t = setup();
    await flush();
    act(() => t.last().serverClose(4401));
    await flush();
    expect(t.fetchTicket).toHaveBeenCalledTimes(2);
    expect(t.last().url).toContain('ticket=ticket-2');
  });

  it('stops and reports "auth" when a new ticket is refused with 401 (session over)', async () => {
    const t = setup();
    await flush();
    t.fetchTicket.mockRejectedValueOnce(new ApiError({ status: 401, code: 'SESSION_EXPIRED', message: '' }));
    act(() => t.last().serverClose(4401));
    await flush();
    expect(t.hook.result.current.status).toBe('auth');
    const count = t.sockets.length;
    await advance(60_000);
    expect(t.sockets.length).toBe(count);
  });

  it('on close 4404 the junction is gone: no reconnect, no polling', async () => {
    const t = setup();
    await flush();
    act(() => t.last().serverClose(4404));
    await advance(30_000);
    expect(t.hook.result.current.status).toBe('gone');
    expect(t.sockets).toHaveLength(1);
    expect(t.fetchSnapshot).not.toHaveBeenCalled();
  });

  it('on close 4429 waits at least 5 s before trying again', async () => {
    const t = setup();
    await flush();
    act(() => t.last().serverClose(4429));
    await advance(4_000);
    expect(t.sockets).toHaveLength(1);
    await advance(1_500);
    expect(t.sockets).toHaveLength(2);
  });

  it('keeps ONE socket per junction: unmount and junction switch close the old one', async () => {
    const t = setup();
    await flush();
    const first = t.last();
    act(() => first.emit(snapshotFrame(3)));
    t.hook.rerender({ id: 'J2' });
    await flush();
    expect(first.closedWith).not.toBeNull();
    expect(t.sockets).toHaveLength(2);
    expect(t.last().url).toContain('/J2/');
    expect(t.hook.result.current.held).toBeNull(); // no stale J1 data under J2
    const second = t.last();
    t.hook.unmount();
    expect(second.closedWith).not.toBeNull();
    await advance(60_000);
    expect(t.sockets).toHaveLength(2); // nothing reconnects after unmount
  });

  it('delivers audit frames to subscribers', async () => {
    const t = setup();
    await flush();
    const seen: number[] = [];
    const off = t.hook.result.current.subscribeAudit((a) => seen.push(a.id));
    const item = { id: 9, occurred_at: '2026-12-07T04:00:00Z', event_type: 'MODE_CHANGED', direction: null, mode: 'MANUAL', actor_type: 'OPERATOR', actor_id: '1', correlation_id: null, state_version: 3, payload: {} };
    act(() => t.last().emit({ type: 'audit', data: item }));
    off();
    act(() => t.last().emit({ type: 'audit', data: { ...item, id: 10 } }));
    expect(seen).toEqual([9]);
  });
});
