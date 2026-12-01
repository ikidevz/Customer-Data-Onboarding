# 3. Access model

| Role | platform | bronze_t | silver_t | silver_t.reject | gold_t |
|---|---|---|---|---|---|
| `onboarding_engineer` | owner | owner | owner | owner | owner |
| `customer_success` | read | **none** | read | **none** (raw payload) | read |
| `tenant_reader_t` | none | none | none | none | read (own tenant only) |

Privileges are real PostgreSQL GRANTs. ``python3 onboard.py init`` connects **as each role** and proves the forbidden reads fail with `permission denied` (16 checks per tenant), and rule M6 re-runs them. New tables inherit grants through `ALTER DEFAULT PRIVILEGES`.

AWS side: the tenant boundary on S3 is the key prefix `gold/<tenant>/` and one Glue database per tenant. IAM policies per tenant are a documented next step; they are not created or tested here.
