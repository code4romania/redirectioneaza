resource "aws_cloudfront_distribution" "main" {
  price_class     = "PriceClass_100"
  enabled         = true
  is_ipv6_enabled = true
  http_version    = "http2and3"
  comment         = "${local.namespace} (code4ro-k8s)"

  # The aliases still belong to terraform-old's distribution until cutover:
  # CloudFront rejects an alias that is attached to another distribution.
  aliases = var.cutover ? local.domains : []

  # Shared Hetzner LB in front of the code4ro-k8s ingress.
  origin {
    domain_name = var.origin_domain
    origin_id   = local.main_origin_id

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }

    # Basic-auth credential CloudFront presents to the ingress, which enforces
    # it from a Secret (ingress-nginx auth-type: basic). Overwrites any viewer
    # Authorization header; the app doesn't use that header.
    custom_header {
      name  = "Authorization"
      value = "Basic ${base64encode("cloudfront:${random_password.origin_verify.result}")}"
    }
  }

  origin {
    domain_name              = module.s3_public.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.oac.id
    origin_id                = module.s3_public.id
  }

  origin {
    domain_name              = module.s3_static.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.oac.id
    origin_id                = module.s3_static.id
  }

  # Static
  ordered_cache_behavior {
    path_pattern               = "/static/*"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD", "OPTIONS"]
    target_origin_id           = module.s3_static.id
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" #Managed-CachingOptimized
    origin_request_policy_id   = "88a5eaf4-2fd4-4709-b370-b4c650ea3fcf" #Managed-CORS-S3Origin
    response_headers_policy_id = "eaab4381-ed33-4a86-88ca-d9558dc6cd63" #Managed-CORS-with-preflight-and-SecurityHeadersPolicy
    viewer_protocol_policy     = "redirect-to-https"
    compress                   = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.www_redirect.arn
    }
  }

  # Logos
  ordered_cache_behavior {
    path_pattern               = "/logos/*"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD", "OPTIONS"]
    target_origin_id           = module.s3_public.id
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" #Managed-CachingOptimized
    origin_request_policy_id   = "88a5eaf4-2fd4-4709-b370-b4c650ea3fcf" #Managed-CORS-S3Origin
    response_headers_policy_id = "eaab4381-ed33-4a86-88ca-d9558dc6cd63" #Managed-CORS-with-preflight-and-SecurityHeadersPolicy
    viewer_protocol_policy     = "redirect-to-https"
    compress                   = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.www_redirect.arn
    }
  }

  # Sample forms
  ordered_cache_behavior {
    path_pattern               = "/ngo-forms/*"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD", "OPTIONS"]
    target_origin_id           = module.s3_public.id
    cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" #Managed-CachingDisabled
    origin_request_policy_id   = "88a5eaf4-2fd4-4709-b370-b4c650ea3fcf" #Managed-CORS-S3Origin
    response_headers_policy_id = "eaab4381-ed33-4a86-88ca-d9558dc6cd63" #Managed-CORS-with-preflight-and-SecurityHeadersPolicy
    viewer_protocol_policy     = "redirect-to-https"
    compress                   = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.www_redirect.arn
    }
  }

  # Logged in container
  dynamic "ordered_cache_behavior" {
    for_each = [
      "/admin/*",
      "/api/*",
      "/cron/*",
      "/date-cont/*",
      "/download/*",
      "/health/",
      "/login/*",
      "/ong/*",
      "/organizatia-mea/*",
      "/password/*",
      "/recuperare-parola/*",
      "/verify/*",
      "/*/semnatura/",
      "/*/succes/",
    ]

    content {
      path_pattern               = ordered_cache_behavior.value
      allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
      cached_methods             = ["GET", "HEAD", "OPTIONS"]
      target_origin_id           = local.main_origin_id
      cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" #Managed-CachingDisabled
      origin_request_policy_id   = "33f36d7e-f396-46d9-90e0-52428a34d9dc" #Managed-AllViewerAndCloudFrontHeaders-2022-06 (forwards Host + CloudFront-Forwarded-Proto)
      response_headers_policy_id = "67f7725c-6f97-4210-82d7-5512b31e9d03" #Managed-SecurityHeadersPolicy
      viewer_protocol_policy     = "redirect-to-https"
      compress                   = true

      function_association {
        event_type   = "viewer-request"
        function_arn = aws_cloudfront_function.www_redirect.arn
      }
    }
  }

  # Public Container
  default_cache_behavior {
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD", "OPTIONS"]
    target_origin_id           = local.main_origin_id
    cache_policy_id            = aws_cloudfront_cache_policy.default.id
    origin_request_policy_id   = "33f36d7e-f396-46d9-90e0-52428a34d9dc" #Managed-AllViewerAndCloudFrontHeaders-2022-06 (forwards Host + CloudFront-Forwarded-Proto)
    response_headers_policy_id = "67f7725c-6f97-4210-82d7-5512b31e9d03" #Managed-SecurityHeadersPolicy
    viewer_protocol_policy     = "redirect-to-https"
    compress                   = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.www_redirect.arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # Before cutover: default *.cloudfront.net certificate (no aliases).
  # At cutover: the validated ACM certificate for the apex + wildcard.
  viewer_certificate {
    cloudfront_default_certificate = !var.cutover
    acm_certificate_arn            = var.cutover ? one(aws_acm_certificate_validation.main[*].certificate_arn) : null
    ssl_support_method             = var.cutover ? "sni-only" : null
    minimum_protocol_version       = var.cutover ? "TLSv1.2_2021" : "TLSv1"
  }
}

# Cache policy / function names are global per AWS account: the "-k8s" infix
# avoids colliding with the ones terraform-old still owns.
resource "aws_cloudfront_cache_policy" "default" {
  name        = "${local.namespace}-k8s-cache-policy"
  min_ttl     = 1
  default_ttl = 60
  max_ttl     = 300

  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_brotli = true
    enable_accept_encoding_gzip   = true

    cookies_config {
      cookie_behavior = "all"
    }

    headers_config {
      header_behavior = "whitelist"

      headers {
        items = [
          "Host",
        ]
      }
    }

    query_strings_config {
      query_string_behavior = "all"
    }
  }
}

resource "aws_cloudfront_origin_access_control" "oac" {
  name                              = module.s3_public.id
  description                       = ""
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "www_redirect" {
  name    = "${local.namespace}-k8s-www-redirect"
  runtime = "cloudfront-js-1.0"
  comment = "Redirects www.${var.domain_name} to ${var.domain_name}"
  publish = true
  code    = file("${path.module}/functions/www-redirect.js")
}
