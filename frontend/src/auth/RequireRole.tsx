import { Navigate, Outlet } from 'react-router';
import type { Role } from '@/api/schemas';
import { hasRole } from './roles';
import { useAuth } from './useAuth';

/** Route guard: anyone below `minimum` is sent to the console. (The server refuses them too; this only avoids a dead page.) */
export function RequireRole({ minimum }: { minimum: Role }) {
  const { user } = useAuth();
  if (!hasRole(user, minimum)) return <Navigate to="/" replace />;
  return <Outlet />;
}
