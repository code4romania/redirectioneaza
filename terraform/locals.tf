locals {
  namespace = "redirectioneaza-${var.env}"

  domains = [
    var.domain_name,
    "*.${var.domain_name}",
  ]

  main_origin_id = "k8s-ingress"
}
