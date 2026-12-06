import { z } from 'zod';
import type { UpdateDeviceBody, UpdateUserBody } from '@/api/endpoints';
import { roleSchema, scopeSchema, type DeviceItem, type UserItem } from '@/api/schemas';

/** Same limits as the API (openapi.yaml): the server stays the authority and also rejects common passwords. */
export const MIN_PASSWORD = 12;

const password = z.string().min(MIN_PASSWORD, `Use at least ${MIN_PASSWORD} characters.`).max(128, 'At most 128 characters.');

export const createUserSchema = z.object({
  email: z.email('Enter a valid email address.').max(254, 'At most 254 characters.'),
  password,
  role: roleSchema,
});
export type CreateUserValues = z.infer<typeof createUserSchema>;

export const editUserSchema = z.object({
  role: roleSchema,
  is_active: z.boolean(),
  /** Blank leaves the password alone. */
  password: z.union([z.literal(''), password]),
});
export type EditUserValues = z.infer<typeof editUserSchema>;

export function toUserPatch(v: EditUserValues, user: UserItem): UpdateUserBody {
  const body: UpdateUserBody = {};
  if (v.role !== user.role) body.role = v.role;
  if (v.is_active !== user.is_active) body.is_active = v.is_active;
  if (v.password !== '') body.password = v.password;
  return body;
}

const deviceName = z.string().trim().min(1, 'Enter a name.').max(80, 'At most 80 characters.');

export const createDeviceSchema = z.object({ name: deviceName, scope: scopeSchema });
export type CreateDeviceValues = z.infer<typeof createDeviceSchema>;

export const editDeviceSchema = z.object({ name: deviceName, is_active: z.boolean() });
export type EditDeviceValues = z.infer<typeof editDeviceSchema>;

export function toDevicePatch(v: EditDeviceValues, device: DeviceItem): UpdateDeviceBody {
  const body: UpdateDeviceBody = {};
  const name = v.name.trim();
  if (name !== device.name) body.name = name;
  if (v.is_active !== device.is_active) body.is_active = v.is_active;
  return body;
}
