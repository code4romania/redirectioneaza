module "s3_public" {
  source  = "code4romania/s3/aws"
  version = "0.1.0"

  name   = "${local.namespace}-public"
  policy = data.aws_iam_policy_document.s3_cloudfront_public.json
}

module "s3_static" {
  source  = "code4romania/s3/aws"
  version = "0.1.0"

  name   = "${local.namespace}-static"
  policy = data.aws_iam_policy_document.s3_cloudfront_static.json
}

module "s3_private" {
  source  = "code4romania/s3/aws"
  version = "0.1.0"

  name   = "${local.namespace}-private"
  policy = data.aws_iam_policy_document.s3_cloudfront_private.json
}
