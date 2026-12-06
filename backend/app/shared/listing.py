"""Shared plumbing for list endpoints: strict query parameters, search, allow-listed sorting, offset pages.

Small admin collections (users, devices, junctions) use `limit`/`offset` and return a total. The audit log is large and append-only,
so it keeps keyset pagination (ADR-010) and never counts.
"""

from __future__ import annotations

from rest_framework import serializers

from .serializers import StrictInputSerializer

MAX_PAGE = 100
DEFAULT_PAGE = 50


class ListQuery(StrictInputSerializer):
    """Base for a list endpoint's query string. Subclasses add their filters and a `sort` ChoiceField."""

    search = serializers.CharField(
        required=False, max_length=80, help_text="Case-insensitive substring match; `%` and `_` are plain characters."
    )
    limit = serializers.IntegerField(min_value=1, max_value=MAX_PAGE, required=False, default=DEFAULT_PAGE)
    offset = serializers.IntegerField(min_value=0, max_value=1_000_000, required=False, default=0)


def sort_choices(*fields: str) -> list[str]:
    """['email', '-email', ...]: ascending and descending for each allow-listed field."""
    return [prefix + f for f in fields for prefix in ("", "-")]


def parse_query(serializer_cls, request) -> dict:
    """Validate `request.query_params` strictly (unknown parameters are a 400, repeated ones use the last value)."""
    raw = {k: v[-1] for k, v in request.query_params.lists()}
    query = serializer_cls(data=raw)
    query.is_valid(raise_exception=True)
    return query.validated_data


def order_by(sort: str | None, allowed: dict[str, str], default: str, tiebreak: str = "id") -> list[str]:
    """Translate the public sort name to a column; the unique `tiebreak` column keeps pages from overlapping or skipping."""
    name = sort or default
    desc = name.startswith("-")
    column = allowed[name.lstrip("-")]
    return [("-" if desc else "") + column, ("-" if desc else "") + tiebreak]


def offset_page(queryset, *, limit: int, offset: int) -> dict:
    total = queryset.count()
    return {"items": list(queryset[offset : offset + limit]), "total": total, "limit": limit, "offset": offset}
