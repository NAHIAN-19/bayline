import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router';

export function testQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

export function renderWithProviders(ui: ReactElement, route = '/') {
  const client = testQueryClient();
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
      </QueryClientProvider>,
    ),
  };
}

export function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });
}

export const ok = (data: unknown, status = 200, headers: Record<string, string> = {}) =>
  jsonResponse(status, { success: true, message: 'ok', data }, headers);

export const fail = (status: number, code: string, extra: { fields?: unknown; extra?: Record<string, unknown>; headers?: Record<string, string> } = {}) =>
  jsonResponse(
    status,
    { success: false, message: `server says ${code}`, error: { code, fields: extra.fields ?? {}, extra: extra.extra ?? {} } },
    { 'X-Request-ID': 'req-123', ...extra.headers },
  );

export const TOKEN_DATA = (access: string) => ({ access, expires_in: 600, user: { id: 1, email: 'op@example.com', role: 'OPERATOR' } });
