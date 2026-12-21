# Bucket policies: CloudFront (OAC) may read public + static; private is denied.

data "aws_iam_policy_document" "s3_cloudfront_public" {
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${module.s3_public.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.main.arn]
    }
  }
}

data "aws_iam_policy_document" "s3_cloudfront_static" {
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${module.s3_static.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.main.arn]
    }
  }
}

data "aws_iam_policy_document" "s3_cloudfront_private" {
  statement {
    effect    = "Deny"
    actions   = ["s3:GetObject"]
    resources = ["${module.s3_private.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.main.arn]
    }
  }
}

# App identity. The cluster is not on AWS, so the app authenticates with a
# static access key. The key is deliberately NOT managed here (it would land in
# state): create it with `aws iam create-access-key` (RUNBOOK.md, step 4).
resource "aws_iam_user" "app" {
  name = "${local.namespace}-app"
}

data "aws_iam_policy_document" "app" {
  statement {
    sid = "S3Buckets"
    actions = [
      "s3:ListBucket",
    ]

    resources = [
      module.s3_public.arn,
      module.s3_static.arn,
      module.s3_private.arn,
    ]
  }

  statement {
    sid = "S3Objects"
    actions = [
      "s3:GetObject",
      "s3:DeleteObject",
      "s3:GetObjectAcl",
      "s3:PutObjectAcl",
      "s3:PutObject",
    ]

    resources = [
      "${module.s3_public.arn}/*",
      "${module.s3_static.arn}/*",
      "${module.s3_private.arn}/*",
    ]
  }

  statement {
    sid = "SESSend"
    actions = [
      "ses:SendEmail",
      "ses:SendRawEmail",
    ]

    resources = [
      aws_sesv2_email_identity.main.arn,
      aws_sesv2_configuration_set.main.arn,
    ]
  }
  statement {
    sid = "SESAccountRead"
    actions = [
      "ses:GetAccount",
      "ses:ListIdentities",
      "ses:GetSendStatistics",
    ]

    resources = ["*"]
  }
}

resource "aws_iam_user_policy" "app" {
  name   = "${local.namespace}-app"
  user   = aws_iam_user.app.name
  policy = data.aws_iam_policy_document.app.json
}
