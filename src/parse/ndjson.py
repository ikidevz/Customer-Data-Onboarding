"""JSON lines reader. The `type` field routes each document; nested objects flatten one level; arrays stay in _payload."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any

from src.parse.common import ParsedRow, ParsedTable, Quarantine, snake


def flatten_doc(doc: dict[str, Any]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for k, v in doc.items():
        if k == "type":
            continue
        key = snake(k)
        if isinstance(v, dict):
            for k2, v2 in v.items():
                if not isinstance(v2, (dict, list)):
                    out[f"{key}_{snake(k2)}"] = None if v2 is None else _scalar(v2)
        elif isinstance(v, list):
            continue
        else:
            out[key] = None if v is None else _scalar(v)
    return out


def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def read_ndjson(data: bytes) -> dict[str, ParsedTable]:
    """Returns {document type (lower case): table}. Bad lines are excluded with a warning; a cut-off last line quarantines the file."""
    if not data:
        raise Quarantine("empty_file")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise Quarantine("unreadable", f"not UTF-8: {exc}") from exc
    lines = text.split("\n")
    ends_clean = text.endswith("\n")
    if lines and lines[-1] == "":
        lines.pop()
    tables: dict[str, ParsedTable] = {}
    cols_seen: dict[str, list[str]] = defaultdict(list)
    bad: Counter[str] = Counter()
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
            if not isinstance(doc, dict) or "type" not in doc:
                raise ValueError("document without type")
        except ValueError as exc:
            if n == len(lines) and not ends_clean:
                raise Quarantine("truncated", f"last line is cut off ({exc})") from exc
            bad["bad_json"] += 1
            continue
        t = str(doc["type"]).lower()
        tbl = tables.setdefault(t, ParsedTable(source=str(doc["type"]), columns=[]))
        tbl.rows_read += 1
        flat = flatten_doc(doc)
        for k in flat:
            if k not in cols_seen[t]:
                cols_seen[t].append(k)
        tbl.rows.append(ParsedRow(row_number=n, values=flat, payload=doc))
    for t, tbl in tables.items():
        tbl.columns = cols_seen[t]
        for r in tbl.rows:
            r.values = {c: r.values.get(c) for c in tbl.columns}
    if bad and tables:
        next(iter(tables.values())).excluded["bad_json"] += bad["bad_json"]
        next(iter(tables.values())).rows_read += bad["bad_json"]
        next(iter(tables.values())).warnings.append(f"bad_json_lines={bad['bad_json']}")
    return tables
