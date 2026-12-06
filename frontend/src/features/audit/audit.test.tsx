import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuditItem } from '@/api/schemas';
import { session } from '@/api/session';
import { makeSnapshot } from '@/test/factories';
import { ok, renderWithProviders } from '@/test/utils';
import { AuditPanel } from './AuditPanel';
import { matchesFilters, mergeAudit } from './mergeAudit';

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
  payload: { note: `payload-${id}` },
  ...over,
});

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

const ids = () => [...document.querySelectorAll('[data-audit-id]')].map((r) => Number(r.getAttribute('data-audit-id')));
const urlOf = (i: number) => new URL(String(fetchMock.mock.calls[i]?.[0]), 'http://x');

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('mergeAudit / matchesFilters', () => {
  it('de-duplicates by id and orders newest first', () => {
    expect(mergeAudit([item(5), item(7)], [item(7), item(6), item(3)]).map((i) => i.id)).toEqual([7, 6, 5, 3]);
  });

  it('applies the same filters as the server to pushed items', () => {
    const e = item(1, { event_type: 'MODE_CHANGED', direction: 'N', mode: 'MANUAL' });
    expect(matchesFilters(e, {})).toBe(true);
    expect(matchesFilters(e, { event_type: ['MODE_CHANGED', 'PHASE_CHANGED'] })).toBe(true);
    expect(matchesFilters(e, { event_type: ['PHASE_CHANGED'] })).toBe(false);
    expect(matchesFilters(e, { direction: 'S' })).toBe(false);
    expect(matchesFilters(e, { mode: 'MANUAL' })).toBe(true);
    expect(matchesFilters(e, { from: '2026-12-07T05:00:00+00:00' })).toBe(false);
    expect(matchesFilters(e, { to: '2026-12-07T05:00:00+00:00' })).toBe(true);
  });
});

describe('AuditPanel', () => {
  it('loads history, paginates with next_cursor, and prepends live items without duplicates', async () => {
    fetchMock.mockImplementation(async (input) => {
      const cursor = new URL(String(input), 'http://x').searchParams.get('cursor');
      return cursor === '2' ? ok({ items: [item(1)], next_cursor: null }) : ok({ items: [item(3), item(2)], next_cursor: 2 });
    });
    const stream = fakeStream();
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={stream.subscribe} />);
    await waitFor(() => expect(ids()).toEqual([3, 2]));
    expect(urlOf(0).pathname).toBe(`/api/junctions/${snapshot.id}/history`);

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => expect(ids()).toEqual([3, 2, 1]));
    expect(urlOf(1).searchParams.get('cursor')).toBe('2');
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull();

    stream.push(item(4));
    await waitFor(() => expect(ids()).toEqual([4, 3, 2, 1]));
    stream.push(item(4)); // same id again: ignored
    stream.push(item(3)); // already loaded: not shown twice
    expect(ids()).toEqual([4, 3, 2, 1]);
  });

  it('expands the payload on demand and renders it as text', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [item(1, { payload: { html: '<img src=x onerror=alert(1)>' } })], next_cursor: null }));
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={fakeStream().subscribe} />);
    await waitFor(() => expect(ids()).toEqual([1]));
    expect(document.querySelector('img')).toBeNull(); // never interpreted as HTML
    expect(document.querySelector('pre')?.textContent).toContain('<img src=x onerror=alert(1)>');
  });

  it('sends filters to the server as query params (repeated event_type, ISO datetimes with offset)', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [], next_cursor: null }));
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={fakeStream().subscribe} />);
    await screen.findByText('No events match these filters.');
    fireEvent.click(screen.getByLabelText('MODE_CHANGED'));
    fireEvent.click(screen.getByLabelText('PHASE_CHANGED'));
    fireEvent.change(screen.getByLabelText('Direction'), { target: { value: 'RAMP' } });
    fireEvent.change(screen.getByLabelText('Mode after event'), { target: { value: 'MANUAL' } });
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01T08:30' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-02T09:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(1));
    const u = urlOf(fetchMock.mock.calls.length - 1);
    expect(u.searchParams.getAll('event_type')).toEqual(['MODE_CHANGED', 'PHASE_CHANGED']);
    expect(u.searchParams.get('direction')).toBe('RAMP');
    expect(u.searchParams.get('mode')).toBe('MANUAL');
    expect(u.searchParams.get('from')).toMatch(/^2026-12-01T08:30:00[+-]\d{2}:\d{2}$/);
    expect(u.searchParams.get('to')).toMatch(/^2026-12-02T09:00:00[+-]\d{2}:\d{2}$/);
  });

  it('refuses an inverted date range without calling the server', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [], next_cursor: null }));
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={fakeStream().subscribe} />);
    await screen.findByText('No events match these filters.');
    const calls = fetchMock.mock.calls.length;
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-02T09:00' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-01T09:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await screen.findByText(/must be before/);
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  it('only prepends live items that match the active filters', async () => {
    fetchMock.mockImplementation(async () => ok({ items: [item(1, { event_type: 'MODE_CHANGED' })], next_cursor: null }));
    const stream = fakeStream();
    renderWithProviders(<AuditPanel snapshot={snapshot} subscribeAudit={stream.subscribe} />);
    await waitFor(() => expect(ids()).toEqual([1]));
    fireEvent.click(screen.getByLabelText('MODE_CHANGED'));
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(1));
    await waitFor(() => expect(ids()).toEqual([1]));
    stream.push(item(2, { event_type: 'PHASE_CHANGED' }));
    stream.push(item(3, { event_type: 'MODE_CHANGED' }));
    await waitFor(() => expect(ids()).toEqual([3, 1]));
  });
});
