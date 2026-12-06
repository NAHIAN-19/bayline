import { zodResolver } from '@hookform/resolvers/zod';
import { useQueryClient } from '@tanstack/react-query';
import { Check, Copy, TriangleAlert } from 'lucide-react';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { api } from '@/api/endpoints';
import { scopeSchema, type DeviceCreated, type DeviceItem } from '@/api/schemas';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input, Select } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import {
  createDeviceSchema,
  editDeviceSchema,
  toDevicePatch,
  type CreateDeviceValues,
  type EditDeviceValues,
} from './adminSchemas';

const SCOPE_HINT = 'TELEMETRY posts sensor events. CONTROLLER posts controller acknowledgements.';

/** The full key. It exists only in this component's state: closing the dialog discards it for good. */
function OneTimeKey({ created, onClose }: { created: DeviceCreated; onClose: () => void }) {
  const [copied, setCopied] = useState<'yes' | 'no' | null>(null);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied('yes');
    } catch {
      setCopied('no'); // clipboard blocked: the key is selectable below
    }
  };
  return (
    <div className="space-y-3">
      <div role="alert" className="flex gap-2 rounded-md border border-amber-400 bg-amber-50 p-3 text-sm text-amber-950">
        <TriangleAlert aria-hidden="true" size={18} className="mt-0.5 shrink-0" />
        <p>
          <strong>Copy this key now.</strong> It is shown only once and cannot be retrieved later: the server stores only a hash. If it is lost, create a new
          device key and revoke this one.
        </p>
      </div>
      <p className="text-sm">
        Device <strong>{created.name}</strong> ({created.scope}). Send it as <code className="rounded bg-slate-100 px-1">Authorization: Device &lt;key&gt;</code>.
      </p>
      <div className="flex gap-2">
        <input
          readOnly
          aria-label="Device key"
          value={created.key}
          onFocus={(e) => e.currentTarget.select()}
          className="block w-full rounded-md border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-sm"
        />
        <Button onClick={() => void copy()} aria-label="Copy device key">
          {copied === 'yes' ? <Check aria-hidden="true" size={16} /> : <Copy aria-hidden="true" size={16} />}
          {copied === 'yes' ? 'Copied' : 'Copy'}
        </Button>
      </div>
      {copied === 'no' ? <p role="status" className="text-xs text-red-700">Could not copy automatically. Select the key above and copy it by hand.</p> : null}
      <div className="flex justify-end">
        <Button variant="primary" onClick={onClose}>I have saved the key</Button>
      </div>
    </div>
  );
}

function CreateDeviceForm({ onCreated }: { onCreated: (d: DeviceCreated) => void }) {
  const queryClient = useQueryClient();
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<CreateDeviceValues>({ resolver: zodResolver(createDeviceSchema), defaultValues: { name: '', scope: 'TELEMETRY' } });
  const create = useGuardedMutation(async (v: CreateDeviceValues) => {
    const device = await api.createDevice({ name: v.name.trim(), scope: v.scope });
    await queryClient.invalidateQueries({ queryKey: ['admin', 'devices'] });
    onCreated(device);
    return device;
  });
  const server = fieldErrors(create.error);
  return (
    <form onSubmit={handleSubmit((v) => void create.run(v))} noValidate className="space-y-3">
      <Field label="Name" hint="For example: gate-3 sensor" error={errors.name?.message ?? server.name}>
        {(f) => <Input {...register('name')} id={f.id} maxLength={80} autoComplete="off" invalid={f.invalid} aria-describedby={f.describedBy} />}
      </Field>
      <Field label="Scope" hint={SCOPE_HINT} error={server.scope}>
        {(f) => (
          <Select {...register('scope')} id={f.id} aria-describedby={f.describedBy}>
            {scopeSchema.options.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </Select>
        )}
      </Field>
      <ErrorNotice error={create.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={create.blocked}>
          {create.pending ? 'Creating...' : create.cooldown > 0 ? `Wait ${create.cooldown} s` : 'Create device key'}
        </Button>
      </div>
    </form>
  );
}

export function CreateDeviceDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [created, setCreated] = useState<DeviceCreated | null>(null);
  const close = () => {
    setCreated(null); // drop the one-time key
    onOpenChange(false);
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => (o ? onOpenChange(true) : close())}
      title={created ? 'Device key created' : 'New device key'}
      description={created ? 'This is the only time the key is shown.' : 'Machine credentials for sensors and controllers.'}
    >
      {created ? <OneTimeKey created={created} onClose={close} /> : <CreateDeviceForm onCreated={setCreated} />}
    </Dialog>
  );
}

function EditDeviceForm({ device, onDone }: { device: DeviceItem; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [nothing, setNothing] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<EditDeviceValues>({ resolver: zodResolver(editDeviceSchema), defaultValues: { name: device.name, is_active: device.is_active } });
  const save = useGuardedMutation(async (v: EditDeviceValues) => {
    const body = toDevicePatch(v, device);
    if (Object.keys(body).length === 0) {
      setNothing(true);
      return null;
    }
    setNothing(false);
    const next = await api.updateDevice(device.id, body);
    await queryClient.invalidateQueries({ queryKey: ['admin', 'devices'] });
    toast.success(`Device ${next.name} updated`);
    onDone();
    return next;
  });
  const server = fieldErrors(save.error);
  return (
    <form onSubmit={handleSubmit((v) => void save.run(v))} noValidate className="space-y-3">
      <Field label="Name" error={errors.name?.message ?? server.name}>
        {(f) => <Input {...register('name')} id={f.id} maxLength={80} autoComplete="off" invalid={f.invalid} aria-describedby={f.describedBy} />}
      </Field>
      <label className="flex items-center gap-2 text-sm font-medium">
        <input type="checkbox" {...register('is_active')} /> Key active
      </label>
      <p className="text-xs text-slate-600">Unticking revokes the key: its next request gets 401. The secret itself cannot be shown again.</p>
      {nothing ? <p role="status" className="text-sm text-slate-700">Nothing to save: no value was changed.</p> : null}
      <ErrorNotice error={save.error} />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={save.blocked}>
          {save.pending ? 'Saving...' : save.cooldown > 0 ? `Wait ${save.cooldown} s` : 'Save changes'}
        </Button>
      </div>
    </form>
  );
}

export function EditDeviceDialog({ device, onClose }: { device: DeviceItem | null; onClose: () => void }) {
  return (
    <Dialog open={device !== null} onOpenChange={(o) => !o && onClose()} title={device ? `Edit ${device.name}` : 'Edit device'} description="Rename the device or revoke its key.">
      {device ? <EditDeviceForm key={device.id} device={device} onDone={onClose} /> : null}
    </Dialog>
  );
}
