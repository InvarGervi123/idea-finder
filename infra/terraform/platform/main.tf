module "argocd_namespace" {
  source           = "../modules/namespace"
  name             = "argocd"
  environment      = "platform"
  pod_security     = "baseline"
  restrict_network = false
  depends_on       = [data.kubernetes_namespace_v1.identity]
}

module "argocd" {
  source    = "../modules/argocd"
  namespace = module.argocd_namespace.name
}

output "argocd_namespace" {
  value = module.argocd_namespace.name
}

output "argocd_release" {
  value = module.argocd.release
}

output "cluster_uid" {
  value = data.kubernetes_namespace_v1.identity.metadata[0].uid
}
