"""Script 02: describe what is in a customer's files, in plain language."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from src.parse.common import ParsedTable

_SLASH = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def date_evidence(values: Sequence[str | None]) -> dict[str, Any]:
    first_gt12 = second_gt12 = ambiguous = slash = serial = iso = 0
    for v in values:
        if v is None:
            continue
        m = _SLASH.match(v.strip())
        if m:
            slash += 1
            a, b = int(m.group(1)), int(m.group(2))
            if a > 12:
                first_gt12 += 1
            elif b > 12:
                second_gt12 += 1
            else:
                ambiguous += 1
        elif re.fullmatch(r"\d{5}", v.strip()) and 30000 <= int(v) <= 60000:
            serial += 1
        elif re.match(r"^\d{4}-\d{2}-\d{2}", v.strip()):
            iso += 1
    verdict = (
        "DD/MM"
        if first_gt12 and not second_gt12
        else "MM/DD"
        if second_gt12 and not first_gt12
        else "inconsistent"
        if first_gt12 and second_gt12
        else "undetermined"
    )
    return {
        "slash": slash,
        "serial": serial,
        "iso": iso,
        "first_part_gt12": first_gt12,
        "second_part_gt12": second_gt12,
        "ambiguous": ambiguous,
        "verdict": verdict,
    }


def profile_table(group: str, t: ParsedTable, null_tokens: list[str]) -> dict[str, Any]:
    cols: dict[str, Any] = {}
    for c in t.columns:
        vals = [r.values.get(c) for r in t.rows]
        non_null = [v for v in vals if v is not None and v.strip() != ""]
        info: dict[str, Any] = {
            "null_rate": round(1 - len(non_null) / max(1, len(vals)), 3),
            "tokens_seen": sorted(
                {v.strip() for v in vals if v is not None and v.strip() in null_tokens and v.strip() != ""}
            ),
        }
        ev = date_evidence(non_null)
        if non_null and (ev["slash"] + ev["serial"] + ev["iso"]) / len(non_null) >= 0.5:
            info["date"] = ev
        if (
            non_null
            and sum(bool(re.fullmatch(r"-?[\d.]*\d,\d{1,4}", v.strip())) for v in non_null) / len(non_null) > 0.3
        ):
            info["number_format"] = "decimal comma"
        elif (
            non_null
            and sum(bool(re.fullmatch(r"-?[\d,]*\d\.\d{1,4}", v.strip())) for v in non_null) / len(non_null) > 0.3
        ):
            info["number_format"] = "decimal point"
        cols[c] = info
    return {"group": group, "columns": cols, "rows": t.rows_parsed, "excluded": dict(t.excluded), **t.meta}


def summary_sentence(fmt: str, profs: list[dict[str, Any]], hidden: set[str]) -> str:
    if fmt == "xlsx":
        p = profs[0]
        n_visible = len({x["group"] for x in profs})
        return (
            f"workbook with {n_visible + len(hidden)} sheets ({len(hidden)} hidden), header on row {p.get('header_row')}, "
            f"{p.get('header_rows_span', 1)} header row(s) ({p.get('merged_ranges', 0)} merged ranges)"
        )
    if fmt == "csv":
        p = profs[0]
        return f"CSV family with delimiter {p.get('delimiter')!r}, encoding {p.get('encoding')}, header on line {p.get('header_row')}"
    types = sorted({p["group"] for p in profs})
    return f"JSON lines with document types {types}"


def render_markdown(tenant: str, fmt: str, files: list[dict[str, Any]], summary: str) -> str:
    out = [
        f"# Profile: {tenant}",
        "",
        f"**Summary:** {summary}",
        "",
        f"Format: `{fmt}` · files sampled: {len(files)}",
        "",
    ]
    for f in files:
        out += [f"## {f['file']}", ""]
        if f.get("hidden"):
            out.append(f"- Hidden sheets (skipped unless the mapping lists them): {', '.join(f['hidden'])}")
        for p in f["tables"]:
            ex = ", ".join(f"{k}={v}" for k, v in p["excluded"].items()) or "none"
            enc = f", encoding `{p['encoding']}`, delimiter `{p['delimiter']}`" if "encoding" in p else ""
            hdr = (
                f", header row {p['header_row']} spanning {p.get('header_rows_span', 1)} row(s)"
                if "header_row" in p
                else ""
            )
            out.append(f"- **{p['group']}**: {p['rows']} data rows{hdr}{enc}; excluded rows: {ex}")
            for c, info in p["columns"].items():
                bits = []
                if info["null_rate"]:
                    bits.append(f"null rate {info['null_rate']:.0%}")
                if info["tokens_seen"]:
                    bits.append(f"null tokens seen {info['tokens_seen']}")
                if "date" in info:
                    d = info["date"]
                    bits.append(
                        f"dates: {d['serial']} serial / {d['slash']} slash / {d['iso']} ISO; DD/MM vs MM/DD evidence: {d['verdict']} "
                        f"(first>12: {d['first_part_gt12']}, second>12: {d['second_part_gt12']}, ambiguous: {d['ambiguous']})"
                    )
                if "number_format" in info:
                    bits.append(info["number_format"])
                if bits:
                    out.append(f"  - `{c}`: " + "; ".join(bits))
        out.append("")
    return "\n".join(out)
