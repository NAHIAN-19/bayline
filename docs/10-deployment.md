# 10. Deployment

Topology (ADR-013): Vercel (Next.js) -> Render free web service (Django ASGI + WebSockets + ticker) -> Postgres.
cron-job.org pings the backend to keep it awake. Verified free-tier facts (Render docs, Dec 2026): free web services
spin down after 15 min without inbound traffic (WebSocket messages on existing connections count as traffic) and take about
a minute to wake; 750 free instance hours per workspace per month; free Postgres expires 30 days after creation (14-day grace);
background workers are not free; ephemeral filesystem. Re-check the Render docs before relying on this.

## Backend on Render (Web Service, Free)
- Runtime: Python (`PYTHON_VERSION` env, 3.13.x). Root directory `backend`.
- Build: `pip install -r requirements/prod.txt && python manage.py migrate --noinput`
- Start: `uvicorn backend.asgi:application --host 0.0.0.0 --port $PORT --workers 1 --limit-concurrency 100 --timeout-keep-alive 30 --ws-max-size 16384 --ws-per-message-deflate false`
- Health check path: `/api/health`
- Run `python manage.py seed_demo` once (Render shell, or a one-off job if available) to create demo users/keys/Junction A; keys are printed once.

## Environment variables (names are final; values never committed)
| Variable | Purpose |
|---|---|
| `DJANGO_ENV` | `dev` or `prod` |
| `DJANGO_SECRET_KEY` | Django secret |
| `JWT_SIGNING_KEY` | separate JWT signing secret |
| `DATABASE_URL` | Postgres URL (you create the DB named `bayline`) |
| `ALLOWED_HOSTS` | backend hostname(s) |
| `CORS_ALLOWED_ORIGINS` | exact Vercel origin(s), also used for the WS Origin check |
| `RUN_TICKER` | `1` on the web process, `0` in tests |
| `ASGI_THREADS` | thread pool cap (default 8) |
| `DB_POOL_MAX` | psycopg pool max (default 8) |
| `LOG_LEVEL` | default `INFO` |
| `DEMO_ADMIN_PASSWORD`, `DEMO_OPERATOR_PASSWORD`, `DEMO_VIEWER_PASSWORD` | used only by `seed_demo` |
Frontend (Vercel): `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL` (`wss://...`), `BACKEND_INTERNAL_URL` (server-side, for `/session/*` handlers).

## Database
Local: Postgres database `bayline`. You create it and supply `DATABASE_URL` when Claude Code asks. Required in dev too (row locks).
Prod: Render free Postgres is fine for a week; use Neon/Supabase free Postgres if reviewers might look after 30 days. Use a direct connection
string (not a transaction pooler). Never run SQLite anywhere (ephemeral disk, no row locks).

## Frontend on Vercel
Project root `frontend`, framework Next.js, set the three env vars. Vercel serves the assets with brotli/gzip automatically.

## Keep-alive (cron-job.org)
GET `https://<backend>/api/health` every 10 minutes (no auth, no DB). Wake the service manually before submitting and before any live demo.
A cold start runs crash recovery (ADR-004 / `04-domain-engine.md`), so the demo junction briefly shows DEGRADED -> recovers. Mention it in the README.

## Post-deploy checks
`curl -i https://<backend>/api/health` ok; login works from the Vercel app; a WebSocket connects and shows "Live"; stress test button returns
the expected statuses; `curl -H "Accept-Encoding: br" -I` shows what compression reaches the client; `/api/docs/` loads; CORS rejects a foreign origin.
