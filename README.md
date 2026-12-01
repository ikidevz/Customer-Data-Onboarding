# Customer Data Onboarding

![Main Logo](./assets/image.png)

A multi-customer procurement data platform. It takes the purchase-order, invoice and payment exports that different customers send in different formats
(Excel, legacy CSV, nested JSON), turns every one of them into **one canonical, privacy-safe model** on PostgreSQL, proves the result against known truth, and
hands each customer a data-quality scorecard. AWS services (S3, SQS, SNS, Secrets Manager, CloudWatch Logs, Glue, Athena) run locally on the
[Floci](https://floci.io/aws/) emulator.

Everything is run the classic way: `python3 onboard.py <command>`.

## Contents

1. [Overview](#1-overview)
2. [Architecture](#2-architecture)
3. [Technology stack](#3-technology-stack)
4. [Getting started](#4-getting-started)
5. [Command reference](#5-command-reference)
6. [Configuration](#6-configuration)
7. [Repository map](#7-repository-map)
8. [Data model](#8-data-model)
9. [Data quality and governance](#9-data-quality-and-governance)
10. [Design decisions](#10-design-decisions)
11. [Operations and recovery](#11-operations-and-recovery)
12. [Infrastructure (Terraform)](#12-infrastructure-terraform)
13. [Security](#13-security)
14. [Project status and limitations](#14-project-status-and-limitations)
15. [Troubleshooting](#15-troubleshooting)
16. [License and acknowledgements](#16-license-and-acknowledgements)

---

## 1. Overview

Every new customer sends procurement data in a different shape. Onboarding each one by hand is slow, and silent mistakes (a swapped day and month, one supplier
counted three times, a phone number that leaks into a report) are expensive. This project onboards a customer **by configuration, not new code**: profile their files,
review a drafted mapping, approve it, run the pipeline. Every decision is recorded and the customer gets a plain-language scorecard.

Three customers are **simulated** (seeded, reproducible, with 18 kinds of injected mess) so the whole thing can be run and measured without any real data:

| Customer      | Format                  | What makes it hard                                                                                                                        |
| ------------- | ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `buildright`  | Monthly Excel workbooks | 3 to 5 title rows, merged two-level header, subtotal rows, hidden sheet, dates as serial numbers and as text, a column renamed in month 3 |
| `fiestafoods` | Weekly legacy CSV       | `;` delimiter, decimal comma, cp1252 / UTF-8 mix, mojibake, `N/A` and `-` as null, day and month swapped in one file, whole files re-sent |
| `northfield`  | Daily NDJSON            | nested item arrays, `+08:00` / `Z` / `-05:00` timestamps, a renamed key, empty arrays, repeated documents                                 |

What the platform does for each of them:

| Capability                                                                                               | Where                                                   |
| -------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| Parse Excel, CSV and nested JSON into text tables that keep the original file and row number             | `src/parse/`                                            |
| Draft a mapping and contract from the files; nothing runs until a person approves it                     | `src/mapping/`, `config/mappings/`                      |
| Detect schema drift (new, removed, renamed, retyped columns) and stop until a person decides             | `src/contracts/`, `config/approvals.toml`               |
| Build one canonical model: typed, de-duplicated, supplier identities matched, rejects kept with a reason | `src/conform/`                                          |
| Mask personal data at silver and prove no planted canary value survives                                  | `src/conform/masking.py`, `config/masking_profile.yaml` |
| Publish ten certified gold marts and a customer scorecard                                                | `src/quality/`, `src/report/`                           |
| Isolate every customer with real PostgreSQL roles and prove it by connecting as each role                | `src/steps/init.py`, `src/standard/privileges.py`       |
| Enforce the architecture standard as ten lint rules on the live database                                 | `src/standard/`                                         |
| Compare the result with the truth and the defect ledger (the oracle)                                     | `src/simulation/reconcile.py`                           |
| Land files in S3, publish alerts, read secrets, mirror the run ledger, export gold to Glue and Athena    | `src/aws/`                                              |

---

## 2. Architecture

```mermaid
flowchart LR
    C[("Customer files<br/>xlsx · csv · ndjson")] -->|drop| I["data/incoming/&lt;tenant&gt;"]
    I -->|"04 land<br/>sha256 + manifest"| L[("Landing<br/>S3 or data/landing")]
    L -->|"05 parse<br/>text + lineage"| B[("bronze_&lt;tenant&gt;")]
    B -->|"06 contracts<br/>drift policy"| G1{{"approved?"}}
    G1 -- "no: BLOCKED" --> H["person decides<br/>config/approvals.toml"]
    H --> G1
    G1 -- yes --> S[("silver_&lt;tenant&gt;<br/>typed · matched · masked")]
    B -->|"07 conform"| S
    S -->|"08 checks"| Q["platform.dq_results"]
    S -->|"09 publish"| GO[("gold_&lt;tenant&gt;<br/>certified marts")]
    GO -->|"10 report"| R["scorecard.html"]
    GO -->|"12 optional"| X[("S3 NDJSON + Glue + Athena")]
    GO -.->|"tenant_reader_&lt;tenant&gt;"| T(("Customer"))
```

Each customer (tenant) runs the stages independently: one that is blocked stops alone and the others carry on.

| Layer                        | Holds                                                                                            | Who reads it                                             |
| ---------------------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------- |
| **Landing**                  | The customer's file byte for byte, with checksum and manifest row (S3 bucket or `data/landing/`) | the pipeline                                             |
| **Bronze** `bronze_<tenant>` | Source-aligned text with file and row lineage; nothing cleaned                                   | engineer only                                            |
| **Silver** `silver_<tenant>` | One canonical procurement model for every tenant: typed, de-duplicated, matched, **masked**      | engineer, customer success (not the raw `reject` table)  |
| **Gold** `gold_<tenant>`     | Certified marts and the scorecard                                                                | engineer, customer success, the tenant's own reader role |
| **Platform** `platform`      | Manifest, run ledger, drift events, DQ results, match decisions, registry, lineage               | engineer, customer success (read)                        |

More diagrams (roles, AWS layer, code layout, invariants): [docs/architecture.md](docs/architecture.md).

---

## 3. Technology stack

| Concern                | Technology                                                                                                   |
| ---------------------- | ------------------------------------------------------------------------------------------------------------ |
| Language               | Python 3.11 or newer, run with `python3`                                                                     |
| Warehouse              | PostgreSQL 16 (Docker Compose), accessed with `psycopg` 3                                                    |
| Configuration          | TOML and YAML files, `pydantic` and `pydantic-settings` (environment variables override files)               |
| File parsing           | `openpyxl` (Excel), `csv` + `charset-normalizer` (CSV), `json` (NDJSON), `ftfy` (mojibake repair)            |
| Matching and data      | `rapidfuzz` (supplier similarity), `polars` + `pyarrow` (simulation data)                                    |
| Privacy                | `Iki_PII_Masker` (HMAC and partial masking, value-based detection)                                           |
| Reports                | `Jinja2` (autoescaped static HTML)                                                                           |
| AWS (local)            | Floci emulator on `localhost:4566`; `boto3` for S3, SQS, SNS, Secrets Manager, CloudWatch Logs, Glue, Athena |
| Infrastructure as code | Terraform (AWS provider 5.x), optional                                                                       |
| Orchestration          | none: plain numbered stage scripts and one command-line entry point                                          |

---

## 4. Getting started

### 4.1 Prerequisites

- Python 3.11 or newer, with `venv` and `pip`
- Docker with the Compose plugin (PostgreSQL and Floci run as containers)
- Optional: Terraform 1.6 or newer, `psql` and the AWS CLI for inspecting results

### 4.2 Install

```bash
git clone <repository-url> customer-data-onboarding
cd customer-data-onboarding

python3 -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
python3 onboard.py install             # pip install -r requirements.txt
cp .env.example .env                   # dummy local values only
python3 onboard.py check               # Python, packages, config files, Docker, service ports
```

`check` prints one line per item and exits 1 if something is missing, with the command that fixes it. Before `up`, the PostgreSQL and Floci lines show `[XX]`: that is expected.

### 4.3 Start the stack

```bash
python3 onboard.py up                  # docker compose up -d --wait   (PostgreSQL + Floci)
python3 onboard.py status              # postgres: healthy, floci: running
```

No Docker for AWS? Set `ONBOARDING_AWS__ENABLED=false` in `.env`. Landing and reports then use local folders and the pipeline is otherwise unchanged
(skip `aws bootstrap` and stage 12).

### 4.4 Run the pipeline for the first customer

Only `buildright` is enabled by default (`config/tenants.toml`).

```bash
python3 onboard.py aws bootstrap       # buckets, queues, topic, secret, log group on Floci
python3 onboard.py init                # roles, schemas, grants; proves each role's isolation
python3 onboard.py simulate all        # generate the customer's messy files into data/incoming/
python3 onboard.py profile             # what is in these files?
python3 onboard.py draft               # writes config/mappings/buildright.yaml
```

Expected output of the last four:

```text
[01_create_tenants] buildright: Tenant buildright ready; privilege check passed (14 of 14).
[simulate truth] buildright: supplier=30, supplier_variant=80, item=120, purchase_order=600, po_line=2304, invoice=474, payment=370
[simulate inject] buildright: delivered 4 files to data/incoming/buildright (0 corrupted, 0 re-sent); 40 ledger rows, 0 canaries; defects ON
[02_profile_exports] buildright: Profile written: workbook with 4 sheets (1 hidden), header on row 6, 2 header row(s) (4 merged ranges).
[03_draft_mappings] buildright: Draft mapping v1 written to buildright.yaml: 29 columns, 26 exact, 0 fuzzy, 3 unmapped.
```

**The human step.** Open `config/mappings/buildright.yaml`, review every column, then set:

```yaml
status: approved
approved_by: your-name
approved_on: 2026-11-20
```

```bash
python3 onboard.py run-all             # stages 04 to 10, then the standard check (11)
```

The first run stops on purpose. The customer renamed a column in March:

```text
[06_check_contracts] buildright: BLOCKED - 2 drift events need a decision (2 rename candidates need an entry in config/approvals.toml, 0 are blocking). First: BuildRight_Procurement_2026-03.xlsx: rename_candidate cost_code -> cost_centre
```

Approve the rename by adding this block to `config/approvals.toml` (a ready example is in `config/approvals.example.toml`), then run again:

```toml
[[drift]]
tenant = "buildright"
entity = "purchase_order"
kind = "rename"
column = "cost_code"
candidate = "cost_centre"
approved_by = "your-name"
approved_on = "2026-11-20"
```

```bash
python3 onboard.py run-all
```

```text
[04_land_files] buildright: 0 files landed, 4 duplicates, 0 quarantined.
[06_check_contracts] buildright: 5 drift events: 2 approved, 2 warned, 1 accepted.
[07_conform_to_silver] buildright: Silver built: 600 POs, 2,304 lines, 474 invoices, 370 payments; 30 suppliers (0 pending review); 0 rejects.
[08_run_quality_checks] buildright: Checks: 11 passed, 0 failed, 0 warnings.
[09_publish_gold] buildright: Gold published: 10 tables; checks passed.
[10_write_customer_reports] buildright: Report written: data/reports/buildright.html
[11_check_standard] 10 rules checked, 0 violations.
```

(With AWS on, the report line also names the S3 object.) Every stage is safe to re-run: the second run lands 0 files because the checksums are already known.

### 4.5 Check the result against the truth

```bash
python3 onboard.py simulate reconcile
# == buildright: PASS
#   [ok] row recovery: purchase_order: 1.0 (target >= 0.995) 600/600; extras 0
#   [ok] amount reconciliation: values outside 0.01: 0 (target 0) 4066 values compared
#   [ok] supplier match precision: 1.0 ... recall: 1.0
```

### 4.6 Look at the results

- Customer scorecard: `data/reports/buildright.html` (a sample is in `docs/assets/sample-report.html`).
- As the customer: `psql -h localhost -U tenant_reader_buildright onboarding_dev` (password `dev-only-role`), then
  `SELECT * FROM gold_buildright.data_quality_scorecard;`. Reading `silver_buildright` or another tenant's gold fails with `permission denied`.
- Data catalog (generated by stage 11): `docs/data-catalog.md`.
- Run history: `SELECT * FROM platform.run_ledger ORDER BY run_id DESC;`.

### 4.7 The other two customers

Set `enabled = true` for `fiestafoods` and `northfield` in `config/tenants.toml`, then repeat `init`, `simulate all`, `profile`, `draft`, approve their mappings, `run-all`.
Their renamed columns need the entries in `config/approvals.example.toml`. Expect: each quarantines one truncated file (`FF_INV_202605.csv`,
`northfield_20260118.ndjson`) and keeps going; Northfield rejects 11 purchase orders with empty item arrays (`R001`), which the defect ledger explains.

---

## 5. Command reference

`python3 onboard.py [-v] [--tenant CODE] <command> [options]`. Run `python3 onboard.py -h` for the list and `python3 onboard.py <command> -h` for options.

### 5.1 Environment commands (standard library only, work before `install`)

| Command                              | What it does                                                                                                       |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| `install`                            | `pip install -r requirements.txt` into the current interpreter                                                     |
| `check`                              | checks Python version, packages, config files, `docker`, and the PostgreSQL and Floci ports; exit 1 on any problem |
| `up [--no-wait]`                     | `docker compose up -d --wait`                                                                                      |
| `down [-v]`                          | `docker compose down` (`-v` also deletes the database volume)                                                      |
| `status`                             | `docker compose ps`                                                                                                |
| `logs [postgres\|floci]`             | follow container logs                                                                                              |
| `stage <id>`                         | run one numbered stage script, for example `stage 04` or `stage land`                                              |
| `tf <action> [--var-file F] [--yes]` | Terraform in `infra/terraform`: `init fmt validate plan apply destroy output`; `floci.tfvars` by default           |

### 5.2 Pipeline commands

| Command                                          | Stage    | What it does                                                                              | Script                                 |
| ------------------------------------------------ | -------- | ----------------------------------------------------------------------------------------- | -------------------------------------- |
| `init`                                           | 01       | database, roles, schemas, grants, privilege proof                                         | `scripts/01_create_tenants.py`         |
| `profile`                                        | 02       | describe each tenant's sample files                                                       | `scripts/02_profile_exports.py`        |
| `draft`                                          | 03       | draft mapping and contract; never overwrites an approved mapping                          | `scripts/03_draft_mappings.py`         |
| `land`                                           | 04       | immutable copy, checksum, manifest, de-duplication                                        | `scripts/04_land_files.py`             |
| `parse`                                          | 05       | files to bronze (text + lineage); unreadable files are quarantined                        | `scripts/05_parse_to_bronze.py`        |
| `contracts`                                      | 06       | compare headers with the contract, apply the drift policy                                 | `scripts/06_check_contracts.py`        |
| `conform`                                        | 07       | bronze to canonical silver: matching, masking, rejects                                    | `scripts/07_conform_to_silver.py`      |
| `quality`                                        | 08       | checks L-01, B-01..03, C-01, S-01..06                                                     | `scripts/08_run_quality_checks.py`     |
| `gold`                                           | 09       | marts, checks G-01..05, scorecard                                                         | `scripts/09_publish_gold.py`           |
| `report`                                         | 10       | customer-facing HTML scorecard                                                            | `scripts/10_write_customer_reports.py` |
| `standard`                                       | 11       | ten lint rules on the live warehouse; writes the catalog                                  | `scripts/11_check_standard.py`         |
| `aws publish-gold`                               | 12       | gold to S3 (NDJSON), Glue tables, a sample Athena query                                   | `scripts/12_publish_gold_to_aws.py`    |
| `aws bootstrap`                                  | 00       | create buckets, queues, topic, secret, log group (idempotent)                             | `scripts/00_bootstrap_aws.py`          |
| `run-all`                                        | 04 to 11 | everything; a blocked tenant stops alone                                                  | `scripts/run_all.py`                   |
| `reset [--hard]`                                 | –        | drop warehouse objects and local data; `--hard` also deletes mappings and simulation data | `scripts/reset_everything.py`          |
| `simulate truth\|render\|inject\|reconcile\|all` | –        | generate the customers and run the oracle                                                 | –                                      |

Three equivalent ways to run any stage:

```bash
python3 onboard.py land
python3 scripts/04_land_files.py
python3 -m src land                      # from the repository root
```

Global options: `-v` debug logging; `--tenant CODE` limits a pipeline command to one enabled tenant (`python3 onboard.py --tenant buildright conform`).
Exit codes of pipeline commands: `0` ok, `1` a tenant is blocked, `2` a step failed.

---

## 6. Configuration

Reviewed configuration lives in `config/`; generated data lives in `data/` (git-ignored). Precedence, highest first: **environment variables** (`ONBOARDING_*`, nested
keys with `__`, for example `ONBOARDING_AWS__ENABLED`), then `.env`, then `config/settings.toml`.

### 6.1 `config/settings.toml`

| Key                                                                  | Default                                                        | Meaning                                                                         |
| -------------------------------------------------------------------- | -------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `environment`                                                        | `dev`                                                          | `dev`, `test` or `prod`; becomes the database name `onboarding_<env>`           |
| `scale_profile`                                                      | `dev`                                                          | `dev`, `demo` or `stress` (table below)                                         |
| `seed`                                                               | `20260302`                                                     | seeds the simulator; same seed, same files                                      |
| `rule_version`                                                       | `1`                                                            | recorded with every supplier match decision                                     |
| `match_auto_threshold` / `match_review_threshold`                    | `92` / `85`                                                    | similarity at or above 92 merges; 85 to 92 goes to review                       |
| `match_scorer`                                                       | `token_sort_ratio`                                             | or `token_set_ratio` (see ADR 0006)                                             |
| `tolerance_amount`                                                   | `0.01`                                                         | money tolerance in reconciliation                                               |
| `po_match_tolerance_pct`                                             | `1.0`                                                          | purchase order versus invoice match tolerance                                   |
| `grace_runs`                                                         | `2`                                                            | a payment whose invoice is missing is held while its file is among the newest N |
| `landing_retention_days`, `bronze_retention_days`                    | `90`, `30`                                                     | retention windows                                                               |
| `unresolved_alert_days`                                              | `3`                                                            | a quarantined file older than this raises B-02 and M1                           |
| `profile_sample`, `profile_sample_size`                              | `oldest`, `2`                                                  | which files `profile` and `draft` learn from                                    |
| `masking_salt`                                                       | `dev-only-salt`                                                | HMAC salt (dummy; override in `.env`)                                           |
| `db_host`, `db_port`, `db_user`, `db_password`, `role_password`      | `localhost`, `5432`, `onboarding`, `dev-only`, `dev-only-role` | dummy local credentials                                                         |
| `inject_defects`                                                     | `auto`                                                         | `auto` is on in dev and test, off in prod                                       |
| `log_level`                                                          | `INFO`                                                         | log level                                                                       |
| `[aws] enabled`                                                      | `true`                                                         | `false` runs everything on local folders                                        |
| `[aws] endpoint_url`, `region`, `access_key_id`, `secret_access_key` | `http://localhost:4566`, `us-east-1`, `test`, `test`           | Floci; blank endpoint means real AWS                                            |
| `[aws] use_secrets`                                                  | `false`                                                        | read the salt and passwords from Secrets Manager                                |
| `[aws] bucket_prefix`                                                | `onboarding`                                                   | prefix of every AWS resource name                                               |

### 6.2 Scale profiles (per tenant)

| Profile  | Suppliers | Items | Purchase orders | Invoices | Months / weeks / days of files |
| -------- | --------- | ----- | --------------- | -------- | ------------------------------ |
| `dev`    | 30        | 120   | 600             | 500      | 4 / 8 / 15                     |
| `demo`   | 150       | 800   | 6,000           | 5,000    | 12 / 26 / 60                   |
| `stress` | 1,500     | 8,000 | 60,000          | 50,000   | 36 / 104 / 180                 |

### 6.3 Other files

| File                                  | Purpose                                                                                                                       |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `config/tenants.toml`                 | one `[[tenant]]` block per customer: format, date convention, separators, encoding, timezone, cadence, null tokens, `enabled` |
| `config/standard.toml`                | the medallion standard as data: naming patterns, roles, layers                                                                |
| `config/mappings/<tenant>.yaml`       | the reviewed mapping and contract; committed, it is the audit trail                                                           |
| `config/approvals.toml`               | approved renames and supplier merges (`approvals.example.toml` has examples)                                                  |
| `config/masking_profile.yaml`         | masking strategy for each PII column                                                                                          |
| `config/registry/table_registry.toml` | every table once, with owner, steward, grain, certification, consumers                                                        |
| `.env`                                | local overrides (git-ignored); copy from `.env.example`                                                                       |

---

## 7. Repository map

Directories first, then the root files.

```text
.
├── bin/                              # local archive of the previous arrangement (tests, linters, CI, build guide); git-ignored
│   ├── INSTRUCTION.md
│   └── customer-data-onboarding/     # that arrangement, complete
│
├── config/                           # reviewed configuration (section 6)
│   ├── settings.toml                 # thresholds, seed, scale profile, database and AWS settings
│   ├── tenants.toml                  # one block per customer
│   ├── standard.toml                 # naming patterns, roles, layers
│   ├── approvals.toml                # approved drift renames and supplier merges (empty by default)
│   ├── approvals.example.toml        # entries that unblock the simulated customers
│   ├── masking_profile.yaml          # Iki_PII_Masker profile: strategy per PII column
│   ├── mappings/                     # one reviewed mapping per tenant (empty until `draft`)
│   └── registry/table_registry.toml  # table registry: owner, steward, grain, certification, consumers
│
├── data/                             # runtime data, git-ignored: incoming/, landing/, reports/, profiles/, simulation/
│
├── docs/
│   ├── architecture.md               # diagrams: data flow, roles, AWS layer, code layout, invariants
│   ├── getting-started.md            # step-by-step run with expected output
│   ├── runbook.md                    # onboarding a real customer, step by step
│   ├── data-model.md                 # silver, gold and platform tables
│   ├── data-catalog.md               # generated by stage 11: every table and column
│   ├── adr/                          # decision records 0001 to 0010
│   ├── standard/                     # the medallion standard: layers, naming, access, certification, ten rules
│   └── assets/sample-report.html     # a generated scorecard
│
├── infra/
│   ├── docker/Dockerfile             # runs the CLI in a container
│   └── terraform/                    # the AWS resources as code: versions.tf variables.tf main.tf outputs.tf floci.tfvars
│
├── scripts/                          # numbered stage entry points; each puts the repo root on sys.path and calls src/cli.py
│   ├── 00_bootstrap_aws.py           # create the AWS resources on Floci
│   ├── 01_create_tenants.py          # database, roles, schemas, grants, privilege proof
│   ├── 02_profile_exports.py         # profile sample files
│   ├── 03_draft_mappings.py          # draft mapping and contract
│   ├── 04_land_files.py              # land files with checksum and manifest
│   ├── 05_parse_to_bronze.py         # parse into bronze
│   ├── 06_check_contracts.py         # drift policy
│   ├── 07_conform_to_silver.py       # canonical silver
│   ├── 08_run_quality_checks.py      # data-quality checks
│   ├── 09_publish_gold.py            # gold marts and scorecard
│   ├── 10_write_customer_reports.py  # HTML scorecard
│   ├── 11_check_standard.py          # ten lint rules and the catalog
│   ├── 12_publish_gold_to_aws.py     # gold to S3, Glue, Athena
│   ├── run_all.py                    # stages 04 to 11
│   └── reset_everything.py           # clean slate
│
├── src/                              # application package (`from src.x import ...`)
│   ├── __init__.py · __main__.py     # `python3 -m src <command>`
│   ├── cli.py                        # all pipeline commands (argparse)
│   ├── pipeline.py                   # run_all: stages 04 to 10 per tenant, then 11
│   ├── runner.py                     # per-tenant loop: one ledger row and one printed sentence each
│   ├── ledger.py                     # run ledger and lineage rows
│   ├── settings.py                   # settings, tenants, and the ONE place that builds schema names
│   ├── db.py                         # PostgreSQL helpers and safe SQL composition (T, qn, check_ident)
│   ├── exceptions.py                 # OnboardingError, ConfigError, Blocked, Quarantine
│   ├── console.py · log.py           # step output / logging setup
│   ├── files.py                      # incoming files and the sample files for profiling
│   ├── steps/                        # one module per stage: init profile draft land parse_bronze contracts conform quality gold report standard publish_aws reset
│   ├── parse/                        # xlsx.py csvparse.py ndjson.py readers, bronze.py loader, profile.py, common.py naming rules
│   ├── mapping/                      # models.py (pydantic), synonyms.py, draft.py, store.py
│   ├── contracts/drift.py            # drift classification and rename detection
│   ├── conform/                      # numbers dates text units parsers; silver.py canonicalizer; matching.py; masking.py; builder.py
│   ├── quality/                      # checks.py (L B C S checks); gold.py (marts, G checks, scorecard)
│   ├── report/                       # render.py and templates/scorecard.html.j2
│   ├── standard/                     # registry.py privileges.py rules.py snapshot.py catalog.py
│   ├── aws/                          # clients storage notify secrets cwlogs provision gold_export
│   ├── simulation/                   # provider variants truth defects render commands reconcile common
│   └── warehouse/sql/                # platform.sql silver.sql gold.sql
│
├── tools/sync_doc_snippets.py        # keeps code blocks in a guide identical to the source they quote (optional)
│
├── .dockerignore
├── .env.example                      # dummy local values for ONBOARDING_* variables
├── .gitattributes
├── .gitignore
├── docker-compose.yml                # postgres:16 and floci/floci on 5432 and 4566
├── LICENSE
├── onboard.py                        # the single command-line entry point
├── README.md
└── requirements.txt                  # Python dependencies
```

### 7.1 How the code is organised

| Layer            | Modules                                                                     | Rule                                                                            |
| ---------------- | --------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Entry points     | `onboard.py`, `scripts/`, `src/__main__.py`, `src/cli.py`                   | parse arguments, call a step, set the exit code                                 |
| Stages           | `src/steps/*`                                                               | each exposes `NAME` and `step(settings, tenant, ledger) -> str`                 |
| Domain           | `parse`, `mapping`, `contracts`, `conform`, `quality`, `report`, `standard` | pure logic and SQL for one concern each                                         |
| Infrastructure   | `db.py`, `settings.py`, `aws/`, `ledger.py`                                 | the only code that touches PostgreSQL, files named in settings, or AWS          |
| Development tool | `simulation/`                                                               | generates the customers and the oracle; uses the same stages as production code |

Reading order for a newcomer: `src/settings.py`, `src/db.py`, `src/steps/land.py`, `src/parse/xlsx.py`, `src/contracts/drift.py`, `src/conform/builder.py`,
`src/quality/gold.py`, `src/standard/rules.py`.

---

## 8. Data model

Names are built in one place, `Settings.schema_name()`, from `config/standard.toml`: environment is the **database** (`onboarding_dev`), schemas are `<layer>_<tenant>`.

- **Silver** (same for every tenant): `supplier`, `supplier_alias`, `item`, `uom_map`, `purchase_order`, `po_line`, `invoice`, `payment`, `reject`. Lineage columns on every
  table except `uom_map` and `reject`: `_batch_id`, `_source_file_id`, `_source_row_number`, `_mapping_version`, `_row_hash`, `_processed_at`.
- **Gold**: `dim_date`, `dim_supplier`, `dim_item`, `fct_po_line`, `fct_invoice`, `agg_spend_supplier_month`, `agg_po_invoice_variance`, `agg_price_variance_item`,
  `agg_payment_aging`, `data_quality_scorecard`.
- **Platform**: `tenant`, `contract_registry`, `mapping_spec`, `file_manifest`, `run_ledger`, `dq_results`, `drift_events`, `match_decision`, `table_registry`, `lineage`,
  `standard_lint_results`.
- **Roles**: `onboarding_engineer` (owner of everything), `customer_success`, `tenant_reader_<tenant>`, `platform_admin`.

| Role                     | platform | bronze | silver | silver.reject | gold                   |
| ------------------------ | -------- | ------ | ------ | ------------- | ---------------------- |
| `onboarding_engineer`    | owner    | owner  | owner  | owner         | owner                  |
| `customer_success`       | read     | none   | read   | none          | read                   |
| `tenant_reader_<tenant>` | none     | none   | none   | none          | read (own tenant only) |

Full column lists: [docs/data-model.md](docs/data-model.md) and the generated [docs/data-catalog.md](docs/data-catalog.md).

---

## 9. Data quality and governance

### 9.1 Quality gates

| Id           | Layer    | Asserts                                                                               | Severity           |
| ------------ | -------- | ------------------------------------------------------------------------------------- | ------------------ |
| L-01         | landing  | every file has a checksum; none landed twice                                          | blocking           |
| B-01         | bronze   | rows parsed = rows read − rows excluded, per file                                     | blocking           |
| B-02, B-03   | bronze   | quarantined files not left unresolved; expected files received on cadence             | warning            |
| C-01         | contract | no blocking drift without an approval                                                 | blocking           |
| S-01         | silver   | business keys unique                                                                  | blocking           |
| S-02         | silver   | no payment without an invoice                                                         | blocking           |
| S-03         | silver   | rejects equal what the defect ledger predicts (test environments)                     | blocking           |
| S-04         | silver   | no units outside the mapping                                                          | warning            |
| S-05         | silver   | no PII after masking (patterns, the masker's detector, canaries)                      | blocking           |
| S-06         | silver   | the registry lists every silver table                                                 | blocking           |
| G-01 to G-05 | gold     | totals reconcile to silver; variance sane; scorecard complete; certification complete | blocking / warning |

A blocking failure raises `Blocked` and stops that tenant. Gold is built and checked **inside one transaction**: a failed check rolls back, so customers keep the last good data.

### 9.2 Reject codes

| Code                                | Meaning                                                              |
| ----------------------------------- | -------------------------------------------------------------------- |
| `R001_NULL_REQUIRED`                | a required field is empty, or a purchase order document has no lines |
| `R002_BAD_DATE` / `R003_BAD_NUMBER` | the value will not parse                                             |
| `R004_UNKNOWN_CODE`                 | a unit or status not in the mapping                                  |
| `R005_ORPHAN_REFERENCE`             | a payment whose invoice never arrived, or an unknown supplier        |
| `R006_DUPLICATE_CONFLICT`           | the same key twice in a file with different values                   |

### 9.3 Drift policy

| Change in a file                                           | Decision                |
| ---------------------------------------------------------- | ----------------------- |
| new column                                                 | accepted, with a note   |
| optional column stops arriving                             | warned                  |
| required column stops arriving                             | blocked                 |
| column looks renamed (similar header or same position)     | needs an approval entry |
| more than 5% of values stop parsing as the contracted type | blocked                 |

### 9.4 The standard as code (rules M1 to M10)

Stage 11 checks the live database against ten rules (bronze retention, bronze by source system, no source thinking in silver and gold, silver kinds, certified gold, real
privileges, naming, ownership and registry, governance before data, semantic outputs read only gold). Rules are pure functions over a snapshot of the warehouse.
Details: [docs/standard/05-ten-mistakes.md](docs/standard/05-ten-mistakes.md).

### 9.5 Injected defects (the simulator)

| Group     | Defects                                                                                                                                                       |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Layout    | C-D01 title rows · C-D02 merged two-level header · C-D03 subtotal rows and hidden sheet                                                                       |
| Values    | C-D04 serial and text dates · C-D07 currency and locale numbers · C-D08 swapped day/month · C-D11 null tokens · C-D13 time-zone offsets · C-D18 unit variants |
| Text      | C-D06 encodings and mojibake · C-D10 supplier name variants · C-D14 PII and canaries in free text · C-D15 hostile strings                                     |
| Structure | C-D05 header drift · C-D12 unknown fields and empty arrays                                                                                                    |
| Delivery  | C-D09 duplicates and re-sent files · C-D16 truncated, empty or corrupt files · C-D17 late and out-of-order delivery                                           |

### 9.6 Privacy

| Value          | Treatment                                                             |
| -------------- | --------------------------------------------------------------------- |
| e-mail, tax ID | HMAC with the salt (lower-cased or normalised first)                  |
| phone          | last 3 digits kept                                                    |
| person name    | a fake name derived from the name itself, so it is stable across runs |
| free text      | detected e-mails and phones replaced by `[EMAIL]` and `[PHONE]`       |

`silver.reject` keeps the original row for debugging and is readable by the engineer role only.

---

## 10. Design decisions

| ADR                                                   | Decision                                                                                |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------- |
| [0001](docs/adr/0001-warehouse-postgres.md)           | PostgreSQL in Docker Compose is the warehouse, not an AWS service                       |
| [0002](docs/adr/0002-aws-services-on-floci.md)        | AWS services added around the warehouse and served by Floci                             |
| [0003](docs/adr/0003-header-detection.md)             | the header-detection rule was relaxed for sheets with few numeric columns               |
| [0004](docs/adr/0004-contract-and-sampling.md)        | contract nullability comes from the canonical model; drafts learn from the oldest files |
| [0005](docs/adr/0005-ordering-by-file-period.md)      | silver orders files by the period in the name, so arrival order cannot matter           |
| [0006](docs/adr/0006-supplier-matching-scorer.md)     | token-sort similarity by default (token-set merges subset names)                        |
| [0007](docs/adr/0007-masking.md)                      | masking with Iki_PII_Masker; fake names derived from the value                          |
| [0008](docs/adr/0008-fixture-generator-seam.md)       | the truth generator is a stand-in behind one file                                       |
| [0009](docs/adr/0009-other-deviations.md)             | smaller deviations from the blueprint                                                   |
| [0010](docs/adr/0010-classic-execution-and-layout.md) | classic Python execution, `requirements.txt`, this layout                               |

---

## 11. Operations and recovery

| Situation                                                            | What to do                                                                                                                                                     |
| -------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A stage prints `BLOCKED - mapping ... is a draft`                    | review `config/mappings/<tenant>.yaml`, set `status: approved` with `approved_by` and `approved_on`                                                            |
| `BLOCKED - N drift events need a decision`                           | add the rename to `config/approvals.toml`; if it says `removed_required` or `type_change`, talk to the customer; then `python3 onboard.py contracts`           |
| Suppliers are in review                                              | confirm and add a `[[merge]]` entry to `config/approvals.toml`, then `python3 onboard.py conform`                                                              |
| A file is quarantined (`empty_file`, `truncated`, `corrupt_archive`) | ask the customer to resend; the other files are unaffected. B-02 and rule M1 alert after `unresolved_alert_days`                                               |
| A stage failed halfway                                               | fix the cause and run it again; every stage is idempotent                                                                                                      |
| Start over                                                           | `python3 onboard.py reset` keeps mappings, approvals and incoming files; `--hard` removes those too                                                            |
| Inspect what happened                                                | `SELECT * FROM platform.run_ledger ORDER BY run_id DESC;`, `platform.drift_events`, `platform.dq_results`, `platform.match_decision`, `platform.file_manifest` |
| Alerts                                                               | with AWS on, alerts go to SNS and the queue `onboarding-<env>-alerts-queue`; run-ledger lines go to CloudWatch Logs group `/onboarding/<env>`                  |

Determinism you can rely on: silver is a full rebuild, so running `conform` again, or delivering the same files in a different order, produces identical tables.

---

## 12. Infrastructure (Terraform)

`infra/terraform/` declares the same resources `python3 onboard.py aws bootstrap` creates: four S3 buckets (landing, archive, reports, gold exports), two SQS queues, an SNS
topic subscribed to the alerts queue, a Secrets Manager secret, a CloudWatch log group and one Glue database per tenant. Names follow `src/settings.py`.

```bash
python3 onboard.py tf init
python3 onboard.py tf validate
python3 onboard.py tf plan                  # floci.tfvars by default (the emulator)
python3 onboard.py tf apply --yes
python3 onboard.py tf destroy --yes
```

For real AWS leave `endpoint_url` empty, keep `harden_buckets = true` (versioning, encryption, public-access block, lifecycle) and pass the secrets as `TF_VAR_masking_salt`,
`TF_VAR_db_password`, `TF_VAR_role_password`. They end up in Terraform state: use an encrypted remote backend. See [infra/terraform/README.md](infra/terraform/README.md).

---

## 13. Security

- Credentials in this repository (`dev-only`, `dev-only-role`, `test`/`test`) are dummy values for local containers only. `.env` is git-ignored.
- Secrets are `SecretStr` in settings: they do not appear in `repr`, logs or dumps. With `aws.use_secrets = true` they come from Secrets Manager.
- Tenant codes are validated (`^[a-z][a-z0-9]{1,30}$`) and every SQL statement that names a schema or table is built with `db.T` or `db.qn`, which validate and quote identifiers.
- Customers are isolated by PostgreSQL roles; stage 01 and rule M6 connect as each role and require the forbidden reads to fail.
- Personal data is masked at silver; planted canary values must not appear anywhere downstream (check S-05).
- Reports are static HTML, autoescaped, with a Content-Security-Policy that forbids scripts.
- Never put real customer files or real personal data in this repository or its fixtures.

---

## 14. Project status and limitations

**What was verified, and where.** The complete pipeline, oracle, determinism and isolation tests, `mypy --strict` and lint were run in the _previous arrangement_
(archived in `bin/customer-data-onboarding/`, 100 tests passing): the three simulated customers recover 100% of the expected rows with zero amount differences and
supplier precision and recall of 1.0 at the `dev` scale. The AWS code was exercised against an AWS-compatible server (moto) through the same `endpoint_url` mechanism.

**This layout** (flat `src/`, `onboard.py`, `requirements.txt`, no `pyproject.toml`) was **smoke-tested only**: all 76 modules import, and `check`, `init` (14 of 14
privilege checks), `simulate`, `stage` and `draft` start and run. The full pipeline and the oracle were not re-run after the restructure. After a full run,
`python3 onboard.py simulate reconcile` is the quickest confirmation.

Not verified anywhere: Floci itself, Athena executing SQL, `terraform apply`, and building the Docker image.

Known gaps:

- The `demo` and `stress` scale profiles were not run; matcher and masker thresholds are starting values.
- The blueprint's day-one spikes S1 to S6 and the source-swap drill (O10) were not done.
- `IkiDataGenerator` is not on PyPI, so the truth generator is a stand-in behind `src/simulation/provider.py`.
- Names written inside free-text notes are not detected by the masker.

---

## 15. Troubleshooting

| Symptom                                                                | Cause and fix                                                                                                        |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `ModuleNotFoundError: No module named 'pydantic'` (or another package) | `python3 onboard.py install`, inside the virtual environment                                                         |
| `python3 onboard.py check` shows `[XX] PostgreSQL on localhost:5432`   | `python3 onboard.py up`; if it still fails, `python3 onboard.py logs postgres`                                       |
| `[XX] docker on PATH`                                                  | install Docker with the Compose plugin                                                                               |
| `connection refused` on 5432                                           | the container is not running or `.env` differs from `docker-compose.yml`                                             |
| warnings about the endpoint URL, or landing fails                      | Floci is not running (`python3 onboard.py up`), or set `ONBOARDING_AWS__ENABLED=false`                               |
| `BLOCKED - mapping ... is a draft`                                     | approve the mapping (section 4.4)                                                                                    |
| `BLOCKED - N drift events need a decision`                             | add the rename to `config/approvals.toml` (section 4.4)                                                              |
| `secret ... is missing`                                                | run `python3 onboard.py aws bootstrap`, or set `aws.use_secrets = false`                                             |
| `S-03` or rules `M1` and `M8` fail after regenerating files            | the defect ledger is stale: `python3 onboard.py reset`, then `python3 onboard.py simulate all`                       |
| a command works in one folder only                                     | commands resolve the repository root from `src/settings.py`; set `ONBOARDING_ROOT` only to use a different workspace |
| `terraform: command not found`                                         | install Terraform; `tf` is optional                                                                                  |

---

## 16. License and acknowledgements

Released under the [MIT License](LICENSE).

The AWS layer runs on [Floci](https://floci.io/aws/), a separate project with its own license. Personal-data masking uses the `Iki_PII_Masker` library.
The design follows _Blueprint C: multi-customer data onboarding_.
