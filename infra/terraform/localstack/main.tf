terraform {
  required_version = "= 1.15.9"
  backend "local" {}

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 5.100.0"
    }
  }
}

variable "port" {
  type    = number
  default = 4566
  validation {
    condition     = var.port >= 1024 && var.port <= 65535 && floor(var.port) == var.port
    error_message = "Use a loopback port between 1024 and 65535."
  }
}

locals {
  endpoint = "http://127.0.0.1:${var.port}"
}

provider "aws" {
  region                      = "us-east-1"
  access_key                  = "test"
  secret_key                  = "test"
  allowed_account_ids         = ["000000000000"]
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_region_validation      = true
  s3_use_path_style           = true
  max_retries                 = 2
  http_proxy                  = ""
  https_proxy                 = ""
  no_proxy                    = "127.0.0.1"

  endpoints {
    iam = local.endpoint
    s3  = local.endpoint
    sqs = local.endpoint
    sts = local.endpoint
  }
}

module "artifacts" {
  source = "../modules/local-artifacts"
}
