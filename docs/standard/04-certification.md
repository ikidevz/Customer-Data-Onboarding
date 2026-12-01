# 4. Gold admission and certification (checklist)

A table may live in a gold schema only when its registry entry says `certification = certified`, which requires **all** of:

1. Grain in one sentence, an owner role and a steward.
2. A business-language description.
3. A passing reconciliation to silver and sanity bounds (checks G-01, G-02, G-03).
4. A monitored freshness SLA (`freshness_sla_hours`).
5. No personal data (`contains_pii = false`).
6. At least one named consumer.
7. A one-line "how to use it" example (`how_to_use`).
8. An empty `caveats` field. A table that needs a caveat stays in silver or a sandbox.

Checks G-05 (script 09) and rule M5 (script 11) enforce it. Certification is a pull request that edits `config/registry/table_registry.toml`, so the review is visible.
