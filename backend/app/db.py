"""Async PostgreSQL connection pool configured for Supabase & standard Postgres."""

import logging
from typing import Any, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout

logger = logging.getLogger(__name__)


def create_db_pool(database_url: str) -> AsyncConnectionPool[Any]:
    """Create an async connection pool compatible with Supabase Transaction Pooler (port 6543).

    Setting `prepare_threshold=None` disables server-side prepared statements so Supavisor /
    PgBouncer transaction pooling never raises DuplicatePreparedStatement errors.
    """
    return AsyncConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=5,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,
            "row_factory": dict_row,
        },
    )


async def check_db_health(pool: Optional[AsyncConnectionPool[Any]]) -> bool:
    """Execute a lightweight `SELECT 1` to verify database connectivity."""
    if pool is None:
        return False
    try:
        async with pool.connection(timeout=3.0) as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1 AS ok;")
                row = await cur.fetchone()
                return bool(row and row.get("ok") == 1)
    except (psycopg.Error, PoolTimeout, OSError) as exc:
        logger.warning("Database health check failed: %s", exc)
        return False
