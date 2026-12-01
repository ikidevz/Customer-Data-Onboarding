locals {
  name  = "${var.prefix}-${var.environment}"
  areas = ["landing", "archive", "reports", "gold_exports"]
  tags = {
    Project     = "customer-data-onboarding"
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

# ---- S3: landing (immutable copy of every file), archive, reports, gold exports -----------------------------------
resource "aws_s3_bucket" "area" {
  for_each = toset(local.areas)
  bucket   = "${local.name}-${replace(each.key, "_", "-")}"
  tags     = local.tags
}

resource "aws_s3_bucket_versioning" "area" {
  for_each = var.harden_buckets ? aws_s3_bucket.area : {}
  bucket   = each.value.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "area" {
  for_each = var.harden_buckets ? aws_s3_bucket.area : {}
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "area" {
  for_each                = var.harden_buckets ? aws_s3_bucket.area : {}
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "landing" {
  count  = var.harden_buckets ? 1 : 0
  bucket = aws_s3_bucket.area["landing"].id
  rule {
    id     = "expire-after-retention"
    status = "Enabled"
    filter {}
    expiration {
      days = var.landing_retention_days
    }
  }
}

# ---- SQS: one event per landed file; alerts arrive through SNS ----------------------------------------------------------
resource "aws_sqs_queue" "landed" {
  name = "${local.name}-landed-files"
  tags = local.tags
}

resource "aws_sqs_queue" "alerts" {
  name = "${local.name}-alerts-queue"
  tags = local.tags
}

resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
  tags = local.tags
}

resource "aws_sqs_queue_policy" "alerts_from_sns" {
  queue_url = aws_sqs_queue.alerts.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "sns.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.alerts.arn
      Condition = { ArnEquals = { "aws:SourceArn" = aws_sns_topic.alerts.arn } }
    }]
  })
}

resource "aws_sns_topic_subscription" "alerts_to_queue" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "sqs"
  endpoint  = aws_sqs_queue.alerts.arn
}

# ---- Secrets Manager and CloudWatch Logs -----------------------------------------------------------------------------------
resource "aws_secretsmanager_secret" "config" {
  name = "${var.prefix}/${var.environment}/config"
  tags = local.tags
}

resource "aws_secretsmanager_secret_version" "config" {
  secret_id = aws_secretsmanager_secret.config.id
  secret_string = jsonencode({
    masking_salt  = var.masking_salt
    db_password   = var.db_password
    role_password = var.role_password
  })
}

resource "aws_cloudwatch_log_group" "pipeline" {
  name              = "/${var.prefix}/${var.environment}"
  retention_in_days = var.log_retention_days
  tags              = local.tags
}

# ---- Glue: one catalog database per tenant for the published gold tables ------------------------------------------------------
resource "aws_glue_catalog_database" "gold" {
  for_each    = toset(var.tenants)
  name        = "${var.prefix}_${var.environment}_gold_${each.key}"
  description = "Certified gold marts for ${each.key}"
}
