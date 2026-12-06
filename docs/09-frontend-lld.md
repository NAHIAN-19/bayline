# 09. Frontend low-level design (Vite + React operator console)

Follow `docs/rules/frontend-rules.md` (as amended by `overrides.md`). A responsive web app, not a mobile app. ADR-016 records why this
is a Vite single-page app with React Router and not Next.js: the console is a client-rendered tool behind a login, so server rendering adds nothing.

## Stack (approved dependencies; nothing else without asking)
Runtime: React 19, React Router, `@tanstack/react-query` (server state), `zod` (every API response is parsed at the boundary),
`react-hook-form` with `@hookform/resolvers`, Tailwind CSS 4, Radix Dialog and Tabs, `lucide-react`, `sonner`.
Build and test tooling (not shipped to users): Vite, TypeScript (strict, pinned to 6.0.x because typescript-eslint does not support 7 yet),
ESLint with the strict `react-hooks` rules, Vitest with jsdom, `@testing-library/react`.
All versions are pinned exactly in `package.json`. No Redux or Zustand: server state lives in React Query, UI state stays local.
Node: 22.22 or newer, or 24 (the toolchain's own engine ranges); developed on 24.

## Structure
```
frontend/src/
  api/         client.ts (fetch wrapper)  session.ts (token in memory)  errors.ts  schemas.ts (zod = docs/06)
               endpoints.ts (one function per endpoint)  connectivity.ts (backend reachability store)
  auth/        AuthProvider (silent refresh on load)  RequireAuth  RequireRole (route guard)  LoginPage  roles.ts
  realtime/    JunctionStream.ts (framework-free socket class)  useJunctionStream.ts (hook)
               snapshotStore.ts (pure version reducer, countdown helper)
  features/
    dashboard/   IntersectionView (SVG)  SignalLight  SignalsTable (desired vs actual)  StatusPanel  QueuePanel
                 AlertsPanel  LiveAnnouncer (aria-live)  StreamBadge
    control/     ControlPanel (manual green, return to automatic)  QueueHoldControl (pause ghost expiry, OPERATOR)
    simulation/  TelemetrySim  ControllerSim (ACK, NACK, OFFLINE, delayed, divergent)  StressTest
    audit/       filters, keyset pagination, live prepend with dedupe
    junctions/   JunctionSwitcher (stores only the id; debounced server-side search, mode, status and sort)  CreateJunctionDialog (ADMIN)
                 JunctionSettingsDialog (ADMIN: name, controller mode, timings incl. presence limit)
    account/     AccountPage (any role): signed-in devices with revoke, change password, sign out everywhere
    admin/       AdminPage (ADMIN only): users (create, role, active, password reset) and device keys (key shown once)
  components/  AppShell  ErrorBanner  ErrorBoundary  ui/ (small Radix-based primitives)
  lib/         errors.ts (code to plain English)  retry.ts (same-key retry)  useGuardedMutation.ts  topology.ts  time.ts
```
The Audit log is a tab on the dashboard so that it shares the single WebSocket; `/history` redirects to `/?tab=audit`.

## Data flow and realtime (ADR-006)
- `JunctionStream` gets a ticket (`POST /api/auth/ws-ticket`) and opens `/ws/junctions/{id}/?ticket=`. A `snapshot` frame replaces the cached
  snapshot only if its `version` is greater (the pure reducer in `snapshotStore.ts`). An `audit` frame is prepended to the history list if it
  matches the filters, de-duplicated by id. `heartbeat` frames feed a 35 s dead-stream watchdog.
- On close: reconnect with exponential backoff and jitter (cap 15 s) and poll `GET /api/junctions/{id}` every 2 s while disconnected.
  One refetch on reconnect. Close codes 4401 (bad ticket: fetch one fresh ticket, once), 4404 and 4429 are handled explicitly.
  A badge shows Live, Reconnecting or Polling.
- The phase countdown is computed from the server's `next_wakeup_at` and `server_time`, never from the browser clock (tested under a deliberately wrong clock).
- Not implemented: coalescing renders to one per animation frame. Snapshots arrive infrequently, so it was left out (YAGNI).

## Screens and requirements (maps to the assessment)
1. **Live intersection and telemetry view**: SVG drawn from `config.phase_groups` (any number of groups and arms, interleaved round-robin
   around the circle). Each direction shows desired and actual signal, queue count and oldest wait. Badges for mode, controller status and
   countdown; alerts for mismatch, ack overdue, offline, degraded and FAIL_SAFE (with a full-width banner). A text table sits beside the SVG.
2. **Control and simulation panel**: arrive and clear a vehicle (unique `event_id`, increasing `sequence_no`), EMERGENCY arrival, manual green
   request with ttl, return to automatic, controller ACK, NACK, OFFLINE, delayed ACK and divergent `reported_signals`. The **Concurrent Stress
   Test** fires 5 requests at once (TRUCK arrival, EMERGENCY arrival, MANUAL_GREEN_REQUEST, FORKLIFT arrival and a DUPLICATE of the first) and
   shows a table of HTTP status and outcome per request.
3. **Audit and event history**: server-side filters (event type, direction, mode, actor, search, date range), newest or oldest first, keyset "Load more", live prepend (newest-first only: a live item does not belong in an oldest-first page).
4. **Junction management and errors**: `JunctionSwitcher`; `CreateJunctionDialog` (ADMIN only, dynamic groups, server field errors shown on
   the fields). Buttons are disabled with a reason while a request is in flight. `ErrorBanner` for an unreachable backend (network error,
   502, 503, 504; clears on recovery), 401 (single refresh then re-login), 409 with the error code explained in plain words, 429 with a
   Retry-After countdown. A retry of a command reuses the same `Idempotency-Key`. The request id is shown only for unexpected errors,
   and unknown error shapes are never echoed to the user.

## UX, accessibility, motion
Responsive layout, the intersection is the hero. Signals never rely on colour alone (colour, shape and letter). Keyboard operable, visible
focus, labelled controls, an `aria-live="polite"` region announces mode and phase changes. `prefers-reduced-motion` is respected.

## Security (frontend)
- The access token lives in module memory only (`api/session.ts`). The refresh token is an HttpOnly, SameSite=Strict cookie scoped to `/api/auth`,
  set by the backend. On load, `AuthProvider` does one silent refresh (single-flight, so React StrictMode cannot burn the single-use token).
  Concurrent 401s share one refresh.
- The only thing in `localStorage` is the selected junction id.
- No secrets in client code: only `VITE_API_URL` and `VITE_WS_URL`, both optional. Never `dangerouslySetInnerHTML`.
- API origin: Vite's dev proxy in development; in production the console calls the API directly (`VITE_API_URL=https://bayline-api.norela.dev`, `VITE_WS_URL=wss://bayline-api.norela.dev`, ADR-022). The two names are same-site, so the `SameSite=Strict`
  refresh cookie still works (refresh and logout send `credentials: 'include'`, `X-Requested-With`, and the browser adds `Origin`, which the backend checks). The WebSocket ticket travels in the query string.
- Forms validate with zod; the server remains the authority.

## Tests (Vitest, 243 tests in 24 files)
API client (envelope, error mapping, 401 then refresh then retry, three concurrent 401s cause one refresh, refresh failure clears the session,
network error, Retry-After). Snapshot reducer and countdown. Stream hook with a fake WebSocket and fake timers (reconnect, backoff, polling
fallback, version guard, 4401/4404/4429, unmount cleanup). Three-group intersection and arm geometry. Control panel (same-key retry, 409 messages,
in-flight disabling, 429 cooldown, role gating). Error banner. Login, session restore, create-junction schema and dialog, audit pagination and
filters, the simulation components, the stress scenario. The newer screens: strict schemas for the new fields and unknown enum values, queue-hold control, junction settings, junction search, the account and admin pages (role gating, one-time key, self-edit refusal), session-ended handling (no refresh loop) and fractional Retry-After.

## Known limits
The console has been checked by tests, lint, type checking and a build, and its response and WebSocket contracts were verified against
the running backend. It has not been inspected visually in a browser: SVG label overlap at 8 or more arms is checked for geometry only.
