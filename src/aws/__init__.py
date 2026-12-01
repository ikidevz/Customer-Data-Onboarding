"""AWS services used by the platform, all served by the Floci emulator on localhost:4566.

S3 (landing, archive, reports, gold exports) · SQS + SNS (landed-file events, alerts) ·
Secrets Manager (salt and passwords) · CloudWatch Logs (run ledger mirror) · Glue + Athena (gold exports).
"""
