import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useState } from 'react';
import { api, USER_SORTS, type UserSort } from '@/api/endpoints';
import { roleSchema, type Role, type UserItem } from '@/api/schemas';
import { useAuth } from '@/auth/useAuth';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { OffsetPager } from '@/components/ui/pager';
import { Skeleton } from '@/components/ui/skeleton';
import { formatClock } from '@/lib/time';
import { useDebouncedValue } from '@/lib/useDebouncedValue';
import { CreateUserDialog, EditUserDialog } from './UserDialogs';

const PAGE = 20;
const SORT_LABELS: Record<UserSort, string> = {
  email: 'Email (A to Z)',
  '-email': 'Email (Z to A)',
  role: 'Role (low to high)',
  '-role': 'Role (high to low)',
  created_at: 'Oldest first',
  '-created_at': 'Newest first',
};

const asRole = (v: string): Role | undefined => {
  const r = roleSchema.safeParse(v);
  return r.success ? r.data : undefined;
};
const asSort = (v: string): UserSort | undefined => USER_SORTS.find((s) => s === v);
const asActive = (v: string): boolean | undefined => (v === 'true' ? true : v === 'false' ? false : undefined);

export function UsersPanel() {
  const { user: me } = useAuth();
  const [search, setSearch] = useState('');
  const [role, setRole] = useState('');
  const [active, setActive] = useState('');
  const [sort, setSort] = useState('');
  const [page, setPage] = useState({ key: '', offset: 0 });
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<UserItem | null>(null);
  const debounced = useDebouncedValue(search.trim());

  const filterKey = JSON.stringify([debounced, role, active, sort]);
  const offset = page.key === filterKey ? page.offset : 0; // any filter change goes back to the first page
  const params = { search: debounced || undefined, role: asRole(role), is_active: asActive(active), sort: asSort(sort), limit: PAGE, offset };
  const query = useQuery({
    queryKey: ['admin', 'users', params],
    queryFn: ({ signal }) => api.listUsers(params, signal),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Search users" hint="Email" className="min-w-[12rem]">
          {(f) => <Input id={f.id} type="search" value={search} maxLength={80} onChange={(e) => setSearch(e.target.value)} aria-describedby={f.describedBy} autoComplete="off" />}
        </Field>
        <Field label="Role">
          {(f) => (
            <Select id={f.id} value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="">Any</option>
              {roleSchema.options.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Status">
          {(f) => (
            <Select id={f.id} value={active} onChange={(e) => setActive(e.target.value)}>
              <option value="">Any</option>
              <option value="true">Active</option>
              <option value="false">Deactivated</option>
            </Select>
          )}
        </Field>
        <Field label="Sort users by">
          {(f) => (
            <Select id={f.id} value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="">Default (email)</option>
              {USER_SORTS.map((s) => (
                <option key={s} value={s}>{SORT_LABELS[s]}</option>
              ))}
            </Select>
          )}
        </Field>
        <Button variant="primary" className="ml-auto" onClick={() => setCreating(true)}>
          <Plus aria-hidden="true" size={16} /> New user
        </Button>
      </div>

      {query.isPending ? (
        <div className="space-y-2" role="status" aria-label="Loading users">
          {Array.from({ length: 5 }, (_, i) => (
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
            <table className="w-full min-w-[40rem] text-left text-sm" data-testid="users-table">
              <caption className="sr-only">Users</caption>
              <thead className="text-xs uppercase text-slate-600">
                <tr>
                  <th scope="col" className="py-1 pr-2">Email</th>
                  <th scope="col" className="py-1 pr-2">Role</th>
                  <th scope="col" className="py-1 pr-2">Status</th>
                  <th scope="col" className="py-1 pr-2">Devices</th>
                  <th scope="col" className="py-1 pr-2">Created</th>
                  <th scope="col" className="py-1"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((u) => {
                  const self = u.id === me?.id;
                  return (
                    <tr key={u.id} className="border-t border-slate-100 align-middle" data-user-id={u.id}>
                      <td className="py-1.5 pr-2 font-medium">
                        {u.email} {self ? <Badge tone="blue">you</Badge> : null}
                      </td>
                      <td className="py-1.5 pr-2">{u.role}</td>
                      <td className="py-1.5 pr-2">{u.is_active ? <Badge tone="green">Active</Badge> : <Badge tone="red">Deactivated</Badge>}</td>
                      <td className="py-1.5 pr-2">{u.active_sessions ?? '-'}</td>
                      <td className="whitespace-nowrap py-1.5 pr-2">{formatClock(u.created_at)}</td>
                      <td className="py-1.5 text-right">
                        <Button
                          size="sm"
                          aria-label={`Edit ${u.email}`}
                          disabled={self}
                          title={self ? 'You cannot change your own role or status. Use the Account page for your password.' : undefined}
                          onClick={() => setEditing(u)}
                        >
                          Edit
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {query.data.items.length === 0 ? <p className="py-4 text-sm text-slate-600">No users match these filters.</p> : null}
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
      <CreateUserDialog open={creating} onOpenChange={setCreating} />
      <EditUserDialog user={editing} onClose={() => setEditing(null)} />
    </div>
  );
}
