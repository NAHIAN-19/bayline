import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { makeSnapshot } from '@/test/factories';
import { fail, ok, renderWithProviders } from '@/test/utils';
import { CreateJunctionDialog } from './CreateJunctionDialog';
import { createJunctionSchema, EMPTY_CREATE_VALUES, parseDirections, serverKeyToFormKey, toCreatePayload } from './createJunctionSchema';

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'admin@example.com', role: 'ADMIN' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const valid = {
  ...EMPTY_CREATE_VALUES,
  code: 'B2',
  name: 'Junction B',
  groups: [
    { name: 'NORTH', directions: 'NORTH' },
    { name: 'CROSS', directions: 'EAST, WEST' },
    { name: 'RAMP', directions: 'RAMP' },
  ],
};

describe('createJunctionSchema', () => {
  it('accepts a 3-group topology and builds the API payload (optional timings omitted)', () => {
    expect(createJunctionSchema.safeParse(valid).success).toBe(true);
    expect(toCreatePayload(valid)).toEqual({
      code: 'B2',
      name: 'Junction B',
      phase_groups: [
        { name: 'NORTH', directions: ['NORTH'] },
        { name: 'CROSS', directions: ['EAST', 'WEST'] },
        { name: 'RAMP', directions: ['RAMP'] },
      ],
      controller_mode: 'AUTO',
    });
  });

  it('includes only the timings that were filled in', () => {
    const v = { ...valid, timings: { ...valid.timings, yellow_seconds: '6', recall_seconds: '0' }, controller_mode: 'MANUAL' as const };
    expect(toCreatePayload(v)).toMatchObject({ timings: { yellow_seconds: 6, recall_seconds: 0 }, controller_mode: 'MANUAL' });
  });

  it.each([
    ['lowercase code', { ...valid, code: 'b' }, 'code'],
    ['one group only', { ...valid, groups: [valid.groups[0]!] }, 'groups'],
    ['duplicate direction across groups', { ...valid, groups: [{ name: 'A', directions: 'X' }, { name: 'B', directions: 'X, Y' }] }, 'groups'],
    ['yellow below the safety minimum', { ...valid, timings: { ...valid.timings, yellow_seconds: '4' } }, 'timings'],
    ['all-red below the safety minimum', { ...valid, timings: { ...valid.timings, all_red_seconds: '1' } }, 'timings'],
    ['max green not above min green', { ...valid, timings: { ...valid.timings, min_green_seconds: '10', max_green_seconds: '10' } }, 'timings'],
    ['more than 8 directions in a group', { ...valid, groups: [{ name: 'A', directions: '1,2,3,4,5,6,7,8,9' }, valid.groups[1]!] }, 'groups'],
    ['duplicate group names', { ...valid, groups: [valid.groups[0]!, { ...valid.groups[1]!, name: 'NORTH' }] }, 'groups'],
  ])('rejects %s', (_name, values, path) => {
    const r = createJunctionSchema.safeParse(values);
    expect(r.success).toBe(false);
    expect(r.error?.issues.some((i) => i.path[0] === path)).toBe(true);
  });

  it('parses direction lists and maps server field keys to form paths', () => {
    expect(parseDirections(' N,S  E ,, W')).toEqual(['N', 'S', 'E', 'W']);
    expect(serverKeyToFormKey('phase_groups.1.directions.0')).toBe('groups.1.directions');
    expect(serverKeyToFormKey('phase_groups.0.name')).toBe('groups.0.name');
    expect(serverKeyToFormKey('timings.yellow_seconds')).toBe('timings.yellow_seconds');
  });
});

describe('CreateJunctionDialog', () => {
  it('lets an admin add and remove groups, with a floor of 2', () => {
    renderWithProviders(<CreateJunctionDialog onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /New junction/ }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getAllByLabelText(/^Group \d+ name$/)).toHaveLength(2);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add group' }));
    expect(within(dialog).getAllByLabelText(/^Group \d+ name$/)).toHaveLength(3);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove group 3' }));
    expect(within(dialog).getAllByLabelText(/^Group \d+ name$/)).toHaveLength(2);
    expect((within(dialog).getByRole('button', { name: 'Remove group 1' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows server error.fields under the matching fields', async () => {
    fetchMock.mockImplementation(async () =>
      fail(400, 'VALIDATION_ERROR', {
        fields: { code: ['Junction with this code already exists.'], phase_groups: [{}, { directions: ['Direction EAST is used twice.'] }], timings: { yellow_seconds: ['Too low.'] } },
      }),
    );
    renderWithProviders(<CreateJunctionDialog onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /New junction/ }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Code'), { target: { value: 'a1' } });
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Alpha' } });
    fireEvent.change(within(dialog).getByLabelText('Group 1 name'), { target: { value: 'north' } });
    fireEvent.change(within(dialog).getByLabelText('Group 1 directions'), { target: { value: 'NORTH' } });
    fireEvent.change(within(dialog).getByLabelText('Group 2 name'), { target: { value: 'cross' } });
    fireEvent.change(within(dialog).getByLabelText('Group 2 directions'), { target: { value: 'EAST, WEST' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create junction' }));
    await within(dialog).findByText('Junction with this code already exists.');
    expect(within(dialog).getByText('Direction EAST is used twice.')).toBeTruthy();
    expect(within(dialog).getByText('Too low.')).toBeTruthy();
    const sent = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
    expect(sent).toMatchObject({ code: 'A1', phase_groups: [{ name: 'NORTH', directions: ['NORTH'] }, { name: 'CROSS', directions: ['EAST', 'WEST'] }] });
  });

  it('creates the junction, reports its id and closes', async () => {
    const created = makeSnapshot();
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/junctions' ? ok(created, 201) : ok([])));
    const onCreated = vi.fn();
    renderWithProviders(<CreateJunctionDialog onCreated={onCreated} />);
    fireEvent.click(screen.getByRole('button', { name: /New junction/ }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Code'), { target: { value: 'T3' } });
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Test' } });
    fireEvent.change(within(dialog).getByLabelText('Group 1 name'), { target: { value: 'A' } });
    fireEvent.change(within(dialog).getByLabelText('Group 1 directions'), { target: { value: 'N' } });
    fireEvent.change(within(dialog).getByLabelText('Group 2 name'), { target: { value: 'B' } });
    fireEvent.change(within(dialog).getByLabelText('Group 2 directions'), { target: { value: 'E' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create junction' }));
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created.id));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});
