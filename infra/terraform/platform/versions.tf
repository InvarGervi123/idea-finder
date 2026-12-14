terraform {
  required_version = "= 1.15.9"
  backend "local" {}

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "= 2.38.0"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "= 3.1.1"
    }
  }
}

variable "kubeconfig" {
  description = "Absolute path to the operator-managed kubeconfig."
  type        = string
}

variable "context" {
  description = "Exact Kubernetes context to provision."
  type        = string
}

variable "cluster_uid" {
  description = "UID of the target cluster's kube-system namespace."
  type        = string
}

provider "kubernetes" {
  config_path    = var.kubeconfig
  config_context = var.context
}

provider "helm" {
  kubernetes = {
    config_path    = var.kubeconfig
    config_context = var.context
  }
}

data "kubernetes_namespace_v1" "identity" {
  metadata {
    name = "kube-system"
  }
  lifecycle {
    postcondition {
      condition     = self.metadata[0].uid == var.cluster_uid
      error_message = "The configured context does not match the expected Kubernetes cluster UID."
    }
  }
}
