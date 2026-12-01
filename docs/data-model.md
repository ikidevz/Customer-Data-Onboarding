# Data model

## Silver (canonical, same for every tenant) — `silver_<tenant>`
`supplier(supplier_key PK, canonical_name, tax_id_hash, contact_name_masked, contact_email_hash, contact_phone_masked, payment_terms_days, first_seen_on)` ·
`supplier_alias(alias PK, normalized_alias, supplier_key, match_decision, score, first_seen_file_id)` ·
`item(item_key PK, sku UNIQUE, name, category, canonical_unit, first_seen_on)` · `uom_map(raw_unit PK, canonical_unit, source, status, approved_by)` ·
`purchase_order(po_number PK, supplier_key, ordered_on, status, requested_by_masked, notes_masked, currency, total_amount)` ·
`po_line(po_number, line_no PK, item_key, quantity numeric(14,3), unit, unit_price numeric(14,4), line_amount numeric(14,2))` ·
`invoice(invoice_number PK, po_number, supplier_key, invoice_date, due_date, net_amount, tax_amount, gross_amount, paid_on, paid_amount)` ·
`payment(payment_id PK, invoice_number, paid_on, amount, method, is_derived)` · `reject(reject_id, entity, source_file_id, source_row_number, reason_code, reason_detail, payload jsonb, status held|rejected)`.
All tables except `uom_map` and `reject` carry `_batch_id, _source_file_id, _source_row_number, _mapping_version, _row_hash, _processed_at`.
Reject codes: `R001_NULL_REQUIRED, R002_BAD_DATE, R003_BAD_NUMBER, R004_UNKNOWN_CODE, R005_ORPHAN_REFERENCE, R006_DUPLICATE_CONFLICT`.

## Gold — `gold_<tenant>`
`dim_date, dim_supplier, dim_item, fct_po_line, fct_invoice, agg_spend_supplier_month, agg_po_invoice_variance, agg_price_variance_item, agg_payment_aging, data_quality_scorecard`.
Scorecard families: Completeness, Structure, Parsing, Quality, Matching, Reconciliation, Privacy.

## Platform — `platform`
`tenant, contract_registry, mapping_spec, file_manifest, run_ledger, dq_results, drift_events, match_decision, table_registry, lineage, standard_lint_results`.
`file_manifest.parse_stats` (jsonb, added to the blueprint) stores rows read / excluded / columns per bronze table so check B-01 and the scorecard need no re-parse.

The generated, column-level version is `docs/data-catalog.md` (script 11).
