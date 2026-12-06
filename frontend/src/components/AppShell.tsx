import { LogOut, TrafficCone } from 'lucide-react';
import { NavLink, Outlet } from 'react-router';
import { hasRole } from '@/auth/roles';
import { useAuth } from '@/auth/useAuth';
import { cn } from '@/lib/cn';
import { Badge } from './ui/badge';
import { Button } from './ui/button';
import { ErrorBanner } from './ErrorBanner';

const linkClass = ({ isActive }: { isActive: boolean }) =>
  cn('rounded-md px-2.5 py-1 text-sm font-medium', isActive ? 'bg-blue-100 text-blue-900' : 'text-slate-700 hover:bg-slate-100');

export function AppShell() {
  const { user, logout } = useAuth();
  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 px-4 py-3">
          <div className="flex items-center gap-2">
            <TrafficCone aria-hidden="true" size={22} className="text-blue-700" />
            <span className="text-lg font-bold tracking-tight">Bayline</span>
            <span className="hidden text-sm text-slate-500 sm:inline">Bay interlock console</span>
          </div>
          <nav aria-label="Main" className="flex items-center gap-1">
            <NavLink to="/" end className={linkClass}>Console</NavLink>
            <NavLink to="/account" className={linkClass}>Account</NavLink>
            {hasRole(user, 'ADMIN') ? <NavLink to="/admin" className={linkClass}>Admin</NavLink> : null}
          </nav>
          <div className="flex items-center gap-2 text-sm">
            <span className="max-w-[12rem] truncate text-slate-700" title={user?.email}>
              {user?.email}
            </span>
            {user ? <Badge tone="blue">{user.role}</Badge> : null}
            <Button size="sm" onClick={() => void logout()} aria-label="Sign out">
              <LogOut aria-hidden="true" size={16} /> Sign out
            </Button>
          </div>
        </div>
      </header>
      <ErrorBanner />
      <main className="mx-auto max-w-7xl px-4 py-4">
        <Outlet />
      </main>
    </div>
  );
}
