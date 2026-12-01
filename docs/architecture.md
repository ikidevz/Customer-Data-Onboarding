# Architecture

## Data flow

```mermaid
flowchart LR
    C[("Customer files<br/>xlsx · csv · ndjson")] -->|drop| I["data/incoming/&lt;tenant&gt;"]
    I -->|"04 land<br/>sha256 + manifest"| L[("Landing<br/>S3 or data/landing")]
    L -->|"05 parse<br/>text + lineage"| B[("bronze_&lt;tenant&gt;")]
    B -->|"06 contracts<br/>drift policy"| G1{{"approved?"}}
    G1 -- "no: Blocked" --> H["person decides<br/>config/approvals.toml"]
    H --> G1
    G1 -- yes --> S[("silver_&lt;tenant&gt;<br/>typed · matched · masked")]
    B -->|"07 conform"| S
    S -->|"08 checks<br/>L B C S"| Q["platform.dq_results"]
    S -->|"09 publish"| GO[("gold_&lt;tenant&gt;<br/>certified marts")]
    GO -->|"10 report"| R["scorecard.html"]
    GO -->|"12 optional"| X[("S3 NDJSON + Glue + Athena")]
    GO -.->|"tenant_reader_&lt;tenant&gt;"| T(("Customer"))
```

Each tenant runs the steps independently: one that blocks stops alone and the others carry on (`pipeline.run_all`).

## Layers and who may read them

```mermaid
flowchart TB
    subgraph PG["PostgreSQL (onboarding_&lt;env&gt;)"]
      direction LR
      P["platform<br/>manifest · ledger · drift · dq · registry"]
      BR["bronze_t<br/>raw text<br/>engineer only"]
      SV["silver_t<br/>canonical, masked<br/>engineer + customer_success"]
      GD["gold_t<br/>certified<br/>+ tenant_reader_t"]
      BR --> SV --> GD
    end
```

Privileges are real `GRANT`s; `python3 onboard.py init` connects as each role and proves the forbidden reads fail (rule M6 repeats it).

## AWS layer (Floci locally)

```mermaid
flowchart LR
    subgraph App["onboarding CLI"]
      land[land] --- parse[parse] --- more[...]
    end
    land -->|put_object| S3L[("S3 landing")]
    land -->|send_message| SQSL[["SQS landed-files"]]
    App -->|publish| SNS(("SNS alerts")) --> SQSA[["SQS alerts-queue"]]
    App -->|put_log_events| CWL[/"CloudWatch Logs<br/>/onboarding/env"/]
    App -->|get_secret_value| SM{{"Secrets Manager<br/>salt · passwords"}}
    gold12["12 publish gold"] -->|NDJSON| S3G[("S3 gold-exports")]
    gold12 -->|create_table| GL["Glue catalog<br/>one DB per tenant"]
    ATH["Athena"] -->|reads| S3G
    GL -.-> ATH
```

- One `aws_client()` factory (cached, retries, path-style S3) pointed at `aws.endpoint_url`.
- Helpers that are *notifications* (alerts, log mirror, landed events) are best effort and log a warning on failure; helpers that are *storage* (landing, reports, exports) raise.
- Resources are created by `python3 onboard.py aws bootstrap` (boto3, idempotent) or by `infra/terraform`; a unit test keeps the names identical.

## Code layout

```mermaid
flowchart TB
    cli["cli.py<br/>argparse, one command per step"] --> steps["steps/<br/>04 land … 12 publish_aws"]
    cli --> pipeline["pipeline.py run_all"]
    pipeline --> steps
    steps --> runner["runner.py + ledger.py<br/>per-tenant loop, run ledger"]
    steps --> domain
    subgraph domain["domain"]
      parse["parse/<br/>xlsx · csv · ndjson"]
      mapping["mapping/<br/>specs, drafts"]
      contracts["contracts/<br/>drift policy"]
      conform["conform/<br/>canonicalize, match, mask, build"]
      quality["quality/<br/>checks, gold, scorecard"]
      standard["standard/<br/>registry, privileges, 10 rules"]
      report["report/"]
    end
    domain --> infra
    subgraph infra["infrastructure"]
      db["db.py<br/>safe SQL, roles"]
      aws["aws/<br/>storage, notify, secrets, logs, glue"]
      settings["settings.py"]
    end
    sim["simulation/<br/>truth, defects, render, oracle"] -.-> steps
```

Dependencies point downwards; `simulation/` is a development tool that uses the same steps as production code.

## Key invariants

| Invariant | Where it is enforced |
|---|---|
| Landing is immutable and de-duplicated by checksum | `steps/land.py`, check L-01 |
| Rows parsed = rows read − rows excluded | `steps/parse_bronze.py`, check B-01 |
| Nothing runs on an unapproved mapping | `mapping/store.load_approved` |
| Breaking drift stops the tenant | `steps/contracts.py`, check C-01 |
| Silver is a pure function of bronze (any arrival order) | `conform/builder.py`; tests O3, O4 |
| No raw PII beyond bronze and `silver.reject` | `conform/masking.py`, check S-05, test O6 |
| Gold is certified or it is not gold | `quality/gold.py` G-05, rule M5 |
| SQL never interpolates unvalidated names | `db.T`, `db.qn`, `db.check_ident` |
