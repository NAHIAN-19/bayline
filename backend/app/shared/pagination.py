"""Keyset pagination (ADR-010): `cursor` is the last id seen. Never OFFSET, never COUNT(*) of the log."""

from __future__ import annotations

MAX_LIMIT = 200
DEFAULT_LIMIT = 50


def keyset_page(queryset, *, cursor: int | None, limit: int, descending: bool = True):
    """`queryset` is ordered by -id (or by id when `descending=False`). Returns (rows, next_cursor).
    Fetches limit+1 rows to know if there is more."""
    if cursor is not None:
        queryset = queryset.filter(id__lt=cursor) if descending else queryset.filter(id__gt=cursor)
    rows = list(queryset[: limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    return rows, (rows[-1]["id"] if has_more and rows else None)
