resource "aws_acm_certificate" "main" {
  provider          = aws.acm
  validation_method = "DNS"
  domain_name       = var.domain_name
  subject_alternative_names = [
    "*.${var.domain_name}",
  ]

  lifecycle {
    create_before_destroy = true
  }
}

# ACM reuses the same validation CNAME for a given domain in a given account,
# and the apex and wildcard share one record. terraform-old already manages that
# record, so the certificate above validates before cutover without any record
# here. At cutover terraform-old forgets the record (never destroys it) and this
# root takes it over with allow_overwrite. See RUNBOOK.md.
resource "aws_route53_record" "acm_validation" {
  for_each = var.cutover ? {
    for dvo in aws_acm_certificate.main.domain_validation_options : dvo.domain_name => {
      name   = dvo.resource_record_name
      record = dvo.resource_record_value
      type   = dvo.resource_record_type
    }
  } : {}

  allow_overwrite = true
  name            = each.value.name
  records         = [each.value.record]
  ttl             = 60
  type            = each.value.type
  zone_id         = data.aws_route53_zone.main.zone_id
}

resource "aws_acm_certificate_validation" "main" {
  count = var.cutover ? 1 : 0

  provider                = aws.acm
  certificate_arn         = aws_acm_certificate.main.arn
  validation_record_fqdns = distinct([for record in aws_route53_record.acm_validation : record.fqdn])
}
