"""PostgreSQL helpers.

Every role connects with its own credentials so privileges are real. SQL that names schemas or tables is always
composed with `psycopg.sql` (see `T` and `qn`): identifiers are validated and quoted, never interpolated as text.
"""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from importlib import resources
from typing import TYPE_CHECKING, Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from src.exceptions import ConfigError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from src.settings import Settings

Row = dict[str, Any]
Conn = psycopg.Connection[Row]
Query = str | sql.Composable

LINEAGE_HASH_EXCLUDE = frozenset({"_batch_id", "_processed_at", "_ingested_at"})
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


# --------------------------------------------------------------------------------------------------- identifiers
def check_ident(name: str) -> str:
    """Return `name` if it is a safe lower-case PostgreSQL identifier, otherwise raise `ConfigError`."""
    if not _IDENT.fullmatch(name):
        raise ConfigError(f"unsafe or invalid SQL identifier: {name!r}")
    return name


def qn(*parts: str) -> sql.Composed:
    """A validated, quoted, dotted name: `qn("silver_acme", "invoice")` -> "silver_acme"."invoice"."""
    return sql.SQL(".").join(sql.Identifier(check_ident(p)) for p in parts)


def T(template: str, **parts: Any) -> sql.Composed:  # noqa: N802 - short on purpose, used everywhere
    """Compose SQL from a template with `{name}` placeholders.

    str values become validated quoted identifiers, `(schema, table)` tuples become qualified names, numbers become
    literals, and `sql.Composable` values pass through. Literal braces in the template must be doubled.
    """

    def convert(v: Any) -> sql.Composable:
        if isinstance(v, sql.Composable):
            return v
        if isinstance(v, str):
            return sql.Identifier(check_ident(v))
        if isinstance(v, tuple):
            return qn(*v)
        if isinstance(v, (int, float, Decimal)):
            return sql.Literal(v)
        raise TypeError(f"cannot use {type(v).__name__} as an SQL template part")

    return sql.SQL(template).format(**{k: convert(v) for k, v in parts.items()})


# --------------------------------------------------------------------------------------------------- connections
def connect(
    s: Settings,
    *,
    user: str | None = None,
    password: str | None = None,
    dbname: str | None = None,
    autocommit: bool = False,
) -> Conn:
    return psycopg.connect(
        host=s.db_host,
        port=s.db_port,
        user=user or s.db_user,
        password=password if password is not None else s.db_password.get_secret_value(),
        dbname=dbname or s.database_name,
        autocommit=autocommit,
        row_factory=dict_row,
        connect_timeout=10,
    )


def admin(s: Settings, dbname: str | None = None, autocommit: bool = False) -> Conn:
    return connect(s, dbname=dbname, autocommit=autocommit)


def engineer(s: Settings, autocommit: bool = False) -> Conn:
    return connect(s, user=s.engineer_role, password=s.role_password.get_secret_value(), autocommit=autocommit)


def as_role(s: Settings, role: str) -> Conn:
    return connect(s, user=role, password=s.role_password.get_secret_value(), autocommit=True)


# --------------------------------------------------------------------------------------------------- SQL files
def sql_text(name: str) -> str:
    """SQL kept next to the code (`src/warehouse/sql/<name>`), loaded as package data."""
    return resources.files("src.warehouse").joinpath("sql", name).read_text(encoding="utf-8")


def run_sql_file(conn: Conn, name: str, **tokens: str) -> None:
    """Execute a packaged SQL file. `{token}` placeholders are replaced by validated schema names."""
    text = sql_text(name)
    for key, value in tokens.items():
        text = text.replace("{" + key + "}", check_ident(value))
    conn.execute(text)


# --------------------------------------------------------------------------------------------------- queries
def fetch_all(conn: Conn, query: Query, params: Sequence[Any] | Mapping[str, Any] | None = None) -> list[Row]:
    with conn.cursor() as cur:
        cur.execute(query, params)  # type: ignore[arg-type]
        return list(cur.fetchall()) if cur.description else []


def fetch_one(conn: Conn, query: Query, params: Sequence[Any] | Mapping[str, Any] | None = None) -> Row | None:
    rows = fetch_all(conn, query, params)
    return rows[0] if rows else None


def scalar(conn: Conn, query: Query, params: Sequence[Any] | Mapping[str, Any] | None = None) -> Any:
    row = fetch_one(conn, query, params)
    return next(iter(row.values())) if row else None


def insert_rows(conn: Conn, schema: str, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
    batch = list(rows)
    if not batch:
        return 0
    q = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        qn(schema, table),
        sql.SQL(", ").join(sql.Identifier(c) for c in columns),
        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
    )
    with conn.cursor() as cur:
        cur.executemany(q, batch)
    return len(batch)


def columns_of(conn: Conn, schema: str, table: str) -> list[str]:
    rows = fetch_all(
        conn,
        "SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
        (schema, table),
    )
    return [r["column_name"] for r in rows]


def table_exists(conn: Conn, schema: str, table: str) -> bool:
    return bool(
        scalar(conn, "SELECT 1 FROM information_schema.tables WHERE table_schema=%s AND table_name=%s", (schema, table))
    )


def schema_exists(conn: Conn, schema: str) -> bool:
    return bool(scalar(conn, "SELECT 1 FROM information_schema.schemata WHERE schema_name=%s", (schema,)))


def table_hash(conn: Conn, schema: str, table: str, extra_exclude: Iterable[str] = ()) -> str:
    """Order-independent content hash that ignores batch/processing timestamps (oracle tests O3 and O4).

    Pass `extra_exclude` (file ids and row numbers) to compare runs that received the files in a different order.
    """
    skip = LINEAGE_HASH_EXCLUDE | set(extra_exclude)
    cols = [c for c in columns_of(conn, schema, table) if c not in skip]
    if not cols:
        return "empty"
    q = T(
        "SELECT COALESCE(string_agg(h, '' ORDER BY h), '') AS agg FROM (SELECT md5(ROW({cols})::text) AS h FROM {t}) x",
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in cols),
        t=(schema, table),
    )
    return hashlib.md5(str(scalar(conn, q)).encode(), usedforsecurity=False).hexdigest()
