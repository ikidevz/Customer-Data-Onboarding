# ADR 0002: AWS services added around the warehouse, served by Floci

**Status:** accepted · **Decision:** add the AWS services that fit the flow and that Floci emulates (https://floci.io/aws/), all behind one `endpoint_url` (`http://localhost:4566`), switchable with `aws.enabled`:

| Service | Used for | Code |
|---|---|---|
| S3 | immutable landing copy, reports, gold exports (buckets `onboarding-<env>-landing / -archive / -reports / -gold-exports`) | `aws/storage.py` |
| SQS | one `file_landed` event per landed file (queue `-landed-files`) | `aws/notify.py` |
| SNS (+SQS subscriber) | alerts: quarantined file, drift needing approval, lint violation | `aws/notify.py` |
| Secrets Manager | masking salt and dummy DB passwords (`aws.use_secrets`) | `aws/secrets.py` |
| CloudWatch Logs | mirror of the run ledger, one stream per tenant | `aws/cwlogs.py` |
| Glue + Athena (+S3) | gold published as NDJSON, catalogued per tenant, queryable | `aws/gold_export.py`, script 12 |

**Not used:** Lambda, Step Functions, EventBridge, IAM policies, RDS. The pipeline stays plain numbered scripts, as the blueprint requires; events are published but nothing consumes them automatically.
**Verification honesty:** the code paths are tested against an AWS-compatible server (moto) through the same endpoint mechanism. Floci itself, and Athena executing SQL, were not available in the build sandbox. Run `python3 onboard.py aws bootstrap` then `python3 onboard.py aws publish-gold` against Floci to confirm.
