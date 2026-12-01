"""Script 03: propose a mapping and a contract from the profile (exact synonyms, then fuzzy >= 80, then unmapped)."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from rapidfuzz import fuzz, process

from src.mapping import synonyms as syn
from src.mapping.models import ColumnMap, ContractColumn, EntityMap, Mapping, SourceSpec
from src.parse import family_pattern
from src.parse.common import ParsedTable, snake

if TYPE_CHECKING:
    from src.settings import Tenant

FUZZY_MIN = 80
NESTED_FIELD_FALLBACK = {"name": "description"}


def propose_target(source: str, idx: dict[str, str]) -> tuple[str | None, str]:
    key = snake(source.split("__")[-1])
    if key in idx:
        return idx[key], "exact"
    best = process.extractOne(key, list(idx), scorer=fuzz.ratio)
    if best and best[1] >= FUZZY_MIN:
        return idx[best[0]], f"fuzzy:{best[1]:.0f}"
    return None, "unmapped"


def classify(targets: set[str], doc_type: str | None) -> str | None:
    if doc_type:
        return {
            "purchaseorder": "purchase_order",
            "invoice": "invoice",
            "vendor": "supplier",
            "payment": "payment",
        }.get(doc_type.lower())
    if "payment_id" in targets:
        return "payment"
    if "invoice_number" in targets and ({"gross_amount", "net_amount"} & targets):
        return "invoice"
    if "po_number" in targets and ({"quantity", "sku"} & targets):
        return "purchase_order"
    if "supplier_name" in targets and "po_number" not in targets:
        return "supplier"
    return None


def _col_type(target: str | None, doc_type: str | None) -> str:
    t = syn.TYPES.get(target or "", "text")
    if t == "date" and doc_type:
        return "timestamp"
    return t


def draft_mapping(
    tenant: Tenant, groups: dict[str, list[tuple[str, ParsedTable]]], version: int
) -> tuple[Mapping, list[str]]:
    """`groups`: source group (sheet name, file family pattern or JSON type) -> [(file name, sampled table)]."""
    notes: list[str] = []
    entities: list[EntityMap] = []
    contract: dict[str, dict[str, ContractColumn]] = {}
    for group, pairs in groups.items():
        tables = [tb for _, tb in pairs]
        fname = pairs[0][0]
        doc_type = group if tenant.format == "ndjson" else None
        columns: list[str] = []
        for t in tables:
            columns += [c for c in t.columns if c not in columns]
        # first pass: targets with the generic index; the entity decides whether the supplier extras apply
        idx = syn.index()
        probe = {tgt for tgt in (propose_target(c, idx)[0] for c in columns) if tgt}
        entity = classify(probe, doc_type)
        if entity is None:
            notes.append(f"source {group!r}: could not tell which entity it holds, left out of the draft")
            continue
        idx = syn.index(entity)
        used: set[str] = set()
        cmap: list[ColumnMap] = []
        distinct: dict[str, set[str]] = defaultdict(set)
        for c in columns:
            target, conf = propose_target(c, idx)
            if target in used:
                notes.append(f"{group}: column {c!r} also looks like {target!r}; kept the first, this one is unmapped")
                target, conf = None, "unmapped"
            if target:
                used.add(target)
            req = bool(target and target in syn.REQUIRED.get(entity, set()))
            ctype = _col_type(target, doc_type)
            fmt = None
            if ctype == "date":
                fmt = tenant.date_convention
            elif ctype == "timestamp":
                fmt = "ISO"
            tr = (
                "status_map"
                if target == "status"
                else "unit_map"
                if target == "unit"
                else "trim"
                if target in ("po_number", "invoice_number", "sku")
                else "none"
            )
            cmap.append(
                ColumnMap(source=c, target=target, type=ctype, format=fmt, required=req, transform=tr, confidence=conf)
            )
            if target == "status":
                for t in tables:
                    distinct[c].update(v for v in (r.values.get(c) for r in t.rows) if v)
        lines_from, line_fields = None, {}
        if entity == "purchase_order" and tenant.format == "ndjson" and "sku" not in used:
            for t in tables:
                for r in t.rows:
                    for k, v in (r.payload or {}).items():
                        if isinstance(v, list) and v and isinstance(v[0], dict):
                            lines_from = k
                            for item_key in v[0]:
                                tgt = idx.get(snake(item_key)) or NESTED_FIELD_FALLBACK.get(snake(item_key))
                                if tgt:
                                    line_fields[tgt] = item_key
                            break
                    if lines_from:
                        break
                if lines_from:
                    break
        source = SourceSpec(file_pattern=family_pattern(fname))
        if tenant.format == "xlsx":
            source.sheet = group
            # title rows above the header vary from month to month, so the header row is detected in every file
            source.header_row = "auto"
            sp = {t.meta.get("header_rows_span") for t in tables}
            only = sp.pop() if len(sp) == 1 else "auto"
            source.header_rows_span = only if isinstance(only, int) else "auto"
        elif tenant.format == "ndjson":
            source.type = group
        elif tenant.format == "csv":
            source.delimiter = tenant.delimiter
            source.header_row = 1
        if tenant.format == "xlsx":
            bronze = snake(group)
            bronze = (
                bronze[:-1]
                if bronze.endswith("s") and not bronze.endswith("ss") and entity != "purchase_order"
                else bronze
            ) + "_raw"
        elif tenant.format == "ndjson":
            bronze = f"{snake(group)}_raw" if entity == "supplier" else f"{entity}_raw"
        else:
            bronze = f"{entity}_raw"
        smap = dict(syn.STATUS_MAPS.get(tenant.code, {})) if entity == "purchase_order" else {}
        umap = (
            {snake(v).replace("_", ""): canon for canon, vs in syn.UNIT_VARIANTS.items() for v in vs}
            if entity == "purchase_order"
            else {}
        )
        entities.append(
            EntityMap(
                name=entity,
                bronze_table=bronze,
                source=source,
                columns=cmap,
                keys=syn.KEYS[entity],
                status_map=smap,
                unit_map=umap,
                lines_from_payload=lines_from,
                line_fields=line_fields,
            )
        )
        contract.setdefault(entity, {})
        for cm in cmap:
            allowed = sorted(distinct[cm.source]) if cm.source in distinct else None
            contract[entity][cm.source] = ContractColumn(type=cm.type, nullable=not cm.required, allowed_values=allowed)
    order = {n: i for i, n in enumerate(syn.REQUIRED)}
    entities.sort(key=lambda e: order[e.name])
    return Mapping(tenant=tenant.code, version=version, status="draft", entities=entities, contract=contract), notes


def comparable(m: Mapping) -> list[Any]:
    return [(e.name, e.bronze_table, [(c.source, c.target) for c in e.columns]) for e in m.entities]
