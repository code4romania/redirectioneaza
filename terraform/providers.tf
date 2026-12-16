terraform {
  # Exact pins: only releases published before 2026-12-04 (HCSEC-2026-64).
  #   terraform        1.17.3  (2026-12-02)
  #   hashicorp/aws    5.100.0 (2025-06-12) – last 5.x; code4romania/s3/aws 0.1.0 needs ~> 5.95
  required_version = "1.17.3"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "5.100.0"
    }
  }

  cloud {
    hostname     = "terrakube-api.serval-mark.ts.net"
    organization = "code4romania"

    workspaces {
      name    = "redirectioneaza-production"
      project = "redirectioneaza"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      app = "redirectioneaza"
      env = var.env
    }
  }
}

provider "aws" {
  alias  = "acm"
  region = "us-east-1"

  default_tags {
    tags = {
      app = "redirectioneaza"
      env = var.env
    }
  }
}
