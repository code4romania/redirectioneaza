variable "env" {
  description = "Environment"
  type        = string
  default     = "staging"

  validation {
    condition     = contains(["production", "staging", "development"], var.env)
    error_message = "Allowed values for env are \"production\", \"staging\" or \"development\"."
  }
}

variable "region" {
  description = "Region for S3, SES and the app IAM resources"
  type        = string
  default     = "eu-central-1"
}

variable "domain_name" {
  description = "Domain name used by the application. Must belong to the Route 53 zone defined in `route_53_zone_id`."
  type        = string
}

variable "route_53_zone_id" {
  description = "ID of the existing Route 53 hosted zone for `domain_name`."
  type        = string
}

variable "origin_domain" {
  description = "DNS name of the shared Hetzner load balancer in front of the code4ro-k8s ingress. CloudFront connects to it over HTTPS only."
  type        = string

  validation {
    condition     = can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,}$", var.origin_domain))
    error_message = "origin_domain must be a lowercase DNS hostname (CloudFront custom origins cannot be IP addresses)."
  }
}

variable "cutover" {
  description = "When true, attach the aliases + ACM certificate to the CloudFront distribution and take over the DNS records still owned by terraform-old (A/AAAA, ACM validation, _dmarc, mail.). See RUNBOOK.md."
  type        = bool
  default     = false
}
