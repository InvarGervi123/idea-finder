terraform {
  required_providers {
    helm = { source = "hashicorp/helm" }
  }
}

variable "name" {
  type = string
}

variable "namespace" {
  type = string
}

variable "project" {
  description = "Scoped Argo CD AppProject specification from the repository template."
  type        = any
}

variable "application" {
  description = "Initial Git source, destination, and sync policy."
  type        = any
}

resource "helm_release" "seed" {
  name      = var.name
  namespace = var.namespace
  chart     = "${path.module}/chart"

  atomic          = true
  cleanup_on_fail = true
  wait            = true
  timeout         = 120
  max_history     = 3

  values = [yamlencode({
    project     = var.project
    application = var.application
  })]
}
