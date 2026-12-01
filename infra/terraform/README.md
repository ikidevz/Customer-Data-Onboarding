# infra/terraform

The same AWS resources `python3 onboard.py aws bootstrap` creates, declared as code.

| | Floci (local) | Real AWS |
|---|---|---|
| Command | `terraform apply -var-file=floci.tfvars` | `terraform apply -var environment=prod` plus `TF_VAR_*` secrets |
| Endpoint | `http://localhost:4566` | empty (default) |
| Bucket hardening | off (`harden_buckets = false`) | on: versioning, SSE, public-access block, lifecycle |

```bash
python3 onboard.py tf init
python3 onboard.py tf validate
python3 onboard.py tf plan                 # uses floci.tfvars by default
python3 onboard.py tf apply --yes
# the same, by hand:  cd infra/terraform && terraform init && terraform apply -var-file=floci.tfvars
```

**Which one to use:** `python3 onboard.py aws bootstrap` is the zero-install shortcut for local work. For anything shared, Terraform is the source of
truth. Keep every resource name identical to the ones built in `src/settings.py` (`bucket`, `landed_queue`, `alerts_topic`, `secret_name`, `log_group`, `glue_database`); the archived suite has a parity test for it.

**Status:** written against the Terraform AWS provider 5.x and Floci's single-endpoint model, but **not applied** in the environment this
repository was built in (no Terraform binary and no Floci there). Run `terraform validate` and `plan` first.

State and secrets: `masking_salt`, `db_password` and `role_password` end up in Terraform state. Use an encrypted remote backend
(S3 + KMS + locking) outside local experiments, and never commit `*.tfstate` or `*.auto.tfvars` (both are git-ignored).
