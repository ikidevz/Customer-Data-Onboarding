# Getting started

A step-by-step walk-through with the expected output. Every command is `onboarding <command>`; the numbered `scripts/NN_*.py` files are one-line wrappers around the same CLI (`python3 onboard.py --help` lists everything).

## 0. Prerequisites
Docker (with the Compose plugin), Python 3.11+. Nothing else. No AWS account: Floci runs the AWS services locally.

## 1. Start the services
```bash
cp .env.example .env
python3 onboard.py up         # docker compose up -d --wait
python3 onboard.py status     # postgres: healthy, floci: running
```
Floci serves AWS on `http://localhost:4566` (credentials `test`/`test`). Its container mounts `/var/run/docker.sock` (it launches real engines for some services; this project only needs S3, SQS, SNS, Secrets Manager, CloudWatch Logs, Glue and Athena).

## 2. Install
```bash
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
python3 onboard.py install     # pip install -r requirements.txt
python3 onboard.py check       # Python, packages, config files, Docker, service ports
```
Every command below is `python3 onboard.py <command>` and works from any directory.

> **No Floci / no Docker for AWS?** Set `ONBOARDING_AWS__ENABLED=false` (in `.env` or the shell). Everything works with local folders; steps 3 and 12 are skipped. If AWS is enabled but Floci is not running you will see `(aws) ... not sent` warnings, and landing (04) fails because S3 is unreachable.

## 3. Create the AWS resources (once per environment)
```bash
python3 onboard.py aws bootstrap
# [aws bootstrap] ready on http://localhost:4566: buckets=[...landing, ...archive, ...reports, ...gold-exports] queues=[...] topic=... secret=onboarding/dev/config
```

## 4. Database, roles, privilege proof
```bash
python3 onboard.py init
# [01_create_tenants] buildright: Tenant buildright ready; privilege check passed (14 of 14).
```
It connects as each role and proves the forbidden reads fail. Re-running changes nothing.

## 5. Generate the simulated customer
```bash
python3 onboard.py simulate truth        # the truth: clean data (Parquet), seeded
python3 onboard.py simulate render    # optional: the same data, native format, no defects
python3 onboard.py simulate inject    # messy files -> data/incoming/buildright/, plus the defect ledger and canaries
```
Only `buildright` is enabled by default (`config/tenants.toml`). To add the others set `enabled = true` on `fiestafoods` and `northfield`, then re-run `01` and the fixture steps.

## 6. Profile, draft, review, approve (the human step)
```bash
python3 onboard.py profile    # reads data/profiles/buildright.md: header row 6, 2 header rows, hidden sheet, date evidence...
python3 onboard.py draft     # writes config/mappings/buildright.yaml
```
Open `config/mappings/buildright.yaml`: check each column's `target`, `type`, `required`, `status_map`, `unit_map`. When satisfied set:
```yaml
status: approved
approved_by: your-name
approved_on: 2026-11-20
```
Nothing runs on a draft: step 04 stops with a message if the mapping is not approved.

## 7. Run the pipeline
```bash
python3 onboard.py run-all
```
First time you will see it stop on purpose:
```
[04_land_files] buildright: 4 files landed, 0 duplicates, 0 quarantined.
[05_parse_to_bronze] buildright: Parsed 4 files: 3,148 rows, 109 total row excluded, 0 row warnings.
[06_check_contracts] buildright: BLOCKED - 2 drift events need a decision (2 rename candidates need an entry in config/approvals.toml, 0 are blocking). First: BuildRight_Procurement_2026-03.xlsx: rename_candidate cost_code -> cost_centre
```
The customer renamed a column in March. A person decides: add this to `config/approvals.toml` (a ready example is in `config/approvals.example.toml`):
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
Run `python3 onboard.py run-all` again. Expected:
```
[04_land_files] buildright: 0 files landed, 4 duplicates, 0 quarantined.
[06_check_contracts] buildright: 5 drift events: 2 approved, 2 warned, 1 accepted.
[07_conform_to_silver] buildright: Silver built: 600 POs, 2,304 lines, 474 invoices, 370 payments; 30 suppliers (0 pending review); 0 rejects.
[08_run_quality_checks] buildright: Checks: 11 passed, 0 failed, 0 warnings.
[09_publish_gold] buildright: Gold published: 10 tables; checks passed.
[10_write_customer_reports] buildright: Report written: data/reports/buildright.html and s3://onboarding-dev-data/reports/buildright.html
[11_check_standard] 10 rules checked, 0 violations.
```
(Counts for your run equal these because everything is seeded. The `s3://` part appears only when AWS is on.) Step 07 is a full deterministic rebuild; every step is safe to re-run.

## 8. Check the result against the truth
```bash
python3 onboard.py simulate reconcile
# == buildright: PASS   (row recovery 1.0, 0 amounts outside 0.01, supplier precision/recall 1.0, drift recall, rejects explained by the ledger, no canaries downstream)
```

## 9. Look at it
* Customer scorecard: `data/reports/buildright.html` (sample in `docs/assets/sample-report.html`).
* As the customer: `psql -h localhost -U tenant_reader_buildright onboarding_dev` (password `dev-only-role`), then `SELECT * FROM gold_buildright.data_quality_scorecard;`. Reading `silver_buildright` or another tenant's gold fails with `permission denied`.
* Catalog: `docs/data-catalog.md`. Run history: `SELECT * FROM platform.run_ledger ORDER BY run_id DESC;`.

## 10. AWS extras
```bash
python3 onboard.py aws publish-gold     # gold -> S3 (NDJSON) + Glue tables + a sample Athena query
aws --endpoint-url http://localhost:4566 s3 ls s3://onboarding-dev-gold-exports/gold/buildright/
```
Alerts (quarantined file, drift, lint) are published to SNS and delivered to the SQS queue `onboarding-dev-alerts-queue`; `src.aws.notify.drain_queue(settings, settings.alerts_queue)` reads them. Run-ledger lines are in CloudWatch Logs group `/onboarding/dev`.
To keep secrets out of config, set `aws.use_secrets = true` after step 3: the masking salt and passwords are then read from Secrets Manager (`onboarding/dev/config`).

## 11. The other two customers
Enable them in `config/tenants.toml`, re-run `python3 onboard.py init`, `python3 onboard.py simulate all`, `python3 onboard.py profile`, `python3 onboard.py draft`, approve their mappings, then `python3 onboard.py run-all`. Their drift needs the entries in `config/approvals.example.toml`. Expected: Fiesta Foods and Northfield each quarantine one truncated file (`FF_INV_202605.csv`, `northfield_20260118.ndjson`) and report 1 quarantined file in the scorecard; Northfield rejects 11 purchase orders with empty item arrays (R001) which the defect ledger explains.

## 12. Reset
```bash
python3 onboard.py reset          # drops schemas, clears landing/reports (and buckets); keeps mappings, approvals, fixtures
python3 onboard.py reset --hard   # also deletes incoming files, mappings, truth and the ledger
```
The automated test suite, linters and type checks of the previous arrangement are archived in `bin/customer-data-onboarding/` (not part of this layout).

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| `connection refused` on 5432 | `docker compose up -d postgres`; check `.env` matches `docker-compose.yml` |
| `(aws) ... Could not connect to the endpoint URL` | Floci is not running (`docker compose up -d floci`) or set `ONBOARDING_AWS__ENABLED=false` |
| `BLOCKED - mapping ... is a draft` | set `status: approved` with `approved_by` and `approved_on` in `config/mappings/<tenant>.yaml` |
| `BLOCKED - N drift events need a decision` | add the rename to `config/approvals.toml` (step 7), or talk to the customer if it says `removed_required` / `type_change` |
| `S-03` / rules `M1`, `M8` fail after editing fixtures | the defect ledger is stale: re-run `python3 onboard.py simulate all` after `python3 onboard.py reset` |
| `secret ... is missing` | run `00_bootstrap_aws.py`, or set `aws.use_secrets = false` |
