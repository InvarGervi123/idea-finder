terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

resource "aws_s3_bucket" "artifacts" {
  for_each = toset(["backups", "reports"])
  bucket   = "idea-finder-${each.key}"
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  for_each = aws_s3_bucket.artifacts

  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# trivy:ignore:AWS-0132 -- The isolated emulator uses SSE-S3 without a customer-managed KMS key.
resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  for_each = aws_s3_bucket.artifacts
  bucket   = each.value.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_sqs_queue" "reports" {
  name                       = "idea-finder-report-created"
  receive_wait_time_seconds  = 10
  message_retention_seconds  = 345600
  visibility_timeout_seconds = 30
  sqs_managed_sse_enabled    = true
}

resource "aws_sqs_queue_policy" "reports" {
  queue_url = aws_sqs_queue.reports.url
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.reports.arn
      Condition = {
        ArnEquals    = { "aws:SourceArn" = aws_s3_bucket.artifacts["reports"].arn }
        StringEquals = { "aws:SourceAccount" = "000000000000" }
      }
    }]
  })
}

resource "aws_s3_bucket_notification" "reports" {
  bucket = aws_s3_bucket.artifacts["reports"].id

  queue {
    queue_arn = aws_sqs_queue.reports.arn
    events    = ["s3:ObjectCreated:*"]
  }

  depends_on = [aws_sqs_queue_policy.reports]
}

resource "aws_iam_user" "artifacts" {
  name = "idea-finder-artifacts"
}

resource "aws_iam_user_policy" "artifacts" {
  name = "artifact-transfer"
  user = aws_iam_user.artifacts.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = [for bucket in aws_s3_bucket.artifacts : "${bucket.arn}/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:DeleteMessage", "sqs:GetQueueUrl", "sqs:ReceiveMessage"]
        Resource = aws_sqs_queue.reports.arn
      }
    ]
  })
}
