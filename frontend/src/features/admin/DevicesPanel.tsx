import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useState } from 'react';
import { api, DEVICE_SORTS, type DeviceSort } from '@/api/endpoints';
import { scopeSchema, type DeviceItem, type Scope } from '@/api/schemas';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { OffsetPager } from '@/components/ui/pager';
import { Skeleton } from '@/components/ui/skeleton';
import { formatClock } from '@/lib/time';
import { useDebouncedValue } from '@/lib/useDebouncedValue';
import { CreateDeviceDialog, EditDeviceDialog } from './DeviceDialogs';

const PAGE = 20;
const SORT_LABELS: Record<DeviceSort, string> = {
  name: 'Name (A to Z)',
  '-name': 'Name (Z to A)',
  scope: 'Scope',
  '-scope': 'Scope (reverse)',
  created_at: 'Oldest first',
  '-created_at': 'Newest first',
};

const asScope = (v: string): Scope | undefined => {
  const r = scopeSchema.safeParse(v);
  return r.success ? r.data : undefined;
};
const asSort = (v: string): DeviceSort | undefined => DEVICE_SORTS.find((s) => s === v);
const asActive = (v: string): boolean | undefined => (v === 'true' ? true : v === 'false' ? false : undefined);

export function DevicesPanel() {
  const [search, setSearch] = useState('');
  const [scope, setScope] = useState('');
  const [active, setActive] = useState('');
  const [sort, setSort] = useState('');
  const [page, setPage] = useState({ key: '', offset: 0 });
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<DeviceItem | null>(null);
  const debounced = useDebouncedValue(search.trim());

  const filterKey = JSON.stringify([debounced, scope, active, sort]);
  const offset = page.key === filterKey ? page.offset : 0;
  const params = { search: debounced || undefined, scope: asScope(scope), is_active: asActive(active), sort: asSort(sort), limit: PAGE, offset };
  const query = useQuery({
    queryKey: ['admin', 'devices', params],
    queryFn: ({ signal }) => api.listDevices(params, signal),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Search devices" hint="Name or key prefix" className="min-w-[12rem]">
          {(f) => <Input id={f.id} type="search" value={search} maxLength={80} onChange={(e) => setSearch(e.target.value)} aria-describedby={f.describedBy} autoComplete="off" />}
        </Field>
        <Field label="Scope">
          {(f) => (
            <Select id={f.id} value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="">Any</option>
              {scopeSchema.options.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Key status">
          {(f) => (
            <Select id={f.id} value={active} onChange={(e) => setActive(e.target.value)}>
              <option value="">Any</option>
              <option value="true">Active</option>
              <option value="false">Revoked</option>
            </Select>
          )}
        </Field>
        <Field label="Sort devices by">
          {(f) => (
            <Select id={f.id} value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="">Default (name)</option>
              {DEVICE_SORTS.map((s) => (
                <option key={s} value={s}>{SORT_LABELS[s]}</option>
              ))}
            </Select>
          )}
        </Field>
        <Button variant="primary" className="ml-auto" onClick={() => setCreating(true)}>
          <Plus aria-hidden="true" size={16} /> New device key
        </Button>
      </div>

      {query.isPending ? (
        <div className="space-y-2" role="status" aria-label="Loading devices">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} className="h-8 w-full" />
          ))}
        </div>
      ) : query.isError && !query.data ? (
        <div className="space-y-2">
          <ErrorNotice error={query.error} />
          <Button onClick={() => void query.refetch()}>Retry</Button>
        </div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[36rem] text-left text-sm" data-testid="devices-table">
              <caption className="sr-only">Device keys</caption>
              <thead className="text-xs uppercase text-slate-600">
                <tr>
                  <th scope="col" className="py-1 pr-2">Name</th>
                  <th scope="col" className="py-1 pr-2">Scope</th>
                  <th scope="col" className="py-1 pr-2">Key</th>
                  <th scope="col" className="py-1 pr-2">Status</th>
                  <th scope="col" className="py-1 pr-2">Created</th>
                  <th scope="col" className="py-1"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((d) => (
                  <tr key={d.id} className="border-t border-slate-100 align-middle" data-device-id={d.id}>
                    <td className="py-1.5 pr-2 font-medium">{d.name}</td>
                    <td className="py-1.5 pr-2">{d.scope}</td>
                    <td className="py-1.5 pr-2"><code className="text-xs">bl_{d.key_prefix}...</code></td>
                    <td className="py-1.5 pr-2">{d.is_active ? <Badge tone="green">Active</Badge> : <Badge tone="red">Revoked</Badge>}</td>
                    <td className="whitespace-nowrap py-1.5 pr-2">{formatClock(d.created_at)}</td>
                    <td className="py-1.5 text-right">
                      <Button size="sm" aria-label={`Edit ${d.name}`} onClick={() => setEditing(d)}>Edit</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {query.data.items.length === 0 ? <p className="py-4 text-sm text-slate-600">No device keys match these filters.</p> : null}
          </div>
          <OffsetPager
            offset={query.data.offset}
            limit={PAGE}
            total={query.data.total}
            shown={query.data.items.length}
            disabled={query.isFetching}
            onChange={(o) => setPage({ key: filterKey, offset: o })}
          />
        </>
      )}
      <CreateDeviceDialog open={creating} onOpenChange={setCreating} />
      <EditDeviceDialog device={editing} onClose={() => setEditing(null)} />
    </div>
  );
}
