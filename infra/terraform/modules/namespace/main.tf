terraform {
  required_providers {
    kubernetes = { source = "hashicorp/kubernetes" }
  }
}

variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "quota" {
  description = "Optional Kubernetes resource quota."
  type        = map(string)
  default     = {}
}

variable "restrict_network" {
  description = "Default-deny ingress and egress. Workload NetworkPolicies grant access."
  type        = bool
  default     = true
}

variable "pod_security" {
  description = "Kubernetes Pod Security Admission enforcement level."
  type        = string
  default     = "restricted"
  validation {
    condition     = contains(["baseline", "restricted"], var.pod_security)
    error_message = "Choose baseline or restricted Pod Security Admission."
  }
}

locals {
  labels = {
    "app.kubernetes.io/managed-by" = "terraform"
    "idea-finder.io/environment"   = var.environment
  }
}

resource "kubernetes_namespace_v1" "this" {
  metadata {
    name = var.name
    labels = merge(local.labels, {
      "pod-security.kubernetes.io/enforce" = var.pod_security
      "pod-security.kubernetes.io/audit"   = "restricted"
      "pod-security.kubernetes.io/warn"    = "restricted"
    })
  }
}

resource "kubernetes_resource_quota_v1" "this" {
  count = length(var.quota) > 0 ? 1 : 0

  metadata {
    name      = "platform-budget"
    namespace = kubernetes_namespace_v1.this.metadata[0].name
    labels    = local.labels
  }
  spec {
    hard = var.quota
  }
}

resource "kubernetes_network_policy_v1" "default_deny" {
  count = var.restrict_network ? 1 : 0

  metadata {
    name      = "platform-default-deny"
    namespace = kubernetes_namespace_v1.this.metadata[0].name
    labels    = local.labels
  }
  spec {
    pod_selector {}
    policy_types = ["Ingress", "Egress"]
  }
}

output "name" {
  value = kubernetes_namespace_v1.this.metadata[0].name
}
