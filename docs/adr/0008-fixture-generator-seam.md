# ADR 0008: IkiDataGenerator is not published, so the truth generator is a stand-in

`src/simulation/provider.py` is the single seam: every value (company names, people, e-mails, phones, tax IDs, SKUs, sentences) comes from it through explicit seeded `random.Random` streams. Replace that file to use IkiDataGenerator; nothing else changes. Everything is seeded `(seed, tenant, entity)`, so one tenant regenerates alone.
Timeline delays shrink on short timelines (`min(1, days/120)`) so the cut-off tail of `dev` (15 days for Northfield) still has invoices and payments.
