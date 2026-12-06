import { useEffect, useRef, useState } from 'react';
import type { HistoryFilters, HistorySort } from '@/api/endpoints';
import { MODES } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { Field, Input, Select } from '@/components/ui/field';
import { toOffsetIso } from '@/lib/time';
import { useDebouncedValue } from '@/lib/useDebouncedValue';
import { ACTOR_TYPES, EVENT_TYPES } from './eventTypes';

interface Props {
  directions: string[];
  onApply: (filters: HistoryFilters) => void;
}

const SEARCH_MAX = 80;

/**
 * Draft state lives here; the query changes when "Apply" is pressed. The search box is the exception: it applies itself
 * once typing pauses (debounced), on top of whatever filters were last applied.
 */
export function AuditFilters({ directions, onApply }: Props) {
  const [types, setTypes] = useState<string[]>([]);
  const [direction, setDirection] = useState('');
  const [mode, setMode] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [actor, setActor] = useState('');
  const [sort, setSort] = useState<HistorySort>('newest');
  const [search, setSearch] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const applied = useRef<HistoryFilters>({});

  const debouncedSearch = useDebouncedValue(search.trim());
  const lastSearch = useRef('');
  useEffect(() => {
    if (debouncedSearch === lastSearch.current) return;
    lastSearch.current = debouncedSearch;
    applied.current = { ...applied.current, search: debouncedSearch || undefined };
    onApply(applied.current);
  }, [debouncedSearch, onApply]);

  const commit = (filters: HistoryFilters) => {
    lastSearch.current = filters.search ?? '';
    applied.current = filters;
    onApply(filters);
  };

  const apply = () => {
    const fromDate = from ? new Date(from) : null;
    const toDate = to ? new Date(to) : null;
    if ((fromDate && Number.isNaN(fromDate.getTime())) || (toDate && Number.isNaN(toDate.getTime()))) {
      setProblem('Enter a valid date and time.');
      return;
    }
    if (fromDate && toDate && fromDate > toDate) {
      setProblem('"From" must be before "To".');
      return;
    }
    setProblem(null);
    commit({
      event_type: types.length ? types : undefined,
      direction: direction || undefined,
      mode: mode || undefined,
      from: fromDate ? toOffsetIso(fromDate) : undefined,
      to: toDate ? toOffsetIso(toDate) : undefined,
      actor_type: actor || undefined,
      search: search.trim() || undefined,
      sort: sort === 'oldest' ? 'oldest' : undefined,
    });
  };

  const clear = () => {
    setTypes([]);
    setDirection('');
    setMode('');
    setFrom('');
    setTo('');
    setActor('');
    setSort('newest');
    setSearch('');
    setProblem(null);
    commit({});
  };

  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        apply();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Search" hint="Event, direction, actor or details, e.g. TRUCK-7" className="sm:col-span-2">
          {(f) => (
            <Input
              id={f.id}
              type="search"
              value={search}
              maxLength={SEARCH_MAX}
              onChange={(e) => setSearch(e.target.value)}
              aria-describedby={f.describedBy}
              autoComplete="off"
            />
          )}
        </Field>
        <Field label="Actor">
          {(f) => (
            <Select id={f.id} value={actor} onChange={(e) => setActor(e.target.value)}>
              <option value="">Any</option>
              {ACTOR_TYPES.map((a) => (
                <option key={a} value={a}>{a}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Order">
          {(f) => (
            <Select id={f.id} value={sort} onChange={(e) => setSort(e.target.value === 'oldest' ? 'oldest' : 'newest')}>
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
            </Select>
          )}
        </Field>
        <Field label="Direction">
          {(f) => (
            <Select id={f.id} value={direction} onChange={(e) => setDirection(e.target.value)}>
              <option value="">Any</option>
              {directions.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Mode after event">
          {(f) => (
            <Select id={f.id} value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="">Any</option>
              {MODES.map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="From" error={problem ?? undefined}>
          {(f) => <Input id={f.id} type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} invalid={f.invalid} aria-describedby={f.describedBy} />}
        </Field>
        <Field label="To">
          {(f) => <Input id={f.id} type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)} />}
        </Field>
      </div>
      <details className="rounded-md border border-slate-200 p-2">
        <summary className="cursor-pointer text-sm font-medium">Event types ({types.length ? `${types.length} selected` : 'all'})</summary>
        <fieldset className="mt-2 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
          <legend className="sr-only">Event types</legend>
          {EVENT_TYPES.map((t) => (
            <label key={t} className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={types.includes(t)}
                onChange={(e) => setTypes((prev) => (e.target.checked ? [...prev, t] : prev.filter((x) => x !== t)))}
              />
              {t}
            </label>
          ))}
        </fieldset>
      </details>
      <div className="flex gap-2">
        <Button type="submit" variant="primary">Apply filters</Button>
        <Button onClick={clear}>Clear</Button>
      </div>
    </form>
  );
}
