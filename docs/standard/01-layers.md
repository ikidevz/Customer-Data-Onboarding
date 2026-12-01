# 1. The four layers (and the two we do not use)

| Layer | Holds | Never holds | Who reads it |
|---|---|---|---|
| **Landing** | The customer's file, byte for byte, plus checksum and manifest row. S3 bucket `onboarding-<env>-landing` (or the `landing/` folder). | Anything parsed or changed. | Pipeline only. |
| **Bronze** `bronze_<tenant>` | Source-aligned text with file and row lineage. Nothing is cleaned. Retention: 30 days (`bronze_retention_days`), then it is conformed or it is an alert. | Business logic, typed values, masked values. | Engineer only. |
| **Silver** `silver_<tenant>` | One canonical procurement model reused by every tenant (supplier, item, purchase order, line, invoice, payment, reject). Typed, deduplicated, matched, **masked**. | Aggregates, facts, anything customer-specific. | Engineer, customer success (not the raw `reject` table). |
| **Gold** `gold_<tenant>` | Certified marts and the data-quality scorecard. | Raw or unmasked data; anything with a caveat. | Engineer, customer success, **the tenant's own reader role**. |
| ~~Platinum~~ / ~~Semantic~~ | Not used. One consumption surface: the generated scorecard. | | |

Enforced by rules M2, M3, M4, M5 (see `docs/standard/05-ten-mistakes.md`).
