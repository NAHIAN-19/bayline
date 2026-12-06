# 05. Data model (PostgreSQL)

Conventions: `timestamptz` everywhere (UTC). Enums are `TextChoices` plus a `CheckConstraint` on columns where the value set
matters for safety. Prefer DB guarantees (Unique/Check/partial) over Python-only checks. Use `db_default` for server defaults.
`BaseModel` adds `created_at`, `updated_at`. Money/PII: none stored (see `07-security.md`).

## accounts
**User** (custom, `AbstractBaseUser` + `PermissionsMixin`-free): `id` bigint PK, `email` (citext-like: lowercased on save,
UNIQUE on `Lower(email)`), `password` (Argon2id), `role` (`VIEWER|OPERATOR|ADMIN`, CHECK), `is_active`, `token_version` UUID (the kill switch: every token carries the value it was issued with, and a mismatch ends the sign-in; rotated by password change, sign-out-everywhere and any admin change to role, status or password), timestamps.
**UserSession** (one sign-in on one device): `id` UUID PK (carried by both tokens as `sid`), `user` FK (CASCADE), `user_agent` (<= 200), `created_at`, `last_seen_at` (moves on refresh). Index `(user, last_seen_at DESC)`. Deleting a row signs that device out on its next request (ADR-007).
**DeviceKey**: `id`, `name`, `scope` (`TELEMETRY|CONTROLLER`, CHECK), `key_prefix` (8 chars, UNIQUE), `key_hash` (sha256 hex of the
secret part, UNIQUE), `is_active`, timestamps. No `last_used_at` writes on the hot path.
SimpleJWT blacklist tables (`token_blacklist`) hold outstanding/blacklisted refresh tokens.

## junctions
**Junction** (identity + configuration, rarely changes): `id` UUID PK, `code` (UNIQUE, `[A-Z0-9]{1,8}`), `name` (<= 80),
`phase_groups` JSONB (ordered list of `{name, directions[]}`, validated), timings: `yellow_seconds` (CHECK >= 5),
`all_red_seconds` (CHECK >= 2), `min_green_seconds`, `max_green_seconds`, `ack_timeout_seconds`,
`starvation_threshold_seconds`, `max_wait_seconds`, `manual_ttl_default_seconds`, `emergency_timeout_seconds`,
`max_degraded_retries` (default 2), `degraded_cooldown_seconds` (default 10), `recall_seconds` (default 120, 0 = off), `presence_max_seconds` (default 1800; 0 = never expire waiting vehicles, else 60-86400, CHECK `junction_presence_range`; ADR-017), `ack_latency_ms` (default 300; only used by the
simulated AUTO controller) (CHECKs for sane ranges, `max_green > min_green`), `controller_mode` (`AUTO|MANUAL`), `status` (`ACTIVE|OUT_OF_SERVICE|RETIRED`, CHECK; ADR-020), `status_reason` (<= 200; null exactly while ACTIVE, CHECK `junction_status_reason_matches`), `status_changed_at`, timestamps. (The old `is_active` flag is gone: it had no way to be set.)
**JunctionState** (1:1 with Junction, PK = `junction_id`; THE LOCK TARGET): `mode`, `phase`, `active_group` (nullable),
`target_group` (nullable), `desired_signals` JSONB, `actual_signals` JSONB, `controller_status`, `phase_started_at`,
`next_wakeup_at` (nullable), `manual_group`, `manual_expires_at`, `emergency_group`, `emergency_started_at`,
`degraded_retries`, `degraded_reason`, `queue_hold_until` (nullable; while in the future ghost-vehicle expiry is paused, set by the operator hold), `mode_since` (when the current mode was entered; alerts report this, because `updated_at` moves on every sensor event), `version` bigint (increment per state change), `updated_at`.
Constraints: CHECK mode in (...); CHECK phase in (...); CHECK `phase = 'ALL_RED' OR active_group IS NOT NULL`.
Index: partial `(next_wakeup_at) WHERE next_wakeup_at IS NOT NULL` (ticker lookup stays cheap at any junction count).
**ControllerCommand** (outbox): `id` bigint PK, `junction` FK, `kind` (`SET_SIGNALS`), `desired_signals` JSONB, `desired_phase`,
`desired_group`, `status` (`PENDING|ACKED|NACKED|TIMED_OUT|SUPERSEDED`), `issued_at`, `ack_deadline`, `resolved_at`,
`state_version`. Constraints: partial UNIQUE `(junction) WHERE status='PENDING'` (at most one in-flight command per junction).
Index: `(junction, id DESC)`.
**OperatorCommand**: `id` bigint PK, `junction` FK, `user` FK, `type`, `payload` JSONB, `idempotency_key` (nullable, <= 64),
`outcome` (`ACCEPTED|NOOP|REJECTED`), `reject_code` (nullable), `created_at`. Constraint: UNIQUE `(user, idempotency_key)` WHERE key IS NOT NULL.

## telemetry
**VehicleTrack**: `id` bigint PK, `junction` FK, `vehicle_id` (<= 64), `direction` (<= 8), `vehicle_type` (CHECK 4 values),
`present` bool, `last_seq` bigint (CHECK >= 0), `arrived_at` (nullable; the server `received_at` of the current presence),
`updated_at`. Constraint: UNIQUE `(junction, vehicle_id)`. Index: partial `(junction, direction) WHERE present` (queue
counts/oldest wait are index-driven). Stale tracks (not present for N days) can be pruned later (README "next steps").
Queue counts are DERIVED from this table (single source of truth); there is no counter table.

## audit
**AuditLog** (`ImmutableModel`): `id` bigint PK identity, `junction` FK, `occurred_at` (`db_default=now()`), `event_type` (<= 40),
`direction` (nullable), `mode` (nullable, the mode AFTER the event), `actor_type` (`SYSTEM|OPERATOR|DEVICE`), `actor_id`
(nullable), `correlation_id` UUID (request id), `dedupe_key` (nullable, <= 64), `state_version` bigint, `payload` JSONB (small, bounded).
Constraints: partial UNIQUE `(dedupe_key) WHERE dedupe_key IS NOT NULL` (global event_id uniqueness; first line of defence against replays).
Immutability: model blocks update/delete AND a migration `RunSQL` adds a trigger `BEFORE UPDATE OR DELETE` raising an exception.
Indexes (all serve keyset pagination `id DESC`): `(junction, id DESC)`; `(junction, event_type, id DESC)`;
partial `(junction, direction, id DESC) WHERE direction IS NOT NULL`; `(junction, mode, id DESC) WHERE mode IS NOT NULL`.
Do not add speculative indexes. Each index above maps to a documented filter.

**AdminAuditEntry** (`ImmutableModel`, ADR-021): `id` bigint PK identity, `occurred_at` (`db_default=now()`), `actor` FK to User (PROTECT; null = done by the system, for example `createsuperuser`), `action` (CHECK, `USER_CREATED|USER_UPDATED|USER_SIGNED_OUT|DEVICE_CREATED|DEVICE_UPDATED|DEVICE_KEY_ROTATED|JUNCTION_CREATED|JUNCTION_UPDATED|JUNCTION_STATUS_CHANGED|JUNCTION_RETIRED`),
`target_type` (CHECK `USER|DEVICE|JUNCTION`), `target_id` (<= 64), `target_label` (<= 120: the email, device name or junction code AT THE TIME), `detail` JSONB (`{"changes": {field: {"from", "to"}}}`; never a password or a key: a password reset is the word `reset`),
`correlation_id` UUID (nullable; the request id when it is a UUID). Indexes `(action, id DESC)`, `(target_type, id DESC)`, `(actor, id DESC)`. A Postgres trigger rejects UPDATE and DELETE, as for `AuditLog`. Written in the same transaction as the change it records.

## Query patterns (all must be index-supported)
| Use | Query shape | Index |
|---|---|---|
| lock junction | `SELECT ... FROM junction_state WHERE junction_id=%s FOR NO KEY UPDATE` | PK |
| due junctions | `WHERE next_wakeup_at <= now() ... FOR UPDATE SKIP LOCKED` | partial on `next_wakeup_at` |
| queue summary | `GROUP BY direction, vehicle_type` with `COUNT`, `MIN(arrived_at)` on `present` tracks of one junction | partial `(junction, direction) WHERE present` |
| history page | `WHERE junction_id=%s [AND event_type IN ..] [AND direction=..] [AND mode=..] AND id < %s ORDER BY id DESC LIMIT n` | the audit indexes |
| duplicate check | `WHERE dedupe_key = %s` | partial unique |
| pending command | `WHERE junction_id=%s AND status='PENDING'` | partial unique |

## Scale notes (documented, not built)
Low volume: everything above is enough. High volume: the audit table grows fastest. Next steps: monthly declarative
partitioning on `occurred_at` plus BRIN, retention job, archive. Per-junction serialization caps one junction's write
rate (hundreds/s); junctions scale horizontally because locks are per junction.

## Migrations
Initial migrations per app. The audit trigger and the partial indexes go in explicit migrations (`RunSQL`/`models.Index(condition=...)`).
`seed_demo` command creates the demo users, device keys (printed once), and Junction A with the default 4-way NS/EW groups.
