resource "aws_security_group" "world" {
  ingress {
    from_port        = 22
    to_port          = 22
    protocol         = "tcp"
    ipv6_cidr_blocks = ["::/0"]
  }
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  block_public_acls       = false
  block_public_policy     = false
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_sqs_queue" "events" {
  name = "unencrypted"
}

resource "aws_db_instance" "public" {
  publicly_accessible = true
}

resource "helm_release" "untrusted" {
  chart      = "argo-cd"
  repository = "https://example.invalid"
  version    = "9.1.4"
}
