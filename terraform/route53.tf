# Apex + wildcard alias records. terraform-old owns records with these names
# until cutover; allow_overwrite turns the takeover into an in-place UPSERT, so
# there is no window without a record.
#
# evaluate_target_health is false: Route 53 does not allow true for CloudFront
# alias targets (terraform-old set true).

resource "aws_route53_record" "ipv4" {
  for_each = var.cutover ? toset(local.domains) : toset([])

  allow_overwrite = true
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = each.value
  type            = "A"

  alias {
    name                   = aws_cloudfront_distribution.main.domain_name
    zone_id                = aws_cloudfront_distribution.main.hosted_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "ipv6" {
  for_each = var.cutover ? toset(local.domains) : toset([])

  allow_overwrite = true
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = each.value
  type            = "AAAA"

  alias {
    name                   = aws_cloudfront_distribution.main.domain_name
    zone_id                = aws_cloudfront_distribution.main.hosted_zone_id
    evaluate_target_health = false
  }
}
