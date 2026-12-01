# 2. Naming

* **Environment is the database**: `onboarding_dev`, `onboarding_test`, `onboarding_prod`. Never part of a schema name.
* **Schemas** are `<layer>_<tenant>` (layer first): `bronze_buildright`, `silver_fiestafoods`, `gold_northfield`. The only other schemas are `platform` and `sandbox_<name>`.
* **Tables**: `dim_`, `fct_`, `agg_` in gold; canonical entity names in silver (never customer or source-column names); `<source>_raw` in bronze.
* **Roles**: `onboarding_engineer`, `customer_success`, `tenant_reader_<tenant>`, `platform_admin`.
* **AWS resources**: `<prefix>-<env>-<purpose>` (`onboarding-dev-landing`, `onboarding-dev-alerts`, `/onboarding/dev`, `onboarding/dev/config`).
* **One place builds names**: `Settings.schema_name()` and friends in `src/settings.py`, driven by `config/standard.toml`.

Enforced by rule M7.
