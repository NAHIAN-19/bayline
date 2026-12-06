# 08. Performance, concurrency, memory

"Fast" here means: minimal queries, no wasted work on hot paths, bounded resources, and correctness under contention.
Do not micro-optimize before measuring; do respect the budgets below.

## Concurrency model
- Safety needs serialization per junction: every mutation holds the junction's row lock (ADR-003). Different junctions run in parallel.
- Lock hygiene: one lock per transaction (no deadlocks), keep the critical section short (no network calls or sleeps inside
  the lock; controller dispatch and WS broadcast happen in `on_commit`), `lock_timeout=2s`, `statement_timeout=5s`.
- The ticker uses `FOR UPDATE SKIP LOCKED`, so it never blocks on a busy junction and several processes can run it safely.

## GIL, threads, memory
- The workload is I/O bound (DB round trips). The GIL is released during DB I/O, so threaded sync views are fine on one process.
  CPU-bound pieces are tiny or in C extensions: orjson, brotli/zstd/zlib, argon2-cffi (login only, throttled), psycopg.
  Scoring is O(groups x directions). Do not use free-threaded Python; do not add multiprocessing.
- Django's ASGI handler runs sync views in a bounded thread pool. Cap it with `ASGI_THREADS` (default 8 on the free tier).
- DB pool (psycopg 3, Django `OPTIONS["pool"]`): `min_size=1`, `max_size=8` (leaves room for the ticker's long-lived connection
  and free-tier connection limits). Do not combine the pool with `CONN_MAX_AGE`. Use a direct (non-pgbouncer) connection string
  because the `statement_timeout`/`lock_timeout` startup options are not accepted by every pooler.
- Memory ceiling (512 MB): no unbounded in-process collections; request body <= 16 KB; history pages <= 200 rows and use `.values()`
  with no model instances; no `list(queryset)` of unbounded sets; WS: <= 5 connections per user, messages <= 16 KB, channel layer
  `capacity` small (about 20) and `expiry` short, so a slow client loses messages and then resyncs from the next snapshot; catch `ChannelFull`.
- uvicorn: `--workers 1 --limit-concurrency 100 --timeout-keep-alive 30 --ws-max-size 16384 --ws-per-message-deflate false`
  (verify each flag against the installed version).
- The ticker holds one DB connection permanently and sleeps adaptively (about 250 ms when something is due soon, up to 2 s when no
  deadlines exist), so it costs almost nothing when idle.

## Query budgets (enforced by `app/junctions/tests/test_query_budgets.py`; JWT auth costs 0 queries)
Counted on committed rows, excluding the `BEGIN`/`COMMIT` bookkeeping statements. "Measured" is what the code does today; the
test asserts the budget, so a regression fails the build. Separate tests prove the counts do **not** grow with the data (no N+1).

| Endpoint | Budget | Measured | Where the queries go |
|---|---|---|---|
| `POST /api/telemetry/events` | 7 | 7 | lock + junction config (1, one join), duplicate check (1), existing track (1), track insert/update (1), queue summary (1), state update (1), audit insert (1). The engine needs the previous track to judge staleness, so this is a read plus a write, not a single upsert (the first draft of this table said 6). |
| `POST /api/telemetry/events` (duplicate) | 3 | 2 | lock, duplicate check; nothing is written |
| `GET /api/junctions/{id}` | 3 | 2 | junction + state (one join), queue summary. The pending command lives on the state row, so it costs nothing. The lazy tick adds queries only when a deadline is overdue |
| `GET /api/junctions` | 2 | 1 | one join, capped at 100 rows |
| `GET /api/junctions/{id}/history` | 2 | 2 | junction existence (404) + one keyset page, `.values()`, no relations |
| `POST .../commands` | 7 | 7 | lock, queue summary, outbox insert, state update, audit insert, operator-command insert + response update |
| `POST /api/controller/ack` | 6 | 6 | lock, command ownership check (IDOR guard), queue summary, command resolve, state update, audit insert |
| `POST /api/auth/login` | 3 + hash | see test | user lookup, last_login, refresh bookkeeping |

## Database performance
Indexes and constraints are specified in `05-data-model.md` and each maps to a query. Partial indexes keep hot sets small
(`present` tracks, `PENDING` commands, due wakeups). Keyset pagination only. No `COUNT(*)` over the audit log. `select_related` for
junction+state; `.only()/.values()` for lists. No N+1 anywhere: tests assert it.

## Serialization and compression (ADR-009)
- `ORJSONRenderer` for all responses; input via `JSONParser` only. Output serializers return plain dicts for hot reads (selectors return dicts).
- Compression is negotiated per request through `Accept-Encoding` (there is no connection-level handshake in HTTP; only WebSocket
  has one, and we disable per-message deflate). Preference zstd > br > gzip, honoring the client's q-values, via a maintained middleware
  library. Settings: br quality 4, zstd level 3, gzip level 5, minimum size 512 B, compressible JSON types only, skip when
  `Content-Encoding` is already present. Higher levels burn the free tier's 0.1 CPU for no real gain on small JSON.
- After deploying, check what actually reaches the browser: `curl -s -D - -o /dev/null -H "Accept-Encoding: br" <url>/api/junctions`.
  If the hosting proxy already compresses, remove the middleware. The Next.js frontend assets are compressed by Vercel automatically.
- Zstd needs library support for the installed Python; if it is not available without extra heavy dependencies, ship br + gzip and note it.

## Caching
None in v1 (YAGNI): hot reads are 1-3 indexed queries. Throttle counters and nothing else use Django's local-memory cache.
A shared cache is only introduced with a measured need and a new ADR (that is when Redis would enter, not before).

## Realtime efficiency
One WS group per junction; broadcast one snapshot per commit; the client coalesces renders (at most one React update per animation frame)
and ignores stale `version`s. Do not send per-direction deltas; the snapshot is small.

## Measurement
Provide a small load script (k6 or a Python `httpx` script, whichever has fewer dependencies) in `backend/scripts/` hitting telemetry with N concurrent
clients across 2 junctions; record p50/p95 and the lock-wait behavior in the README. Report real numbers, not claims.
