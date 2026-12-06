import { zodResolver } from '@hookform/resolvers/zod';
import { useQueryClient } from '@tanstack/react-query';
import { Settings } from 'lucide-react';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { api } from '@/api/endpoints';
import type { Snapshot } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import {
  junctionSettingsSchema,
  SETTINGS_TIMING_FIELDS,
  settingsDefaults,
  toUpdatePayload,
  type JunctionSettingsValues,
} from './junctionSettingsSchema';

function SettingsForm({ snapshot, onSaved }: { snapshot: Snapshot; onSaved: () => void }) {
  const queryClient = useQueryClient();
  const [unchanged, setUnchanged] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<JunctionSettingsValues>({ resolver: zodResolver(junctionSettingsSchema), defaultValues: settingsDefaults(snapshot) });
  const save = useGuardedMutation(async (v: JunctionSettingsValues) => {
    const body = toUpdatePayload(v, snapshot);
    if (Object.keys(body).length === 0) {
      setUnchanged(true);
      return null;
    }
    setUnchanged(false);
    const next = await api.updateJunction(snapshot.id, body);
    await queryClient.invalidateQueries({ queryKey: ['junctions'] });
    toast.success(`Junction ${next.code} updated`);
    onSaved();
    return next;
  });

  const server = fieldErrors(save.error);
  const placed = new Set<string>(['name', 'controller_mode', ...SETTINGS_TIMING_FIELDS.map((f) => `timings.${f.key}`)]);
  const unplaced = Object.entries(server).filter(([k]) => !placed.has(k));

  return (
    <form onSubmit={handleSubmit((v) => void save.run(v))} noValidate className="space-y-4">
      <Field label="Name" error={errors.name?.message ?? server.name}>
        {(f) => <Input {...register('name')} id={f.id} invalid={f.invalid} aria-describedby={f.describedBy} maxLength={80} autoComplete="off" />}
      </Field>
      <Field
        label="Controller mode"
        hint="AUTO: simulated controller acknowledges by itself. MANUAL: you send ACKs from the Simulation tab."
        error={server.controller_mode}
      >
        {(f) => (
          <Select {...register('controller_mode')} id={f.id} aria-describedby={f.describedBy}>
            <option value="AUTO">AUTO</option>
            <option value="MANUAL">MANUAL</option>
          </Select>
        )}
      </Field>
      <fieldset>
        <legend className="mb-1 text-sm font-semibold">Timings</legend>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {SETTINGS_TIMING_FIELDS.map((t) => (
            <Field key={t.key} label={t.label} hint={t.hint || undefined} error={errors.timings?.[t.key]?.message ?? server[`timings.${t.key}`]}>
              {(f) => <Input {...register(`timings.${t.key}`)} id={f.id} inputMode="numeric" invalid={f.invalid} aria-describedby={f.describedBy} />}
            </Field>
          ))}
        </div>
      </fieldset>
      <p className="text-xs text-slate-600">
        Phase groups and directions cannot be edited: re-wiring a live junction means creating a new one. Yellow stays at least 5 s and all red at least 2 s.
      </p>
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
      {unchanged ? <p role="status" className="text-sm text-slate-700">Nothing to save: no value was changed.</p> : null}
      <ErrorNotice error={save.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={save.blocked}>
          {save.pending ? 'Saving...' : save.cooldown > 0 ? `Wait ${save.cooldown} s` : 'Save changes'}
        </Button>
      </div>
    </form>
  );
}

/** ADMIN only: the trigger is not rendered for other roles (the server refuses them anyway). */
export function JunctionSettingsDialog({ snapshot }: { snapshot: Snapshot }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="sm" onClick={() => setOpen(true)}>
        <Settings aria-hidden="true" size={14} /> Settings
      </Button>
      <Dialog open={open} onOpenChange={setOpen} title={`Junction ${snapshot.code} settings`} description="Tune the name, timings and controller mode. Every change is audited.">
        <SettingsForm snapshot={snapshot} onSaved={() => setOpen(false)} />
      </Dialog>
    </>
  );
}
