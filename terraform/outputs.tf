output "region" {
  value = var.region
}

output "s3_public_bucket" {
  value = module.s3_public.bucket
}

output "s3_static_bucket" {
  value = module.s3_static.bucket
}

output "s3_private_bucket" {
  value = module.s3_private.bucket
}

output "cloudfront_distribution_id" {
  value = aws_cloudfront_distribution.main.id
}

output "cloudfront_domain_name" {
  value = aws_cloudfront_distribution.main.domain_name
}

output "app_iam_user_name" {
  value = aws_iam_user.app.name
}

output "origin_auth_password" {
  description = "Basic-auth password (username `cloudfront`) CloudFront presents to the origin. Goes into the ingress htpasswd Secret."
  value       = random_password.origin_verify.result
  sensitive   = true
}
