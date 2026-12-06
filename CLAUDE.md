# Bayline: project memory for Claude Code

Read this file first in EVERY session. It is short on purpose. The details live in `docs/`.

## What this is
Bayline is an internal Factory Logistics & Bay Interlock System: a safety-critical, event-driven backend plus an
operator console. It decides which corridor direction gets a GREEN at a factory junction, without ever allowing
conflicting greens, and tracks what the (simulated) signal controller *actually* did. It must work for any junction,
not just "Junction A". Plain-English explanation: `docs/00-overview.md`.

Built for the CSI Smart Tech Full-Stack Developer Intern assessment. Requirements PDF: `docs/assessment/`.

## Source-of-truth order (when two documents disagree, the higher one wins)
1. `docs/assessment/Factory_Traffic_Bay_Interlock_Assessment.pdf` (requirements)
2. `docs/02-adr.md` (decisions; numbered ADR-xxx)
3. `docs/00` to `docs/11` specs (design)
4. `docs/rules/*.md` (code-style rules), as amended by `docs/rules/overrides.md`

If something is not specified anywhere: ASK the user. Do not invent policy, endpoints, fields or dependencies.
If you believe a doc is wrong: say so, propose an ADR change, wait for approval. Never silently deviate.

## Hard rules (never violate)
1. Layering (HackSoft django-styleguide): views/APIs are thin; services hold business logic and ALL writes; selectors
   do read-only queries; `app/junctions/domain/` is a pure-Python core (no Django, DRF, Channels, DB, clock, random).
2. The engine receives `now` as an argument. It never reads the clock.
3. Clients send intents (commands/telemetry). Only the engine produces signal states. Nothing writes a raw signal state.
4. Every junction mutation runs in `transaction.atomic()` holding `select_for_update(no_key=True)` on that junction's
   `JunctionState` row (ADR-003). One lock per transaction, so there are no deadlocks.
5. No `sleep()` in request paths. Timers are persisted deadlines advanced by the in-process ticker (ADR-004).
6. NO Celery, Celery beat, Redis, or channels-redis in v1. Do NOT copy `celery.py` from clubverse (ADR-004).
7. Nothing hardcodes Junction A or the directions N/S/E/W. Topology comes from `Junction.phase_groups`.
8. Every endpoint declares: authentication, role permission, strict input serializer, output serializer, throttle scope.
9. Database constraints first (Unique/Check/partial indexes). Python validation is the second line of defence.
10. No dependency outside the approved list in `docs/03-backend-lld.md` and `docs/09-frontend-lld.md`.
11. No N+1: hot endpoints have `assertNumQueries` tests. Query budgets are in `docs/08-performance.md`.
12. Every safety invariant has at least one test. Domain tests need no database.
13. Secrets never enter git. Only `.env.example` is committed.
14. Do not edit `docs/02-adr.md` or `docs/rules/*` without telling the user what you changed and why.

## Repo layout
```
bayline/
  CLAUDE.md
  README.md              final deliverable, written last (outline in docs/11)
  docs/                  this documentation pack
  backend/               Django project root (manage.py, requirements/, pytest.ini)
    backend/             config package: asgi.py wsgi.py urls.py settings/ (split files, like clubverse)
    app/                 Django apps: shared, accounts, junctions, telemetry, audit
  frontend/              Vite + React operator console
  api/                   openapi.yaml (import into Postman or Bruno)
```

## Required commands (create them when scaffolding; keep this section accurate)
- Backend dev: `cd backend && uvicorn backend.asgi:application --reload` (not `runserver`; WebSockets and the ticker need ASGI)
- Backend setup (once): `cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements/dev.txt`, then `source .venv/bin/activate`; copy `.env.example` to `backend/.env`
- Backend tests: `cd backend && pytest` (domain tests need no DB: `pytest -m domain`); lint: `ruff check app backend`
- Frontend dev: `cd frontend && npm run dev`; checks: `npm run lint && npm run typecheck && npm test`

## Reference code (read-only)
`~/dev/clubverse/backend/` is the author's good project. Mirror its patterns for: `settings/` split files,
`APIResponse`, the DRF exception handler, and shared base classes. Read them before writing the equivalents.
Copy patterns, not unrelated features.

## Session protocol
- Start: read this file, `docs/STATUS.md`, and the spec for the area you will touch.
- During: follow `docs/03-backend-lld.md` "Adding an endpoint" checklist.
- End: update `docs/STATUS.md` (it feeds README section 5). If a decision changed, tell the user and add an ADR.

## Doc map
| File | Purpose |
|---|---|
| 00-overview.md | what we build, how it works, glossary, scope |
| 01-architecture-hld.md | components, flows, process model |
| 02-adr.md | decision records |
| 03-backend-lld.md | folders, layers, shared components, settings, dependencies |
| 04-domain-engine.md | state machine, invariants, scoring, policies, timers, crash recovery |
| 05-data-model.md | tables, constraints, indexes |
| 06-api-spec.md | endpoints, payloads, errors, limits |
| 07-security.md | auth, threat model, validation rules |
| 08-performance.md | concurrency, GIL/threads/memory, compression, query budgets |
| 09-frontend-lld.md | console structure, state, realtime, UX |
| 10-deployment.md | Render, Vercel, Postgres, env vars |
| 11-delivery-checklist.md | rubric mapping, README outline, submission |
| STATUS.md | live progress tracker and build order |
