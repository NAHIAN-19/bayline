# 09. Frontend low-level design (Next.js operator console)

Follow `docs/rules/frontend-rules.md` (as amended by `overrides.md`). A responsive web app, not a mobile app.

## Stack (approved dependencies; nothing else without asking)
Next.js (App Router) + TypeScript (strict) + Tailwind CSS + shadcn/ui primitives (Radix Dialog/Select/Tabs, copied in, only
what is used) + `@tanstack/react-query` (server state) + `zod` (parse every API response at the boundary) +
`react-hook-form` with `@hookform/resolvers` (forms) + `lucide-react` + `sonner` (toasts). Tests: `vitest`, `@testing-library/react`.
No Redux/Zustand: server state lives in React Query, UI state stays local. The console is a client-rendered route behind login; SSR adds nothing here.

## Structure
```
frontend/
  app/
    layout.tsx  globals.css
    login/page.tsx
    page.tsx                         # the console (client component shell, skeleton first)
    session/login|refresh|logout/route.ts   # BFF-lite: sets/clears the HttpOnly refresh cookie, proxies to the backend
  components/
    console/  IntersectionView  SignalLight  QueuePanel  ModeBadge  ControllerStatus  AlertList
              ControlPanel  StressTestButton  AuditTable  AuditFilters  JunctionSwitcher  CreateJunctionDialog
    ui/       (shadcn primitives actually used)
    ErrorBanner  Skeletons
  lib/
    api.ts            # fetch wrapper: base URL, bearer, refresh-once-on-401, error mapping to {code,message}
    schemas.ts        # zod schemas = the contract from docs/06
    stream.ts         # useJunctionStream hook (WS + polling fallback)
    queries.ts        # React Query hooks (junction, junctions, history, commands)
  tests/
```
Keep it minimal: do not create a component or helper until a second use or a clear responsibility split exists.

## Data flow and realtime (ADR-006)
- `useJunctionStream(id)`: gets a ticket (`/api/auth/ws-ticket`), opens `wss://.../ws/junctions/{id}/?ticket=`. On `snapshot` it
  writes into the React Query cache for `["junction", id]` ONLY if `version` is greater than the cached one. On `audit` it prepends to the
  first history page when filters match. On close: reconnect with exponential backoff + jitter (cap 15 s), and poll `GET /api/junctions/{id}`
  every 2 s while disconnected. Show a "Live / Reconnecting / Polling" badge. Always refetch once on reconnect.
- Renders are coalesced to one update per animation frame. Derive values (e.g. "mismatch") from the snapshot instead of storing them.

## Screens and requirements (maps to the assessment)
1. **Live intersection and telemetry view**: `IntersectionView` (SVG) draws the approaches from `config.phase_groups`
   (not hardcoded to 4); each approach shows `desired` vs `actual` signal side by side, queue count and oldest wait; badges for mode
   (AUTOMATIC/MANUAL/EMERGENCY/DEGRADED/FAIL_SAFE), controller status, phase countdown (from `next_wakeup_at` and `server_time`), and an `AlertList`
   (mismatch, ack overdue, offline, degraded, fail-safe).
2. **Control and simulation panel**: arrive/clear vehicle by direction and type (generates unique `event_id` and increasing per-vehicle
   `sequence_no`), EMERGENCY arrival, manual green request (direction + ttl), return to automatic, controller ACK/NACK/OFFLINE/Delayed-ACK
   (delayed = wait `ack_timeout + 1 s` client-side, then send) and an ACK with divergent `reported_signals`. **Concurrent Stress Test** button:
   fires 5 requests at once with `Promise.all`: TRUCK arrival, EMERGENCY arrival, MANUAL_GREEN_REQUEST, FORKLIFT arrival, and a DUPLICATE of the
   first event. It then shows a small results table (HTTP status, `outcome`/`code` per request) so evaluators can see idempotency and arbitration.
3. **Audit and event history**: `AuditTable` with filters (event type multi-select, direction, mode, date range), keyset "Load more", live
   append from the stream. Filtering is server-side through the query string.
4. **Junction management and errors**: `JunctionSwitcher`; `CreateJunctionDialog` (code, name, groups/directions editor with the same validation
   rules as the API, timings, controller mode). Loading skeletons everywhere; buttons disabled with a visible reason during transitions or while
   a request is in flight (pending chip until the stream confirms); `ErrorBanner` for backend offline (network error), 401 (re-login), 409 with
   the error code explained in plain words, 429/503 with retry-after.

## UX, accessibility, motion
Mobile-first responsive grid; consistent spacing scale; clear hierarchy (intersection is the hero, panels secondary). Signals never rely on color
alone (text label + shape). Keyboard operable; visible focus; `aria-live="polite"` region announces mode and phase changes; semantic buttons/forms/labels.
Motion: only `transform`/`opacity`, <= 200 ms, respects `prefers-reduced-motion`. No layout-triggering animation.

## Security (frontend)
Access token in memory only; refresh in HttpOnly cookie via `/session/*`. No secrets in client code (only `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL`).
Never `dangerouslySetInnerHTML`. CSP and security headers in `next.config`. Validate forms with zod; the server remains the authority.

## Tests
Unit: version guard (older snapshot ignored), stream reconnect/backoff and polling fallback, `api.ts` refresh-once, zod schema parsing of the sample snapshot.
Component: ControlPanel disables buttons while pending; ErrorBanner variants.
