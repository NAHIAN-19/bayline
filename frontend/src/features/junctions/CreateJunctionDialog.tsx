import { zodResolver } from '@hookform/resolvers/zod';
import { useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { useFieldArray, useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { api } from '@/api/endpoints';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import {
  createJunctionSchema,
  EMPTY_CREATE_VALUES,
  serverKeyToFormKey,
  TIMING_FIELDS,
  toCreatePayload,
  type CreateJunctionValues,
} from './createJunctionSchema';

function CreateJunctionForm({ onCreated }: { onCreated: (id: string) => void }) {
  const queryClient = useQueryClient();
  const {
    register,
    control,
    handleSubmit,
    formState: { errors },
  } = useForm<CreateJunctionValues>({ resolver: zodResolver(createJunctionSchema), defaultValues: EMPTY_CREATE_VALUES });
  const { fields, append, remove } = useFieldArray({ control, name: 'groups' });
  const create = useGuardedMutation(async (v: CreateJunctionValues) => {
    const snapshot = await api.createJunction(toCreatePayload(v));
    await queryClient.invalidateQueries({ queryKey: ['junctions'] });
    toast.success(`Junction ${snapshot.code} created`);
    onCreated(snapshot.id);
    return snapshot;
  });

  // Server field errors, re-keyed to the form's paths. Anything we cannot place is listed at the bottom.
  const server: Record<string, string[]> = {};
  for (const [key, msgs] of Object.entries(fieldErrors(create.error))) server[serverKeyToFormKey(key)] = msgs;
  const formKeys = new Set<string>(['code', 'name', 'controller_mode']);
  fields.forEach((_, i) => ['name', 'directions'].forEach((k) => formKeys.add(`groups.${i}.${k}`)));
  TIMING_FIELDS.forEach((f) => formKeys.add(`timings.${f.key}`));
  const unplaced = Object.entries(server).filter(([k]) => !formKeys.has(k));

  return (
    <form onSubmit={handleSubmit((v) => void create.run(v))} noValidate className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Code" hint="Uppercase letters and digits, e.g. B" error={errors.code?.message ?? server.code}>
          {(f) => <Input {...register('code', { setValueAs: (v: string) => v.toUpperCase() })} id={f.id} className="uppercase" invalid={f.invalid} aria-describedby={f.describedBy} maxLength={8} autoComplete="off" />}
        </Field>
        <Field label="Name" error={errors.name?.message ?? server.name}>
          {(f) => <Input {...register('name')} id={f.id} invalid={f.invalid} aria-describedby={f.describedBy} maxLength={80} autoComplete="off" />}
        </Field>
      </div>

      <fieldset className="space-y-2">
        <legend className="text-sm font-semibold">Phase groups (directions in one group may be green together)</legend>
        {errors.groups?.root?.message || errors.groups?.message ? (
          <p role="alert" className="text-xs font-medium text-red-700">{errors.groups?.root?.message ?? errors.groups?.message}</p>
        ) : null}
        {server.phase_groups ? <p role="alert" className="text-xs font-medium text-red-700">{server.phase_groups.join(' ')}</p> : null}
        {fields.map((field, i) => (
          <div key={field.id} className="grid grid-cols-[1fr_2fr_auto] items-start gap-2 rounded-md border border-slate-200 p-2">
            <Field label={`Group ${i + 1} name`} error={errors.groups?.[i]?.name?.message ?? server[`groups.${i}.name`]}>
              {(f) => <Input {...register(`groups.${i}.name`, { setValueAs: (v: string) => v.toUpperCase() })} id={f.id} className="uppercase" invalid={f.invalid} aria-describedby={f.describedBy} maxLength={8} autoComplete="off" />}
            </Field>
            <Field label={`Group ${i + 1} directions`} hint="comma separated, e.g. N, S" error={errors.groups?.[i]?.directions?.message ?? server[`groups.${i}.directions`]}>
              {(f) => <Input {...register(`groups.${i}.directions`)} id={f.id} invalid={f.invalid} aria-describedby={f.describedBy} autoComplete="off" />}
            </Field>
            <Button
              variant="ghost"
              className="mt-6"
              aria-label={`Remove group ${i + 1}`}
              disabled={fields.length <= 2}
              onClick={() => remove(i)}
            >
              <Trash2 aria-hidden="true" size={16} />
            </Button>
          </div>
        ))}
        <Button size="sm" disabled={fields.length >= 8} onClick={() => append({ name: '', directions: '' })}>
          <Plus aria-hidden="true" size={14} /> Add group
        </Button>
      </fieldset>

      <fieldset>
        <legend className="mb-1 text-sm font-semibold">Timings (optional; blank uses the server default)</legend>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {TIMING_FIELDS.map((t) => (
            <Field key={t.key} label={t.label} hint={t.hint || undefined} error={errors.timings?.[t.key]?.message ?? server[`timings.${t.key}`]}>
              {(f) => <Input {...register(`timings.${t.key}`)} id={f.id} inputMode="numeric" invalid={f.invalid} aria-describedby={f.describedBy} />}
            </Field>
          ))}
        </div>
      </fieldset>

      <Field label="Controller mode" hint="AUTO: simulated controller acknowledges by itself. MANUAL: you send ACKs from the Simulation tab." error={server.controller_mode}>
        {(f) => (
          <Select {...register('controller_mode')} id={f.id} aria-describedby={f.describedBy}>
            <option value="AUTO">AUTO</option>
            <option value="MANUAL">MANUAL</option>
          </Select>
        )}
      </Field>

      {unplaced.length > 0 ? (
        <ul role="alert" className="list-disc rounded-md border border-red-300 bg-red-50 p-3 pl-6 text-sm text-red-900">
          {unplaced.map(([k, msgs]) => (
            <li key={k}>
              {k === 'non_field_errors' ? '' : `${k}: `}
              {msgs.join(' ')}
            </li>
          ))}
        </ul>
      ) : null}
      <ErrorNotice error={create.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={create.blocked}>
          {create.pending ? 'Creating...' : create.cooldown > 0 ? `Wait ${create.cooldown} s` : 'Create junction'}
        </Button>
      </div>
    </form>
  );
}

/** ADMIN-only. The button is hidden for other roles; the server refuses them anyway. */
export function CreateJunctionDialog({ onCreated }: { onCreated: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="primary" onClick={() => setOpen(true)}>
        <Plus aria-hidden="true" size={16} /> New junction
      </Button>
      <Dialog open={open} onOpenChange={setOpen} title="New junction" description="Topology is data: 2 to 8 phase groups, 1 to 8 directions each.">
        <CreateJunctionForm
          onCreated={(id) => {
            onCreated(id);
            setOpen(false);
          }}
        />
      </Dialog>
    </>
  );
}
