variable "environment" {
  description = "Select the independent development or staging state."
  type        = string
  validation {
    condition     = contains(["development", "staging"], var.environment)
    error_message = "Select development or staging."
  }
}

variable "repository" {
  description = "Public HTTPS Git repository without embedded credentials."
  type        = string
  default     = "https://github.com/OpenTechIL/idea-finder.git"
  validation {
    condition     = can(regex("^https://[A-Za-z0-9.-]+/[A-Za-z0-9/_.-]+[.]git$", var.repository))
    error_message = "Use an HTTPS Git repository URL without credentials, query, or fragment."
  }
}

variable "revision" {
  description = "Immutable Git commit for the Argo CD application source."
  type        = string
  validation {
    condition     = can(regex("^[a-f0-9]{40}$", var.revision))
    error_message = "Use a full lowercase Git commit SHA."
  }
}

variable "app_image" {
  description = "Application image pinned by digest or preloaded into the cluster."
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9._:/-]*(@sha256:[a-f0-9]{64})?$", var.app_image))
    error_message = "Provide an image reference without credentials."
  }
}

variable "local_app_image" {
  description = "Permit a preloaded image and set the chart image pull policy to Never."
  type        = bool
  default     = false
}

variable "profile" {
  description = "Select the dashboard alone or the PostgreSQL/Kafka stack."
  type        = string
  default     = "sqlite"
  validation {
    condition     = contains(["sqlite", "streaming"], var.profile)
    error_message = "Use sqlite or streaming."
  }
}

variable "automated_sync" {
  description = "Enable Argo CD self-heal with manual pruning."
  type        = bool
  default     = false
}

locals {
  name      = "idea-${var.environment}"
  streaming = var.profile == "streaming"
  project   = yamldecode(file("${path.module}/../../kubernetes/argocd/project.yaml")).spec
  source    = yamldecode(file("${path.module}/../../kubernetes/argocd/application.yaml")).spec.source
  budget = {
    "requests.cpu"           = var.environment == "staging" ? "12" : "8"
    "requests.memory"        = var.environment == "staging" ? "16Gi" : "12Gi"
    "limits.cpu"             = var.environment == "staging" ? "24" : "16"
    "limits.memory"          = var.environment == "staging" ? "32Gi" : "24Gi"
    "requests.storage"       = var.environment == "staging" ? "96Gi" : "64Gi"
    "persistentvolumeclaims" = "16"
    "pods"                   = "36"
  }
}

data "kubernetes_namespace_v1" "argocd" {
  metadata {
    name = "argocd"
  }
}

resource "terraform_data" "image_policy" {
  lifecycle {
    precondition {
      condition     = var.local_app_image || can(regex("@sha256:[a-f0-9]{64}$", var.app_image))
      error_message = "Use a digest-pinned application image unless loading a local image."
    }
  }
}

module "namespace" {
  source      = "../modules/namespace"
  name        = local.name
  environment = var.environment
  quota       = local.budget
  depends_on  = [data.kubernetes_namespace_v1.identity, terraform_data.image_policy]
}

module "gitops" {
  source    = "../modules/gitops"
  name      = local.name
  namespace = data.kubernetes_namespace_v1.argocd.metadata[0].name
  project = merge(local.project, {
    sourceRepos  = [var.repository]
    destinations = [{ server = "https://kubernetes.default.svc", namespace = module.namespace.name }]
  })
  application = {
    destination = {
      server    = "https://kubernetes.default.svc"
      namespace = module.namespace.name
    }
    source = {
      repoURL        = var.repository
      targetRevision = var.revision
      path           = local.source.path
      helm = {
        valuesObject = {
          app = {
            image           = var.app_image
            imagePullPolicy = var.local_app_image ? "Never" : "IfNotPresent"
          }
          delivery   = { postSync = true }
          ollama     = { enabled = local.streaming }
          monitoring = { enabled = local.streaming }
          postgresql = { enabled = local.streaming }
          kafka      = { enabled = local.streaming }
          tracing    = { enabled = local.streaming }
        }
      }
    }
    syncPolicy = merge(
      { syncOptions = ["PruneLast=true"] },
      var.automated_sync ? { automated = { selfHeal = true, prune = false } } : {},
    )
  }
}

output "namespace" {
  value = module.namespace.name
}

output "application" {
  value = local.name
}

output "revision" {
  value = var.revision
}
