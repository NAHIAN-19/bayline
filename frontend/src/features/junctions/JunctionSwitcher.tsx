import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { SlidersHorizontal } from 'lucide-react';
import { useState } from 'react';
import { api, type JunctionListParams, type JunctionSort } from '@/api/endpoints';
import { MODES, controllerStatusSchema, type JunctionListItem, type Mode } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { Field, Input, Select } from '@/components/ui/field';
import { useDebouncedValue } from '@/lib/useDebouncedValue';

type Status = JunctionListItem['controller_status'];

const SORT_OPTIONS: Array<{ value: JunctionSort; label: string }> = [
  { value: 'code', label: 'Code (A to Z)' },
  { value: '-code', label: 'Code (Z to A)' },
  { value: 'name', label: 'Name (A to Z)' },
  { value: '-name', label: 'Name (Z to A)' },
  { value: 'mode', label: 'Mode' },
  { value: '-updated_at', label: 'Recently changed' },
];

function isMode(v: string): v is Mode {
  return (MODES as readonly string[]).includes(v);
}
function isStatus(v: string): v is Status {
  return controllerStatusSchema.safeParse(v).success;
}
function isSort(v: string): v is JunctionSort {
  return SORT_OPTIONS.some((o) => o.value === v);
}

/**
 * The junction picker. `junctions` is the full list (it decides which junction is selected). The optional filter row asks
 * the server for a searched / filtered / sorted list; it only changes what the picker offers, never which one is selected.
 */
export function JunctionSwitcher({
  junctions,
  selected,
  onSelect,
}: {
  junctions: JunctionListItem[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [mode, setMode] = useState('');
  const [status, setStatus] = useState('');
  const [sort, setSort] = useState('');
  const debouncedSearch = useDebouncedValue(search.trim());

  const params: JunctionListParams = {
    search: debouncedSearch || undefined,
    mode: isMode(mode) ? mode : undefined,
    controller_status: isStatus(status) ? status : undefined,
    sort: isSort(sort) ? sort : undefined,
  };
  const filtering = open && Object.values(params).some((v) => v !== undefined);
  const filtered = useQuery({
    queryKey: ['junctions', params],
    queryFn: ({ signal }) => api.listJunctions(params, signal),
    enabled: filtering,
    placeholderData: keepPreviousData,
  });

  const shown = filtering && filtered.data ? filtered.data : junctions;
  // Keep the current selection visible even when the filter hides it, so the picker never shows a blank value.
  const current = junctions.find((j) => j.id === selected);
  const options = current && !shown.some((j) => j.id === current.id) ? [current, ...shown] : shown;

  return (
    <div className="flex flex-wrap items-end gap-3">
      <Field label="Junction" className="min-w-[14rem]">
        {(f) => (
          <Select id={f.id} value={selected ?? ''} onChange={(e) => onSelect(e.target.value)}>
            {options.map((j) => (
              <option key={j.id} value={j.id}>
                {j.code} - {j.name} ({j.mode.replace('_', ' ')})
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Button size="sm" aria-expanded={open} aria-controls="junction-filters" className="mb-0.5" onClick={() => setOpen((o) => !o)}>
        <SlidersHorizontal aria-hidden="true" size={14} /> {open ? 'Hide filters' : 'Find junction'}
      </Button>
      {open ? (
        <div id="junction-filters" className="flex w-full flex-wrap items-end gap-3 rounded-md border border-slate-200 bg-white p-3">
          <Field label="Search junctions" hint="Code or name" className="min-w-[10rem]">
            {(f) => (
              <Input id={f.id} type="search" value={search} maxLength={80} onChange={(e) => setSearch(e.target.value)} aria-describedby={f.describedBy} autoComplete="off" />
            )}
          </Field>
          <Field label="Mode">
            {(f) => (
              <Select id={f.id} value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="">Any</option>
                {MODES.map((m) => (
                  <option key={m} value={m}>{m.replace('_', ' ')}</option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Controller">
            {(f) => (
              <Select id={f.id} value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">Any</option>
                {controllerStatusSchema.options.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Sort by">
            {(f) => (
              <Select id={f.id} value={sort} onChange={(e) => setSort(e.target.value)}>
                <option value="">Default</option>
                {SORT_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </Select>
            )}
          </Field>
          <p role="status" className="text-xs text-slate-600">
            {filtering ? (filtered.isError ? 'Could not load matches.' : filtered.isFetching ? 'Searching...' : `${shown.length} match${shown.length === 1 ? '' : 'es'}`) : null}
          </p>
        </div>
      ) : null}
    </div>
  );
}
