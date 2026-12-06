import type { Role, User } from '@/api/schemas';

const RANK: Record<Role, number> = { VIEWER: 0, OPERATOR: 1, ADMIN: 2 };

/** VIEWER < OPERATOR < ADMIN. The server enforces this too; the UI only hides/disables what would be refused. */
export function hasRole(user: User | null, minimum: Role): boolean {
  return user !== null && RANK[user.role] >= RANK[minimum];
}
