import { useAuth } from '@/auth/useAuth';
import { Badge } from '@/components/ui/badge';
import { ChangePasswordCard } from './ChangePasswordCard';
import { SessionsCard } from './SessionsCard';

export function AccountPage() {
  const { user } = useAuth();
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-bold">Account</h1>
        <p className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
          {user?.email} {user ? <Badge tone="blue">{user.role}</Badge> : null}
        </p>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <SessionsCard />
        <ChangePasswordCard />
      </div>
    </div>
  );
}
