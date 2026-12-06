import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JunctionListItem } from '@/api/schemas';
import { session } from '@/api/session';
import { ok, renderWithProviders } from '@/test/utils';
import { JunctionSwitcher } from './JunctionSwitcher';

const fetchMock = vi.fn<typeof fetch>();
const j = (id: string, code: string, mode: JunctionListItem['mode'] = 'AUTOMATIC'): JunctionListItem => ({
  id,
  code,
  name: `Junction ${code}`,
  mode,
  controller_status: 'ONLINE',
  updated_at: '2026-12-07T04:00:00Z',
});
const all = [j('1', 'A'), j('2', 'B'), j('3', 'C', 'FAIL_SAFE')];
const options = () => within(screen.getByLabelText('Junction')).getAllByRole('option').map((o) => o.textContent);
const lastUrl = () => new URL(String(fetchMock.mock.calls.at(-1)?.[0]), 'http://x');

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('JunctionSwitcher', () => {
  it('makes no extra request until the filters are opened and used', () => {
    renderWithProviders(<JunctionSwitcher junctions={all} selected="1" onSelect={vi.fn()} />);
    expect(options()).toHaveLength(3);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /Find junction/ }));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends mode, controller_status and sort as query params and shows the server list', async () => {
    fetchMock.mockImplementation(async () => ok([j('3', 'C', 'FAIL_SAFE')]));
    renderWithProviders(<JunctionSwitcher junctions={all} selected="1" onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Find junction/ }));
    fireEvent.change(screen.getByLabelText('Mode'), { target: { value: 'FAIL_SAFE' } });
    fireEvent.change(screen.getByLabelText('Controller'), { target: { value: 'ONLINE' } });
    fireEvent.change(screen.getByLabelText('Sort by'), { target: { value: '-updated_at' } });
    await waitFor(() => expect(Object.fromEntries(lastUrl().searchParams)).toEqual({ mode: 'FAIL_SAFE', controller_status: 'ONLINE', sort: '-updated_at' }));
    expect(lastUrl().pathname).toBe('/api/junctions');
    // the selected junction (A) stays visible even though the filter hides it
    await waitFor(() => expect(options()).toEqual(['A - Junction A (AUTOMATIC)', 'C - Junction C (FAIL SAFE)']));
  });

  it('debounces the search box (one request after typing pauses)', async () => {
    fetchMock.mockImplementation(async () => ok([j('2', 'B')]));
    renderWithProviders(<JunctionSwitcher junctions={all} selected="2" onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Find junction/ }));
    const box = screen.getByLabelText('Search junctions');
    for (const v of ['g', 'ga', 'gate']) fireEvent.change(box, { target: { value: v } });
    expect(fetchMock).not.toHaveBeenCalled();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1), { timeout: 2000 });
    expect(lastUrl().searchParams.get('search')).toBe('gate');
  });

  it('still selects through onSelect', () => {
    const onSelect = vi.fn();
    renderWithProviders(<JunctionSwitcher junctions={all} selected="1" onSelect={onSelect} />);
    fireEvent.change(screen.getByLabelText('Junction'), { target: { value: '3' } });
    expect(onSelect).toHaveBeenCalledWith('3');
  });
});
