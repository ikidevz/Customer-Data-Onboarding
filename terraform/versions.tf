terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
  }
}

provider "aws" {
  region     = var.region
  access_key = var.access_key
  secret_key = var.secret_key

  # Emulators (Floci) have no account to look up and serve every service on one endpoint.
  skip_credentials_validation = var.endpoint_url != ""
  skip_metadata_api_check     = var.endpoint_url != ""
  skip_requesting_account_id  = var.endpoint_url != ""
  s3_use_path_style           = var.endpoint_url != ""

  dynamic "endpoints" {
    for_each = var.endpoint_url != "" ? [var.endpoint_url] : []
    content {
      s3             = endpoints.value
      sqs            = endpoints.value
      sns            = endpoints.value
      secretsmanager = endpoints.value
      cloudwatchlogs = endpoints.value
      glue           = endpoints.value
      athena         = endpoints.value
    }
  }
}
