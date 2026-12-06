import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router';
import { LoginPage } from '@/auth/LoginPage';
import { RequireAuth } from '@/auth/RequireAuth';
import { RequireRole } from '@/auth/RequireRole';
import { AppShell } from '@/components/AppShell';
import { Skeleton } from '@/components/ui/skeleton';
import { DashboardPage } from '@/features/dashboard/DashboardPage';

// Rarely-first-used pages are split out of the main bundle.
const AccountPage = lazy(() => import('@/features/account/AccountPage').then((m) => ({ default: m.AccountPage })));
const AdminPage = lazy(() => import('@/features/admin/AdminPage').then((m) => ({ default: m.AdminPage })));

const fallback = <Skeleton className="h-64 w-full" />;

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireAuth />}>
        <Route element={<AppShell />}>
          <Route index element={<DashboardPage />} />
          <Route path="history" element={<Navigate to="/?tab=audit" replace />} />
          <Route path="account" element={<Suspense fallback={fallback}><AccountPage /></Suspense>} />
          <Route element={<RequireRole minimum="ADMIN" />}>
            <Route path="admin" element={<Suspense fallback={fallback}><AdminPage /></Suspense>} />
          </Route>
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
