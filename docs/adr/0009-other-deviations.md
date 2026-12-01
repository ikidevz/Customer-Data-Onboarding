# ADR 0009: smaller deviations from the blueprint

| Topic | Blueprint | Here | Why |
|---|---|---|---|
| Vendor file name (T2) | `FF_VENDORS.csv` | `FF_VENDORS_<YYYYMM>.csv` | same name with new content would collide in landing |
| Re-sent files | same file again | `<name>_resend.csv`, identical bytes | exercises checksum de-duplication |
| Aging `as_of_date` | date of newest file received | newest business date in silver | fixture files arrive "today", which would make every invoice 90+ days overdue |
| Orphan payments | held for `grace_runs` runs | held while their file is among the newest `grace_runs` files, then rejected | a run counter would break idempotency |
| Invoices in T2/T3 files | n/a | an invoice appears in the file of its latest event (issue or payment) | gives the derived-payment path real data |
| Mixed-key days (T3) | n/a | re-sent old documents keep old key names, so a renamed day can contain both spellings | realistic; no column is "missing", so no rename event |
| `07` script name | `07_conform_to_silver.py` | same | |
| Spikes S1-S6, source-swap drill O10, 12-month `demo`/`stress` runs | in scope | **not done** | see README status table |
