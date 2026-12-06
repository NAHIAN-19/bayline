#!/usr/bin/env python3
"""Concurrent telemetry load + consistency check. Standard library only (nothing to install).

    LOAD_EMAIL=operator@bayline.example LOAD_PASSWORD=... \\
        python scripts/load_telemetry.py --base-url http://localhost:8000 --events 300 --concurrency 20

Credentials come from the environment (never argv, so they stay out of shell history): LOAD_TOKEN (an access JWT) or
LOAD_EMAIL + LOAD_PASSWORD. The script uses the first junction unless --junction-id is given.

It does two things at once and then CHECKS the result, because "fast" is worthless if it is wrong:
  1. sends --events arrivals for distinct vehicles from --concurrency threads, plus --duplicates concurrent copies of one
     event_id, and expects exactly --events + 1 vehicles to be queued afterwards (no lost update, no double count);
  2. clears every vehicle it created, and expects the queues to return to their starting counts.
Exit status is non-zero if any check fails.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from urllib import error, request


def call(base, method, path, body=None, token=None, timeout=15):
    headers = (
        {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
        if token
        else {"Content-Type": "application/json"}
    )
    req = request.Request(base + path, json.dumps(body).encode() if body is not None else None, headers, method=method)
    started = time.perf_counter()
    try:
        with request.urlopen(req, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (error.URLError, TimeoutError, ConnectionError) as exc:
        return 0, {"error": {"code": type(exc).__name__}}, time.perf_counter() - started
    elapsed = time.perf_counter() - started
    try:
        return status, json.loads(raw), elapsed
    except ValueError:
        return status, {}, elapsed


def login(base):
    token = os.environ.get("LOAD_TOKEN")
    if token:
        return token
    email, password = os.environ.get("LOAD_EMAIL"), os.environ.get("LOAD_PASSWORD")
    if not (email and password):
        sys.exit("Set LOAD_TOKEN, or LOAD_EMAIL and LOAD_PASSWORD, in the environment.")
    status, body, _ = call(base, "POST", "/api/auth/login", {"email": email, "password": password})
    if status != 200:
        sys.exit(f"login failed: HTTP {status} {body.get('error', {}).get('code')}")
    return body["data"]["access"]


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * q))] if ordered else 0.0


def event(junction_id, direction, vehicle, seq, kind, event_id=None):
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "junction_id": junction_id,
        "direction": direction,
        "vehicle_id": vehicle,
        "vehicle_type": "TRUCK",
        "event_type": kind,
        "sequence_no": seq,
        "timestamp": datetime.now(UTC).isoformat(),
    }


def queued(base, junction_id, token):
    _, body, _ = call(base, "GET", f"/api/junctions/{junction_id}", token=token)
    return {d: q["count"] for d, q in body["data"]["queues"].items()}, body["data"]["state"]["version"]


def run_batch(base, token, jobs, concurrency):
    """Fire `jobs` (path, body) pairs from `concurrency` threads released together. Returns [(status, body, seconds)]."""
    barrier = threading.Barrier(min(concurrency, len(jobs)))
    first = threading.local()

    def worker(job):
        if not getattr(first, "waited", False):
            first.waited = True
            try:
                barrier.wait(timeout=10)
            except threading.BrokenBarrierError:
                pass
        return call(base, "POST", job[0], job[1], token)

    with ThreadPoolExecutor(concurrency) as pool:
        return list(pool.map(worker, jobs))


def report(title, results, wall):
    statuses = Counter(r[0] for r in results)
    lat = [r[2] * 1000 for r in results]
    print(f"\n{title}: {len(results)} requests in {wall:.2f}s ({len(results) / wall:.0f} req/s)")
    print(f"  statuses  {dict(sorted(statuses.items()))}")
    print(
        f"  latency   p50 {statistics.median(lat):.0f} ms   p95 {percentile(lat, 0.95):.0f} ms   p99 {percentile(lat, 0.99):.0f} ms   max {max(lat):.0f} ms"
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--junction-id")
    ap.add_argument("--events", type=int, default=300)
    ap.add_argument("--concurrency", type=int, default=20)
    ap.add_argument("--duplicates", type=int, default=10, help="concurrent copies of ONE event_id")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    token = login(base)

    jid = args.junction_id
    if not jid:
        status, body, _ = call(base, "GET", "/api/junctions", token=token)
        if status != 200 or not body["data"]:
            sys.exit("no junction found (run seed_demo first)")
        jid = body["data"][0]["id"]
    status, body, _ = call(base, "GET", f"/api/junctions/{jid}", token=token)
    directions = sorted(body["data"]["queues"])
    before, _ = queued(base, jid, token)
    run_id = uuid.uuid4().hex[:8]
    print(f"junction {body['data']['code']}  directions {directions}  starting queues {before}  run {run_id}")

    vehicles = [(f"L{run_id}-{i}", directions[i % len(directions)]) for i in range(args.events)]
    dup_event = event(jid, directions[0], f"L{run_id}-dup", 1, "VEHICLE_ARRIVED", event_id=f"dup-{run_id}")
    jobs = [("/api/telemetry/events", event(jid, d, v, 1, "VEHICLE_ARRIVED")) for v, d in vehicles]
    jobs += [("/api/telemetry/events", dup_event)] * args.duplicates

    started = time.perf_counter()
    arrivals = run_batch(base, token, jobs, args.concurrency)
    report("arrivals (distinct vehicles + concurrent duplicates)", arrivals, time.perf_counter() - started)

    failures = []
    codes = Counter(r[0] for r in arrivals)
    unexpected = {c: n for c, n in codes.items() if c not in (200, 201, 429)}
    if unexpected:
        failures.append(f"unexpected statuses: {unexpected}")
    if codes.get(429):
        print(
            f"  note: {codes[429]} requests were rate limited (429); lower --events or raise the telemetry throttle for a pure throughput run"
        )
    created = sum(1 for r in arrivals if r[0] == 201)
    dup_created = sum(1 for r, j in zip(arrivals, jobs) if j[1]["event_id"] == dup_event["event_id"] and r[0] == 201)
    if args.duplicates and dup_created > 1:
        failures.append(f"duplicate event_id was applied {dup_created} times")

    after, _ = queued(base, jid, token)
    expected_total = sum(before.values()) + created
    if sum(after.values()) != expected_total:
        failures.append(
            f"queue total {sum(after.values())} != expected {expected_total} (lost or double-counted updates)"
        )
    print(f"  queues after arrivals {after}  (expected total {expected_total})")

    clears = [("/api/telemetry/events", event(jid, d, v, 2, "VEHICLE_CLEARED")) for v, d in vehicles]
    clears.append(("/api/telemetry/events", event(jid, directions[0], f"L{run_id}-dup", 2, "VEHICLE_CLEARED")))
    started = time.perf_counter()
    cleared = run_batch(base, token, clears, args.concurrency)
    report("clearances", cleared, time.perf_counter() - started)
    final, _ = queued(base, jid, token)
    if not codes.get(429) and final != before:
        failures.append(f"queues {final} did not return to {before}")
    print(f"  queues after clearances {final}")

    print("\nRESULT:", "FAIL" if failures else "PASS")
    for f in failures:
        print("  -", f)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
