# Basic-auth password CloudFront uses towards the origin (username `cloudfront`,
# sent as an `Authorization: Basic` origin header). The ingress rejects requests
# without it with 401. Rotation: RUNBOOK.md, step 7.
resource "random_password" "origin_verify" {
  length  = 48
  special = false
}
