# terraform apply -var-file=floci.tfvars   (with `docker compose up -d floci` running)
environment    = "dev"
endpoint_url   = "http://localhost:4566"
harden_buckets = false
masking_salt   = "dev-only-salt"
db_password    = "dev-only"
role_password  = "dev-only-role"
