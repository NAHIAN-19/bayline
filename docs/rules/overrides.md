# Rule overrides for Bayline

`backend-rules.md` and `frontend-rules.md` are the author's general style rules, copied unchanged from other projects.
They stay authoritative EXCEPT where this file says otherwise. These overrides exist so the general rules cannot pull the
project off its documented design.

1. **Celery and Redis**: `backend-rules.md` lists "celery for background jobs" and "Redis caching" as preferred examples.
   Bayline v1 uses neither (ADR-004, `08-performance.md`). Do not add them. Do not copy `celery.py` from clubverse.
2. **Caching**: rule "Caching must be intentional" applies. Decision: no caching layer in v1.
3. **Extra files**: `frontend-rules.md` says avoid README files, config files and extra documentation. Exceptions that ARE required:
   root `README.md` (assessment deliverable), the `docs/` pack, `.env.example`, and the API collection in `api/`. Everything else stays minimal.
4. **Project-specific tail of `backend-rules.md`** ("API shape (decided 2026-10)", `api-conventions.md`, `reauth_service`):
   these belong to another project. For Bayline, `06-api-spec.md` is the API convention (flat id-based URLs, at most two levels,
   filters in the query string; the assessment fixes `/api/telemetry/events`, `/api/controller/ack`, `/api/junctions...`). There is
   no sensitive account-change flow, so re-authentication is not applicable.
5. **Fourth layer**: the rules define HTTP / services / selectors / middleware. Bayline adds `junctions/domain/` (pure core) and
   `junctions/controller/` (adapter). Dependencies point inward only (see `01-architecture-hld.md`).
6. **"Do not blindly implement" (both files)**: applies to this documentation too. If you find a flaw or conflict in the docs, say so
   and propose the change; do not silently deviate and do not silently comply with something you believe is unsafe.
7. **Conflict order**: assessment PDF > ADRs > specs > rules > these overrides only where explicitly listed above.
