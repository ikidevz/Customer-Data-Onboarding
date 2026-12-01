"""Starter header synonyms (section 7.7), extended with the supplier and nested-JSON fields the tenants need."""

from __future__ import annotations

from src.parse.common import snake

SYNONYMS: dict[str, list[str]] = {
    "po_number": ["po no", "po no.", "po num", "po_num", "po number", "po id", "po_id"],
    "ordered_on": ["po date", "po_date", "ordered at", "order date"],
    "supplier_name": ["supplier name", "vendor name", "vendor_nm", "vendor", "supplier"],
    "supplier_tax_id": ["supplier tin", "tin", "tax id", "tax_id", "vendor tax id"],
    "supplier_code": ["vendor_cd", "vendor cd", "vendor id", "vendor_id", "supplier code"],
    "sku": ["item code", "item_sku", "sku"],
    "description": ["description", "item_desc", "item name"],
    "quantity": ["qty", "quantity"],
    "unit": ["unit", "uom"],
    "unit_price": ["unit price", "unit price (php)", "unit_cost", "unitprice"],
    "line_amount": ["line amount", "line amount (php)", "line_total"],
    "status": ["status", "order status"],
    "requested_by": ["requested by", "buyer", "buyer_id", "requester"],
    "requested_by_name": ["requested by name", "requester name"],
    "requested_by_email": ["requested by email", "requester email"],
    "invoice_number": ["invoice no.", "invoice no", "inv_num", "invoice id"],
    "invoice_date": ["invoice date", "inv_date", "issued at"],
    "due_date": ["due date", "due_dt", "due at"],
    "gross_amount": ["gross amount", "gross"],
    "tax_amount": ["vat", "tax"],
    "net_amount": ["net amount", "net"],
    "paid_on": ["paid_dt", "paid at", "payment date"],
    "paid_amount": ["paid_amt", "amount paid", "paid amount"],
    "payment_id": ["payment ref", "payment id"],
    "method": ["method", "payment method"],
    "notes": ["notes", "note", "remarks"],
    "contact_name": ["contact", "contact name"],
    "contact_email": ["email", "contact email"],
    "contact_phone": ["phone", "contact phone"],
}
# Supplier master: a bare `id` / `name` means the supplier
SUPPLIER_EXTRA = {"supplier_code": ["id"], "supplier_name": ["name"], "supplier_tax_id": ["tax_id", "tin"]}

UNIT_VARIANTS = {
    "pcs": ["pcs", "pc", "piece", "pcs."],
    "box": ["box", "bx", "box."],
    "kg": ["kg", "kgs", "kilo"],
    "liter": ["l", "ltr", "liter", "lt"],
    "bag": ["bag", "bg"],
    "set": ["set"],
    "roll": ["roll", "rl"],
}
STATUS_MAPS = {
    "buildright": {"For Approval": "draft", "Approved": "approved", "Delivered": "received", "Cancelled": "cancelled"},
    "fiestafoods": {"A": "approved", "P": "partially_received", "R": "received", "X": "cancelled"},
    "northfield": {"pending": "draft", "approved": "approved", "fulfilled": "received", "cancelled": "cancelled"},
}

TYPES = {  # canonical field -> column type
    "ordered_on": "date",
    "invoice_date": "date",
    "due_date": "date",
    "paid_on": "date",
    "quantity": "decimal",
    "unit_price": "decimal",
    "line_amount": "decimal",
    "gross_amount": "decimal",
    "tax_amount": "decimal",
    "net_amount": "decimal",
    "paid_amount": "decimal",
}
REQUIRED = {
    "purchase_order": {"po_number", "ordered_on", "supplier_name", "sku", "quantity", "unit", "unit_price"},
    "invoice": {"invoice_number", "invoice_date", "net_amount", "gross_amount"},
    "payment": {"payment_id", "invoice_number", "paid_on", "paid_amount"},
    "supplier": {"supplier_name"},
}
KEYS = {
    "purchase_order": ["po_number"],
    "invoice": ["invoice_number"],
    "payment": ["payment_id"],
    "supplier": ["supplier_code"],
}


def index(entity: str | None = None) -> dict[str, str]:
    """snake-cased synonym -> canonical field."""
    idx: dict[str, str] = {}
    tables = [SYNONYMS] + ([SUPPLIER_EXTRA] if entity == "supplier" else [])
    for table in tables:
        for canon, syns in table.items():
            idx[snake(canon)] = canon
            for s in syns:
                idx[snake(s)] = canon
    return idx
