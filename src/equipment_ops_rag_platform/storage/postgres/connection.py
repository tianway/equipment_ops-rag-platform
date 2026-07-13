import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol

import asyncpg
from fastapi import Request


class AsyncPostgresConnection(Protocol):
    async def fetchval(self, query: str, *args: object) -> object:
        """Return a single value from a SQL query."""

    async def fetch(self, query: str, *args: object) -> list[object]:
        """Return rows from a SQL query."""

    async def fetchrow(self, query: str, *args: object) -> object | None:
        """Return one row from a SQL query."""

    async def execute(self, query: str, *args: object) -> object:
        """Execute a SQL statement."""


class AsyncPostgresPool(Protocol):
    def acquire(self) -> object:
        """Return an async context manager that yields a connection."""

    async def close(self) -> None:
        """Close the pool."""


async def create_postgres_pool(dsn: str) -> asyncpg.Pool | None:
    try:
        return await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10, timeout=3.0)
    except (OSError, TimeoutError, asyncpg.PostgresError):
        logging.getLogger(__name__).exception("PostgreSQL 连接池初始化失败，FAQ 与会话持久化将降级")
        return None


@asynccontextmanager
async def acquire_postgres_connection(
    pool: AsyncPostgresPool | None,
) -> AsyncIterator[AsyncPostgresConnection | None]:
    if pool is None:
        yield None
        return
    async with pool.acquire() as connection:  # type: ignore[attr-defined]
        yield connection


async def get_optional_postgres_connection(
    request: Request,
) -> AsyncIterator[AsyncPostgresConnection | None]:
    pool = getattr(request.app.state, "postgres_pool", None)
    async with acquire_postgres_connection(pool) as connection:
        yield connection
