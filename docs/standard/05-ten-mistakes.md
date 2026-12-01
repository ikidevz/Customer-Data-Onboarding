# 5. The ten repeatable mistakes, as rules (`python3 onboard.py standard`)

| Rule | Mistake | What the rule checks | Seeded violation (test) |
|---|---|---|---|
| M1 | Bronze as permanent unresolved storage | Every bronze table has retention; no conformed bronze row past the window; no quarantined/blocked file older than `unresolved_alert_days` | an unresolved quarantined file |
| M2 | Bronze organised by domain | `bronze_<tenant>` only, for a tenant in `tenants.toml` | `bronze_procurement` |
| M3 | Source-system thinking through gold | Canonical names in silver/gold; no gold table reads bronze (lineage) | gold lineage reading bronze |
| M4 | Everything in silver | Silver kinds are entity/history/reference/reject; no `agg_/fct_/dim_` | `agg_spend` in silver |
| M5 | Everything called gold | Every gold table passes the certification checklist | a `candidate` gold table; a caveat; PII |
| M6 | Raw layers for analysts | Real privileges (tests run as each role) | reader with silver access |
| M7 | Mixed naming | `<layer>_<tenant>`, environment = database | `gold_dev_buildright` |
| M8 | No ownership | Owner and steward on every pattern; registry = live tables for every enabled tenant | table without owner |
| M9 | Governance afterthought | Masking entry for each PII column; lineage row for each silver/gold table; ADR reference for mapping versions above 1 | PII column with no masking entry |
| M10 | Semantic output on untrusted data | Semantic objects read certified gold only | semantic view reading silver |

The archived suite (`bin/customer-data-onboarding/tests/integration/test_standard.py`) proves each rule passes on the real warehouse and fails on its seeded violation.
