import { zodResolver } from '@hookform/resolvers/zod';
import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { api } from '@/api/endpoints';
import { roleSchema, type UserItem } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import {
  createUserSchema,
  editUserSchema,
  MIN_PASSWORD,
  toUserPatch,
  type CreateUserValues,
  type EditUserValues,
} from './adminSchemas';

const ROLES = roleSchema.options;

function submitLabel(m: { pending: boolean; cooldown: number }, idle: string, busy: string): string {
  return m.pending ? busy : m.cooldown > 0 ? `Wait ${m.cooldown} s` : idle;
}

function CreateUserForm({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient();
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<CreateUserValues>({ resolver: zodResolver(createUserSchema), defaultValues: { email: '', password: '', role: 'VIEWER' } });
  const create = useGuardedMutation(async (v: CreateUserValues) => {
    const user = await api.createUser(v);
    await queryClient.invalidateQueries({ queryKey: ['admin', 'users'] });
    toast.success(`User ${user.email} created`);
    onDone();
    return user;
  });
  const server = fieldErrors(create.error);
  return (
    <form onSubmit={handleSubmit((v) => void create.run(v))} noValidate className="space-y-3">
      <Field label="Email" error={errors.email?.message ?? server.email}>
        {(f) => <Input {...register('email')} id={f.id} type="email" autoComplete="off" invalid={f.invalid} aria-describedby={f.describedBy} />}
      </Field>
      <Field label="Initial password" hint={`At least ${MIN_PASSWORD} characters, not a common password.`} error={errors.password?.message ?? server.password}>
        {(f) => <Input {...register('password')} id={f.id} type="password" autoComplete="new-password" invalid={f.invalid} aria-describedby={f.describedBy} />}
      </Field>
      <Field label="Role" error={server.role}>
        {(f) => (
          <Select {...register('role')} id={f.id} aria-describedby={f.describedBy}>
            {ROLES.map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </Select>
        )}
      </Field>
      <ErrorNotice error={create.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={create.blocked}>{submitLabel(create, 'Create user', 'Creating...')}</Button>
      </div>
    </form>
  );
}

export function CreateUserDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New user" description="Creates an account with the chosen role. Users are deactivated, never deleted.">
      <CreateUserForm onDone={() => onOpenChange(false)} />
    </Dialog>
  );
}

function EditUserForm({ user, onDone }: { user: UserItem; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [nothing, setNothing] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<EditUserValues>({
    resolver: zodResolver(editUserSchema),
    defaultValues: { role: user.role, is_active: user.is_active, password: '' },
  });
  const save = useGuardedMutation(async (v: EditUserValues) => {
    const body = toUserPatch(v, user);
    if (Object.keys(body).length === 0) {
      setNothing(true);
      return null;
    }
    setNothing(false);
    const next = await api.updateUser(user.id, body);
    await queryClient.invalidateQueries({ queryKey: ['admin', 'users'] });
    toast.success(`User ${next.email} updated`);
    onDone();
    return next;
  });
  const server = fieldErrors(save.error);
  return (
    <form onSubmit={handleSubmit((v) => void save.run(v))} noValidate className="space-y-3">
      <Field label="Role" error={server.role}>
        {(f) => (
          <Select {...register('role')} id={f.id} aria-describedby={f.describedBy}>
            {ROLES.map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </Select>
        )}
      </Field>
      <label className="flex items-center gap-2 text-sm font-medium">
        <input type="checkbox" {...register('is_active')} /> Account active
      </label>
      <Field label="Reset password (optional)" hint={`Leave blank to keep it. At least ${MIN_PASSWORD} characters.`} error={errors.password?.message ?? server.password}>
        {(f) => <Input {...register('password')} id={f.id} type="password" autoComplete="new-password" invalid={f.invalid} aria-describedby={f.describedBy} />}
      </Field>
      <p className="text-xs text-slate-600">Changing the role, the active flag or the password signs this user out of every device.</p>
      {nothing ? <p role="status" className="text-sm text-slate-700">Nothing to save: no value was changed.</p> : null}
      <ErrorNotice error={save.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={save.blocked}>{submitLabel(save, 'Save changes', 'Saving...')}</Button>
      </div>
    </form>
  );
}

export function EditUserDialog({ user, onClose }: { user: UserItem | null; onClose: () => void }) {
  return (
    <Dialog open={user !== null} onOpenChange={(o) => !o && onClose()} title={user ? `Edit ${user.email}` : 'Edit user'} description="Change role, status or reset the password.">
      {user ? <EditUserForm key={user.id} user={user} onDone={onClose} /> : null}
    </Dialog>
  );
}
