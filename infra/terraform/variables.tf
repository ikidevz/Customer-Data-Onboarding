variable "prefix" {
  description = "Resource name prefix (settings.toml: aws.bucket_prefix)."
  type        = string
  default     = "onboarding"
}

variable "environment" {
  description = "dev | test | prod (the environment is also the database name suffix)."
  type        = string
  validation {
    condition     = contains(["dev", "test", "prod"], var.environment)
    error_message = "environment must be dev, test or prod."
  }
}

variable "tenants" {
  description = "Tenant codes; one Glue database per tenant for the gold exports."
  type        = list(string)
  default     = ["buildright", "fiestafoods", "northfield"]
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "endpoint_url" {
  description = "Floci endpoint (http://localhost:4566). Leave empty for real AWS."
  type        = string
  default     = ""
}

variable "access_key" {
  type      = string
  default   = "test"
  sensitive = true
}

variable "secret_key" {
  type      = string
  default   = "test"
  sensitive = true
}

variable "harden_buckets" {
  description = "Versioning, encryption and public-access block. On for AWS; the emulator may not implement every call."
  type        = bool
  default     = true
}

variable "log_retention_days" {
  type    = number
  default = 90
}

variable "landing_retention_days" {
  description = "Matches settings.toml landing_retention_days."
  type        = number
  default     = 90
}

variable "masking_salt" {
  description = "Stored in Secrets Manager. Pass with TF_VAR_masking_salt; it also lands in state, so use an encrypted backend."
  type        = string
  sensitive   = true
}

variable "db_password" {
  type      = string
  sensitive = true
}

variable "role_password" {
  type      = string
  sensitive = true
}
