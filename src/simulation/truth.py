"""Section 7.3 / 7.4: the canonical clean dataset per tenant (the oracle's ground truth)."""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any

import polars as pl

from src.simulation import provider as prov
from src.simulation.common import SPECS, rng, timeline
from src.simulation.variants import make_variants


def _zipf_weights(n: int) -> list[float]:
    return [1.0 / (rank**0.9) for rank in range(1, n + 1)]


def make_truth(tenant: str, seed: int, scale: dict[str, int]) -> dict[str, pl.DataFrame]:
    spec = SPECS[tenant]
    start, end, _ = timeline(tenant, scale)
    days = (end - start).days + 1
    pfx = spec.prefix

    # ---- suppliers (+ name variants) -------------------------------------------------------
    r = rng(seed, tenant, "supplier")
    sup: list[dict[str, Any]] = []
    seen_norm: list[str] = []
    from rapidfuzz import fuzz

    for i in range(1, scale["suppliers"] + 1):
        for _ in range(60):
            name = prov.company_name(r, spec.flavor)
            nn = prov.norm_for_uniqueness(name)
            if all(fuzz.token_sort_ratio(nn, o) < 70 for o in seen_norm):
                break
        seen_norm.append(nn)
        contact = prov.full_name(r)
        sup.append(
            {
                "supplier_id": f"S{i:04d}",
                "name": name,
                "tax_id": prov.tin(r),
                "contact_name": contact,
                "email": prov.email_address(r, contact),
                "phone": prov.phone(r),
                "payment_terms_days": r.choice([15, 30, 45, 60]),
            }
        )
    variants: list[dict[str, Any]] = []
    for s in sup:
        for k, (v, kind) in enumerate(make_variants(s["name"], rng(seed, tenant, f"variants:{s['supplier_id']}"))):
            variants.append({"supplier_id": s["supplier_id"], "variant": v, "kind": kind, "rank": k})

    # ---- items -------------------------------------------------------------------------------
    r = rng(seed, tenant, "item")
    bases = [(cat, b) for cat, names in prov.ITEM_BASES[spec.flavor].items() for b in names]
    items: list[dict[str, Any]] = []
    for i in range(1, scale["items"] + 1):
        cat, base = bases[(i - 1) % len(bases)]
        variant = prov.VARIANTS[((i - 1) // len(bases)) % len(prov.VARIANTS)]
        unit = prov.UNIT_BY_CATEGORY_HINT.get(cat) or r.choice(prov.CANON_UNITS)
        items.append(
            {
                "item_id": f"I{i:05d}",
                "sku": f"{pfx}-ITM-{i:05d}",
                "name": f"{base} {variant}",
                "category": cat,
                "base_price": round(math.exp(r.gauss(4.6, 1.0)), 2),
                "canonical_unit": unit,
            }
        )

    # ---- purchase orders ------------------------------------------------------------------------
    r = rng(seed, tenant, "po")
    weights = _zipf_weights(len(sup))
    statuses = {
        "buildright": ["draft", "approved", "received", "cancelled"],
        "fiestafoods": ["approved", "partially_received", "received", "cancelled"],
        "northfield": ["draft", "approved", "received", "cancelled"],
    }[tenant]
    st_w = [8, 35, 52, 5] if tenant != "fiestafoods" else [38, 8, 49, 5]
    pos: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    for n in range(1, scale["pos"] + 1):
        sid = r.choices(sup, weights=weights)[0]["supplier_id"]
        d = start + timedelta(days=r.randrange(days))
        po_no = f"{pfx}-PO-{n:06d}"
        pos.append(
            {
                "po_number": po_no,
                "supplier_id": sid,
                "ordered_on": d,
                "status": r.choices(statuses, weights=st_w)[0],
                "requested_by_name": prov.full_name(r),
                "notes": prov.sentence(r),
            }
        )
        k = r.choices(range(1, 9), weights=[10, 14, 18, 20, 16, 11, 7, 4])[0]
        factor = math.exp(r.gauss(0, 0.05))
        for ln in range(1, k + 1):
            it = r.choice(items)
            qty = round(r.uniform(1, 200), 1) if it["canonical_unit"] in ("kg", "liter") else float(r.randint(1, 100))
            price = round(it["base_price"] * factor, 2)
            lines.append(
                {
                    "po_number": po_no,
                    "line_no": ln,
                    "item_id": it["item_id"],
                    "quantity": qty,
                    "unit": it["canonical_unit"],
                    "unit_price": price,
                    "line_amount": round(qty * price, 2),
                }
            )
    po_df = pl.DataFrame(pos)
    ln_df = pl.DataFrame(lines)
    totals = ln_df.group_by("po_number").agg(pl.col("line_amount").sum().round(2).alias("t"))
    total_of = dict(zip(totals["po_number"], totals["t"], strict=False))
    terms = {s["supplier_id"]: s["payment_terms_days"] for s in sup}

    # ---- invoices and payments (cut off at the end of the timeline) -----------------------------------
    r = rng(seed, tenant, "invoice")
    invs: list[dict[str, Any]] = []
    pays: list[dict[str, Any]] = []
    lag = min(1.0, days / 120)  # delays shrink on short timelines so the cut-off tail is not empty
    inv_no = 0
    for po in pos:
        if r.random() >= 0.85:  # invoices exist for 85% of POs
            continue
        inv_date = po["ordered_on"] + timedelta(days=max(1, round(r.randint(3, 20) * lag)))
        if inv_date > end:
            continue
        var = r.choice([-1, 1]) * r.uniform(0.01, 0.08) if r.random() < 0.15 else 0.0
        net = round(total_of[po["po_number"]] * (1 + var), 2)
        tax = round(net * 0.12, 2)
        gross = round(net + tax, 2)
        inv_no += 1
        number = f"{pfx}-INV-{inv_no:06d}"
        row = {
            "invoice_number": number,
            "po_number": po["po_number"],
            "supplier_id": po["supplier_id"],
            "invoice_date": inv_date,
            "due_date": inv_date + timedelta(days=terms[po["supplier_id"]]),
            "net_amount": net,
            "tax_amount": tax,
            "gross_amount": gross,
            "paid_on": None,
            "paid_amount": None,
        }
        if r.random() < 0.90:
            paid = inv_date + timedelta(days=max(0, round(r.gauss(28, 10) * lag)))
            if paid <= end:
                two = tenant == "buildright" and r.random() < 0.08
                if two:
                    p1 = round(gross * r.uniform(0.3, 0.7), 2)
                    p2d = min(end, paid + timedelta(days=max(1, round(r.randint(3, 15) * lag))))
                    for k, (amt, pd_) in enumerate([(p1, paid), (round(gross - p1, 2), p2d)], 1):
                        pays.append(
                            {
                                "payment_id": f"{pfx}-PAY-{inv_no:06d}-{k}",
                                "invoice_number": number,
                                "paid_on": pd_,
                                "amount": amt,
                                "method": r.choice(["bank_transfer", "check", "e_wallet", "cash"]),
                            }
                        )
                    row["paid_on"] = p2d
                else:
                    pays.append(
                        {
                            "payment_id": f"{pfx}-PAY-{inv_no:06d}-1",
                            "invoice_number": number,
                            "paid_on": paid,
                            "amount": gross,
                            "method": r.choice(["bank_transfer", "check", "e_wallet", "cash"]),
                        }
                    )
                    row["paid_on"] = paid
                row["paid_amount"] = gross
        invs.append(row)

    po_df = po_df.with_columns(pl.col("ordered_on").cast(pl.Date))
    return {
        "supplier": pl.DataFrame(sup),
        "supplier_variant": pl.DataFrame(variants),
        "item": pl.DataFrame(items),
        "purchase_order": po_df,
        "po_line": ln_df,
        "invoice": pl.DataFrame(invs, schema_overrides={"paid_on": pl.Date, "paid_amount": pl.Float64})
        if invs
        else pl.DataFrame(),
        "payment": pl.DataFrame(pays) if pays else pl.DataFrame(),
    }
