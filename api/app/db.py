"""Small wrapper over a psycopg connection pool. Rows come back as dicts."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol


def _clean(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    return v


class Database(Protocol):
    def all(self, query: str, params: dict | None = None) -> list[dict]: ...
    def one(self, query: str, params: dict | None = None) -> dict | None: ...
    def value(self, query: str, params: dict | None = None) -> Any: ...


class PgDatabase:
    def __init__(self, url: str):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        self.pool = ConnectionPool(
            url, min_size=1, max_size=8, open=False,
            kwargs={"row_factory": dict_row, "autocommit": True},
        )

    def open(self) -> None:
        self.pool.open(wait=True, timeout=60)

    def close(self) -> None:
        self.pool.close()

    def all(self, query: str, params: dict | None = None) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(query, params or {}).fetchall()
        return [{k: _clean(v) for k, v in r.items()} for r in rows]

    def one(self, query: str, params: dict | None = None) -> dict | None:
        rows = self.all(query, params)
        return rows[0] if rows else None

    def value(self, query: str, params: dict | None = None) -> Any:
        row = self.one(query, params)
        return next(iter(row.values())) if row else None
