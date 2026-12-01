"""Publish gold to AWS: NDJSON in S3, tables in the Glue Data Catalog, query with Athena.

The tenant boundary is the S3 prefix `gold/<tenant>/` and the Glue database `<prefix>_<env>_gold_<tenant>`.
(The warehouse remains the enforced boundary: PostgreSQL roles. Per-tenant IAM policies are a documented next step.)
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from src import db
from src.aws.clients import aws_client
from src.aws.storage import make_store

if TYPE_CHECKING:
    from src.db import Conn
    from src.settings import Settings, Tenant

GLUE_TYPES = {
    "text": "string",
    "integer": "int",
    "bigint": "bigint",
    "numeric": "double",
    "date": "date",
    "boolean": "boolean",
    "character": "string",
    "character varying": "string",
    "timestamp without time zone": "timestamp",
}
GOLD_TABLES = [
    "dim_date",
    "dim_supplier",
    "dim_item",
    "fct_po_line",
    "fct_invoice",
    "agg_spend_supplier_month",
    "agg_po_invoice_variance",
    "agg_price_variance_item",
    "agg_payment_aging",
    "data_quality_scorecard",
]


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def export_table(conn: Conn, s: Settings, t: Tenant, table: str) -> tuple[str, int, list[tuple[str, str]]]:
    g = s.schema_name("gold", t.code)
    cols = db.fetch_all(
        conn,
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
        (g, table),
    )
    rows = db.fetch_all(conn, db.T("SELECT * FROM {g}.{table}", g=g, table=table))
    body = "\n".join(json.dumps({k: _jsonable(v) for k, v in r.items()}, ensure_ascii=False) for r in rows) + (
        "\n" if rows else ""
    )
    uri = make_store(s).put(
        "gold_exports", f"gold/{t.code}/{table}/{table}.json", body.encode("utf-8"), "application/x-ndjson"
    )
    return uri, len(rows), [(c["column_name"], GLUE_TYPES.get(c["data_type"], "string")) for c in cols]


def register_glue(s: Settings, t: Tenant, table: str, columns: list[tuple[str, str]]) -> None:
    glue = aws_client(s, "glue")
    db_name = s.glue_database(t.code)
    try:
        glue.create_database(DatabaseInput={"Name": db_name, "Description": f"Certified gold marts for {t.name}"})
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "AlreadyExistsException":
            raise
    tbl = {
        "Name": table,
        "TableType": "EXTERNAL_TABLE",
        "Parameters": {"classification": "json", "EXTERNAL": "TRUE"},
        "StorageDescriptor": {
            "Columns": [{"Name": n, "Type": ty} for n, ty in columns],
            "Location": f"s3://{s.bucket('gold_exports')}/gold/{t.code}/{table}/",
            "InputFormat": "org.apache.hadoop.mapred.TextInputFormat",
            "OutputFormat": "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
            "SerdeInfo": {"SerializationLibrary": "org.openx.data.jsonserde.JsonSerDe"},
        },
    }
    try:
        glue.create_table(DatabaseName=db_name, TableInput=tbl)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "AlreadyExistsException":
            raise
        glue.update_table(DatabaseName=db_name, TableInput=tbl)


def publish(conn: Conn, s: Settings, t: Tenant) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in GOLD_TABLES:
        _, n, cols = export_table(conn, s, t, table)
        counts[table] = n
        if s.aws.enabled:
            register_glue(s, t, table, cols)
    return counts


def athena_query(s: Settings, t: Tenant, query: str, timeout_s: int = 30) -> list[list[str]]:
    ath = aws_client(s, "athena")
    qid = ath.start_query_execution(
        QueryString=query,
        QueryExecutionContext={"Database": s.glue_database(t.code)},
        ResultConfiguration={"OutputLocation": f"s3://{s.bucket('gold_exports')}/athena-results/"},
    )["QueryExecutionId"]
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        st = ath.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            if st["State"] != "SUCCEEDED":
                raise RuntimeError(f"Athena query {st['State']}: {st.get('StateChangeReason', '')}")
            res = ath.get_query_results(QueryExecutionId=qid)["ResultSet"]["Rows"]
            return [[c.get("VarCharValue", "") for c in r["Data"]] for r in res]
        time.sleep(0.5)
    raise TimeoutError("Athena query did not finish")
