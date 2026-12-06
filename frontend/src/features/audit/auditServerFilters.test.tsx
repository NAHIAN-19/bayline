import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuditItem } from '@/api/schemas';
import { session } from '@/api/session';
import { makeSnapshot } from '@/test/factories';
import { ok, renderWithProviders } from '@/test/utils';
import { AuditPanel } from './AuditPanel';
import { eventLabel, eventTone, EVENT_TYPES } from './eventTypes';
import { matchesFilters, sortAscending } from './mergeAudit';

const fetchMock = vi.fn<typeof fetch>();
const snapshot = makeSnapshot();
const item = (id: number, over: Partial<AuditItem> = {}): AuditItem => ({
  id,
  occurred_at: '2026-12-07T04:00:00Z',
  event_type: 'PHASE_CHANGED',
  direction: null,
  mode: 'AUTOMATIC',
  actor_type: 'SYSTEM',
  actor_id: null,
  correlation_id: null,
  state_version: id,
  payload: {},
  ...over,
});
const urlOf = (i: number) => new URL(String(fetchMock.mock.calls[i]?.[0]), 'http://x');
const lastUrl = () => urlOf(fetchMock.mock.calls.length - 1);
const ids = () => [...document.querySelectorAll('[data-audit-id]')].map((r) => Number(r.getAttribute('data-audit-id')));

function fakeStream() {
  const subs = new Set<(i: AuditItem) => void>();
  return {
    subscribe: (cb: (i: AuditItem) => void) => {
      subs.add(cb);
      return () => subs.delete(cb);
    },
    push: (i: AuditItem) => act(() => subs.forEach((s) => s(i))),
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('event types', () => {
  it('lists the new event types in the filter and gives every type a label and tone', () => {
    for (const t of ['VEHICLE_EXPIRED', 'QUEUE_HOLD_SET', 'QUEUE_HOLD_RELEASED', 'JUNCTION_UPDATED']) expect(EVENT_TYPES).toContain(t);
    expect(eventLabel('QUEUE_HOLD_SET')).toBe('Queue hold set');
    expect(eventTone('VEHICLE_EXPIRED')).toBe('amber');
    expect(eventTone('QUEUE_HOLD_RELEASED')).toBe('blue');
    expect(eventTone('FAIL_SAFE_ENTERED')).toBe('red');
    expect(eventTone('EVENT_FROM_THE_FUTURE')).toBe('neutral');
    expect(eventLabel('EVENT_FROM_THE_FUTURE')).toBe('Event from the future');
  });

  it('renders an unknown event type without crashing', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [item(1, { event_type: 'EVENT_FROM_THE_FUTURE' }), item(2, { event_type: 'QUEUE_HOLD_SET' })], next_cursor: null }));
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={fakeStream().subscribe} />);
    await screen.findByText('Queue hold set');
    expect(screen.getByText('Event from the future')).toBeTruthy();
  });
});

describe('client-side twins of the new filters', () => {
  it('matches actor_type and a case-insensitive search over type, direction, actor and payload', () => {
    const e = item(1, { event_type: 'VEHICLE_ARRIVED', direction: 'RAMP', actor_type: 'DEVICE', actor_id: '3', payload: { vehicle_id: 'TRUCK-7' } });
    expect(matchesFilters(e, { actor_type: 'DEVICE' })).toBe(true);
    expect(matchesFilters(e, { actor_type: 'OPERATOR' })).toBe(false);
    expect(matchesFilters(e, { search: 'truck-7' })).toBe(true);
    expect(matchesFilters(e, { search: 'ramp' })).toBe(true);
    expect(matchesFilters(e, { search: 'forklift' })).toBe(false);
    expect(matchesFilters(e, { search: '  ' })).toBe(true);
  });

  it('sortAscending de-duplicates and orders oldest first', () => {
    expect(sortAscending([item(3), item(1), item(3), item(2)]).map((i) => i.id)).toEqual([1, 2, 3]);
  });
});

describe('server-side search / actor / order', () => {
  it('debounces the search box: one request after typing pauses, with search= on top of applied filters', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [], next_cursor: null }));
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={fakeStream().subscribe} />);
    await screen.findByText('No events match these filters.');
    const before = fetchMock.mock.calls.length;
    fireEvent.change(screen.getByLabelText('Direction'), { target: { value: 'RAMP' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(fetchMock.mock.calls.length).toBe(before + 1));
    const afterApply = fetchMock.mock.calls.length;

    const box = screen.getByLabelText('Search');
    for (const v of ['T', 'TR', 'TRU', 'TRUCK-7']) fireEvent.change(box, { target: { value: v } });
    expect(fetchMock.mock.calls.length).toBe(afterApply); // nothing per keystroke
    await waitFor(() => expect(fetchMock.mock.calls.length).toBe(afterApply + 1), { timeout: 2000 });
    expect(lastUrl().searchParams.get('search')).toBe('TRUCK-7');
    expect(lastUrl().searchParams.get('direction')).toBe('RAMP'); // earlier filters kept
  });

  it('sends actor_type and sort=oldest on Apply, and drops them on Clear', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [], next_cursor: null }));
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={fakeStream().subscribe} />);
    await screen.findByText('No events match these filters.');
    fireEvent.change(screen.getByLabelText('Actor'), { target: { value: 'OPERATOR' } });
    fireEvent.change(screen.getByLabelText('Order'), { target: { value: 'oldest' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(lastUrl().searchParams.get('actor_type')).toBe('OPERATOR'));
    expect(lastUrl().searchParams.get('sort')).toBe('oldest');
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(lastUrl().searchParams.has('sort')).toBe(false));
    expect(lastUrl().searchParams.has('actor_type')).toBe(false);
  });

  it('oldest first: ascending rows, cursor sent on Load more, and live items are not mixed in', async () => {
    fetchMock.mockImplementation(async (input) => {
      const u = new URL(String(input), 'http://x');
      if (u.searchParams.get('sort') !== 'oldest') return ok({ items: [], next_cursor: null });
      return u.searchParams.get('cursor') === '3' ? ok({ items: [item(3)], next_cursor: null }) : ok({ items: [item(1), item(2)], next_cursor: 3 });
    });
    const stream = fakeStream();
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={stream.subscribe} />);
    await screen.findByText('No events match these filters.');
    fireEvent.change(screen.getByLabelText('Order'), { target: { value: 'oldest' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(ids()).toEqual([1, 2]));
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => expect(ids()).toEqual([1, 2, 3]));
    expect(lastUrl().searchParams.get('cursor')).toBe('3');
    stream.push(item(99));
    expect(ids()).toEqual([1, 2, 3]);
    expect(screen.getByText(/new events are not added live/)).toBeTruthy();
  });
});
