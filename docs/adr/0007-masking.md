# ADR 0007: masking with Iki_PII_Masker, and where it does not apply

* `hmac` (e-mails, tax IDs) and `partial` (phones, last 3 kept) come from Iki_PII_Masker through `StrategyFactory`; e-mails are lower-cased and tax IDs reduced to alphanumerics first so formatting variants hash identically.
* **Fake names are derived by us** (HMAC of salt + seed + value picks a first and last name). The library's `fake` strategy gave the same input different outputs within one run and across runs, which breaks idempotency (O3) and order independence (O4).
* Free text (`notes`) uses value-based detection with typed placeholders `[PHONE]`, `[EMAIL]`; the library's `redact` strategy would blank the whole note. Names written inside free text are **not** detected (documented limit).
* Verification (S-05): regex pass + the library's `detect_pii_by_value` + exact canary search. Spike S2 (detector recall on 1,000 planted values) has not been run.
* `silver.reject` keeps the original row for debugging, so it is engineer-only.
