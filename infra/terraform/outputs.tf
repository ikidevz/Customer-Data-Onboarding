output "buckets" {
  value = { for k, b in aws_s3_bucket.area : k => b.bucket }
}

output "landed_queue_url" {
  value = aws_sqs_queue.landed.url
}

output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "secret_name" {
  value = aws_secretsmanager_secret.config.name
}

output "log_group" {
  value = aws_cloudwatch_log_group.pipeline.name
}

output "glue_databases" {
  value = [for d in aws_glue_catalog_database.gold : d.name]
}
