terraform {
  required_providers {
    helm = { source = "hashicorp/helm" }
  }
}

variable "namespace" {
  type = string
}

variable "chart_version" {
  type    = string
  default = "9.1.4" # Argo CD v3.2.0, matching the existing local install.
}

resource "helm_release" "controller" {
  name       = "argocd"
  namespace  = var.namespace
  repository = "https://argoproj.github.io/argo-helm"
  chart      = "argo-cd"
  version    = var.chart_version

  atomic          = true
  cleanup_on_fail = true
  wait            = true
  wait_for_jobs   = true
  timeout         = 300
  max_history     = 3

  values = [yamlencode({
    configs = {
      cm     = { "admin.enabled" = "false" }
      params = { "server.insecure" = false }
    }
    crds           = { install = true, keep = true }
    dex            = { enabled = false }
    applicationSet = { enabled = false }
    notifications  = { enabled = false }
    server         = { service = { type = "ClusterIP" } }
  })]
}

output "release" {
  value = helm_release.controller.name
}
