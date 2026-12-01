# Runbook: onboard a new customer (tenant)

1. **Declare it.** Add a `[[tenant]]` block to `config/tenants.toml` (format `xlsx|csv|ndjson`, date convention, separators, encoding, timezone, cadence) and set `enabled = true`. If it is a new source system, add it to `config/standard.toml` `[sources].declared`.
2. **Provision.** `python3 onboard.py init` — creates `bronze_/silver_/gold_<tenant>`, the `tenant_reader_<tenant>` role and proves isolation. Expect "privilege check passed (N of N)".
3. **Get the customer's sample files** into `data/incoming/<tenant>/` (the two oldest deliveries are enough).
4. **Profile.** `python3 onboard.py profile` and read `data/profiles/<tenant>.md`: header rows, merged headers, hidden sheets, encoding, date evidence, null tokens, number formats.
5. **Draft.** `python3 onboard.py draft` writes `config/mappings/<tenant>.yaml`. Review every column: target, type, `required`, `unit_map`, `status_map`, contract. Fix by editing the YAML (no code). Unmapped columns are fine if nothing downstream needs them.
6. **Approve.** Set `status: approved`, `approved_by`, `approved_on`. Nothing is processed before this. For a later version (v2+) add `adr:` pointing at the decision record (rule M9).
7. **Run.** `python3 onboard.py run-all`. A tenant that blocks stops alone; the message says why.
8. **If drift blocks** (`06`): additive columns pass; renamed columns need an entry in `config/approvals.toml` (`[[drift]] tenant, entity, kind="rename", column, candidate, approved_by, approved_on`); a removed required column or a type change means talk to the customer. Re-run `06`, then `07`.
9. **If suppliers are in review**: confirm and add `[[merge]] tenant, alias, supplier_canonical, approved_by, approved_on`, re-run `07`.
10. **Hand over.** `data/reports/<tenant>.html` (and the reports bucket) is the customer-facing scorecard; the tenant reader role reads `gold_<tenant>` only.

Quarantined files (empty, truncated, corrupt) alert after `unresolved_alert_days` (B-02, M1): ask the customer to resend.
