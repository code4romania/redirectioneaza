# Domain
resource "aws_sesv2_email_identity" "main" {
  email_identity         = var.domain_name
  configuration_set_name = aws_sesv2_configuration_set.main.configuration_set_name
}

# Configuration set
resource "aws_sesv2_configuration_set" "main" {
  configuration_set_name = local.namespace

  delivery_options {
    tls_policy = "REQUIRE"
  }

  sending_options {
    sending_enabled = true
  }

  reputation_options {
    reputation_metrics_enabled = true
  }
}

# DKIM (Easy DKIM tokens are per region, so these don't collide with eu-west-1's)
resource "aws_route53_record" "dkim" {
  count   = 3
  zone_id = data.aws_route53_zone.main.zone_id
  name    = "${element(aws_sesv2_email_identity.main.dkim_signing_attributes[0].tokens, count.index)}._domainkey.${aws_sesv2_email_identity.main.email_identity}"
  type    = "CNAME"
  ttl     = "600"
  records = ["${element(aws_sesv2_email_identity.main.dkim_signing_attributes[0].tokens, count.index)}.dkim.amazonses.com"]
}

# MAIL FROM
# SES accepts a single MX on the MAIL FROM domain and may take up to 72h to
# detect a change. USE_DEFAULT_VALUE (terraform-old used REJECT_MESSAGE) keeps
# mail flowing with an amazonses.com MAIL FROM until the eu-central-1 MX is
# detected; DMARC still passes through the aligned DKIM signature.
resource "aws_sesv2_email_identity_mail_from_attributes" "main" {
  email_identity         = aws_sesv2_email_identity.main.email_identity
  mail_from_domain       = "mail.${aws_sesv2_email_identity.main.email_identity}"
  behavior_on_mx_failure = "USE_DEFAULT_VALUE"
}

# The records below share names with records terraform-old owns; they are only
# created at cutover and take the existing records over in place.

# DMARC
resource "aws_route53_record" "txt_dmarc" {
  count = var.cutover ? 1 : 0

  allow_overwrite = true
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = "_dmarc.${aws_sesv2_email_identity.main.email_identity}"
  type            = "TXT"
  ttl             = "600"
  records         = ["v=DMARC1; p=quarantine;"]
}

resource "aws_route53_record" "mail_from_mx" {
  count = var.cutover ? 1 : 0

  allow_overwrite = true
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = "mail.${aws_sesv2_email_identity.main.email_identity}"
  type            = "MX"
  ttl             = "300"
  records         = ["10 feedback-smtp.${var.region}.amazonses.com"]
}

resource "aws_route53_record" "mail_from_spf" {
  count = var.cutover ? 1 : 0

  allow_overwrite = true
  zone_id         = data.aws_route53_zone.main.zone_id
  name            = "mail.${aws_sesv2_email_identity.main.email_identity}"
  type            = "TXT"
  ttl             = "300"
  records         = ["v=spf1 include:amazonses.com include:_spf.google.com include:sendgrid.net ~all"]
}
