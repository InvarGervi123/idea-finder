package main

import rego.v1

terraform_resources contains {"type": resource_type, "target": target, "config": resource} if {
	some resource_type, instances in input.resource
	some name, blocks in instances
	some resource in resource_blocks(blocks)
	target := sprintf("tf/%s.%s", [resource_type, name])
}

resource_blocks(blocks) := blocks if is_array(blocks)

resource_blocks(blocks) := [blocks] if is_object(blocks)

findings contains {"rule": "TF_S3_PUBLIC", "target": item.target, "message": "public bucket ACLs are forbidden"} if {
	some item in terraform_resources
	item.type == "aws_s3_bucket"
	resource := item.config
	resource.acl in {"public-read", "public-read-write", "authenticated-read"}
}

findings contains {"rule": "TF_S3_PUBLIC", "target": item.target, "message": "public bucket ACLs are forbidden"} if {
	some item in terraform_resources
	item.type == "aws_s3_bucket_acl"
	resource := item.config
	resource.acl in {"public-read", "public-read-write", "authenticated-read"}
}

findings contains {"rule": "TF_S3_PUBLIC", "target": item.target, "message": message} if {
	some item in terraform_resources
	item.type == "aws_s3_bucket_public_access_block"
	resource := item.config
	some flag in ["block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"]
	object.get(resource, flag, false) != true
	message := sprintf("%s must be true", [flag])
}

findings contains {"rule": "TF_SQS_ENCRYPTION", "target": item.target, "message": "configure SQS-managed encryption or a KMS key"} if {
	some item in terraform_resources
	item.type == "aws_sqs_queue"
	resource := item.config
	object.get(resource, "sqs_managed_sse_enabled", false) != true
	object.get(resource, "kms_master_key_id", "") in {"", null}
}

findings contains {"rule": "TF_DATABASE_PUBLIC", "target": item.target, "message": "public database access is forbidden"} if {
	some item in terraform_resources
	resource_type := item.type
	resource := item.config
	resource_type in {"aws_db_instance", "aws_rds_cluster_instance", "aws_rds_cluster"}
	resource.publicly_accessible == true
}

findings contains {"rule": "TF_DATABASE_ENCRYPTION", "target": item.target, "message": "database storage encryption must be enabled"} if {
	some item in terraform_resources
	resource_type := item.type
	resource := item.config
	resource_type in {"aws_db_instance", "aws_rds_cluster"}
	object.get(resource, "storage_encrypted", false) != true
}

findings contains {"rule": "TF_PUBLIC_INGRESS", "target": item.target, "message": "world-open ingress is forbidden"} if {
	some item in terraform_resources
	item.type == "aws_security_group"
	resource := item.config
	some ingress in resource.ingress
	public_cidr(ingress)
}

findings contains {"rule": "TF_PUBLIC_INGRESS", "target": item.target, "message": "world-open ingress is forbidden"} if {
	some item in terraform_resources
	item.type == "aws_security_group_rule"
	resource := item.config
	resource.type == "ingress"
	public_cidr(resource)
}

findings contains {"rule": "TF_PUBLIC_INGRESS", "target": item.target, "message": "world-open ingress is forbidden"} if {
	some item in terraform_resources
	item.type == "aws_vpc_security_group_ingress_rule"
	resource := item.config
	public_cidr(resource)
}

public_cidr(rule) if {
	some field in ["cidr_blocks", "ipv6_cidr_blocks"]
	some cidr in rule[field]
	cidr in {"0.0.0.0/0", "::/0"}
}

public_cidr(rule) if {
	some field in ["cidr_ipv4", "cidr_ipv6"]
	rule[field] in {"0.0.0.0/0", "::/0"}
}

findings contains {"rule": "TF_HELM_SOURCE", "target": item.target, "message": "use the approved Argo CD chart repository or the bundled GitOps chart"} if {
	some item in terraform_resources
	item.type == "helm_release"
	resource := item.config
	not approved_chart(resource)
}

approved_chart(resource) if {
	resource.chart == "argo-cd"
	resource.repository == "https://argoproj.github.io/argo-helm"
	is_string(resource.version)
	regex.match(`^([0-9]+\.[0-9]+\.[0-9]+|\$\{var\.chart_version\})$`, resource.version)
}

approved_chart(resource) if {
	resource.chart == "${path.module}/chart"
	object.get(resource, "repository", "") == ""
}
