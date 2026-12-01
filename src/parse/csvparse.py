"""CSV reader: encoding detection, delimiter, truncation check. Every column is read as text."""

from __future__ import annotations

import csv
import io
import re

from src.parse.common import DEFAULT_SKIP, ParsedRow, ParsedTable, Quarantine, dedupe_names, snake

BOMS = [(b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")]


def decode(data: bytes, declared: str | None = None, fallback: str = "cp1252") -> tuple[str, str, list[str]]:
    """BOM first, then the declared encoding, then strict UTF-8, then charset detection (confidence >= 0.8), else cp1252."""
    warns: list[str] = []
    for bom, enc in BOMS:
        if data.startswith(bom):
            return data.decode(enc), enc, warns
    if declared and declared.lower() not in ("auto", ""):
        return data.decode(declared, errors="replace"), declared, warns
    try:
        return data.decode("utf-8"), "utf-8", warns
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes

    trusted = {"utf_8", "utf_16", "utf_16_le", "utf_16_be", "cp1252", "latin_1", "iso8859_1", "ascii"}
    best = from_bytes(data).best()
    if (
        best is not None
        and (1.0 - best.chaos) >= 0.8
        and best.encoding.lower() in trusted
        and best.encoding.lower() != "ascii"
    ):
        return str(best), best.encoding, warns
    # detectors often guess a neighbouring code page (cp1250) for cp1252 text, so anything else falls back
    warns.append(f"encoding_assumed_{fallback}")
    return data.decode(fallback, errors="replace"), fallback, warns


def sniff_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:5])
    return max(";,|\t", key=sample.count)


def read_csv(
    data: bytes,
    *,
    encoding: str | None = None,
    delimiter: str | None = None,
    header_row: int | str = 1,
    skip: list[str] | None = None,
    source: str = "csv",
) -> ParsedTable:
    if not data:
        raise Quarantine("empty_file")
    text, enc, warns = decode(data, encoding)
    text = text.replace("\x00", "")
    delim = delimiter if delimiter and delimiter != "auto" else sniff_delimiter(text)
    skip_res = [re.compile(p, re.I) for p in (skip if skip is not None else DEFAULT_SKIP)]
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim)
    hdr_line = 1 if header_row in ("auto", None) else int(header_row)
    start_line, rows_raw = 1, []
    try:
        while True:
            start_line = reader.line_num + 1
            rec = next(reader)
            rows_raw.append((start_line, rec))
    except StopIteration:
        pass
    except csv.Error as exc:
        raise Quarantine("unreadable", str(exc)) from exc
    rows_raw = [(ln, r) for ln, r in rows_raw if ln >= hdr_line]
    if not rows_raw:
        raise Quarantine("unreadable", "no header")
    _, header = rows_raw[0]
    cols = dedupe_names([snake(h) for h in header])
    # a file that stops in the middle of a row does not end with a newline and its last row is short
    if rows_raw[-1][1] and not text.endswith(("\n", "\r")) and len(rows_raw[-1][1]) != len(cols) and len(rows_raw) > 1:
        raise Quarantine("truncated", f"last row has {len(rows_raw[-1][1])} fields, expected {len(cols)}")
    table = ParsedTable(
        source=source,
        columns=cols,
        warnings=list(warns),
        meta={"encoding": enc, "delimiter": delim, "header_row": hdr_line},
    )
    header_l = [h.strip().lower() for h in header]
    for ln, rec in rows_raw[1:]:
        table.rows_read += 1
        if not any(c.strip() for c in rec):
            table.excluded["empty_row"] += 1
            continue
        if [c.strip().lower() for c in rec] == header_l:
            table.excluded["repeat_header"] += 1
            continue
        if any(p.search(rec[0].strip()) for p in skip_res):
            table.excluded["total_row"] += 1
            continue
        warn = None
        if len(rec) != len(cols):
            warn = "field_count_mismatch"
            rec = (rec + [""] * len(cols))[: len(cols)]
        table.rows.append(ParsedRow(row_number=ln, values=dict(zip(cols, rec, strict=False)), warnings=warn))
    return table
