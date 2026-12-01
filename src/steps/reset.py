"""Return the project to an empty starting state.

Default: drop every tenant schema and the platform schema, empty landing / archive / reports / profiles
(and the matching S3 buckets and queues when AWS is on). Mappings, approvals and fixtures are kept.
hard=True also deletes incoming files, mappings and the simulation data (truth, rendered files, defect ledger).
"""

from __future__ import annotations

import logging
import shutil

from psycopg import sql

from src import db
from src.aws.storage import LOCAL_DIRS, make_store
from src.settings import Settings, workspace

logger = logging.getLogger(__name__)


def run(s: Settings, hard: bool = False) -> str:
    with db.admin(s, dbname="postgres", autocommit=True) as c:
        exists = db.scalar(c, "SELECT 1 FROM pg_database WHERE datname=%s", (s.database_name,))
    if exists:
        with db.admin(s, autocommit=True) as c:
            for t in s.tenants:
                for layer in ("bronze", "silver", "gold"):
                    c.execute(
                        sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(s.schema_name(layer, t.code)))
                    )
            for sch in (s.schema_name("platform"), "sandbox_probe"):
                c.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(sch)))
    data = workspace() / "data"
    for folder in ("landing", "archive", "reports", "profiles", "gold_exports"):
        shutil.rmtree(data / folder, ignore_errors=True)
    if s.aws.enabled:
        try:
            store = make_store(s)
            for area in LOCAL_DIRS:
                for key in store.list(area):
                    store.delete(store.uri(area, key))
        except Exception as exc:
            logger.warning("could not empty buckets: %s", exc)
    if hard:
        shutil.rmtree(data / "incoming", ignore_errors=True)
        shutil.rmtree(data / "simulation", ignore_errors=True)
        for path in (workspace() / "config" / "mappings").glob("*.yaml"):
            path.unlink()
    return (
        f"Database objects, landing and reports cleared{' and simulation data' if hard else ''}. Next: python3 onboard.py init"
    )
