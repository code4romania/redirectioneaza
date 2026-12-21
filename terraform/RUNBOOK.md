# Runbook: redirectioneaza on code4ro-k8s (AWS side)

This root (`terraform/`) owns only the AWS pieces the app still needs, all newly created:

| Resource | Region |
|---|---|
| S3 (`public`, `static`, `private`) | eu-central-1 |
| CloudFront in front of the shared Hetzner LB | global |
| ACM certificate | us-east-1 |
| Route 53 records | global |
| SES v2 identity and config set | eu-central-1 |
| App IAM user | global |

It imports nothing from `terraform-old/`, which ran in **eu-west-1** in the same account.

`var.cutover` (default `false`) gates everything that collides with what `terraform-old` owns:

- the CloudFront aliases and the ACM viewer certificate;
- the apex and wildcard A/AAAA records;
- the ACM validation CNAME;
- `_dmarc` TXT;
- `mail.` MX and SPF TXT.

All other resources are created on the first apply.

> ⚠️ **Never flip `cutover` back to `false` after cutover.** Once `cutover` is `true`, this root owns the records listed above. Setting it to `false` would **delete** them: the site goes offline, mail breaks, and ACM renewal stops. For a rollback, see step 9.6.

Shell variables used below (fill in your values):

```bash
export DOMAIN=redirectioneaza.ro            # var.domain_name
export ZONE_ID=Z0000000000000                # var.route_53_zone_id
export ENV=production                        # var.env
export NS=redirectioneaza-$ENV               # local.namespace
export ORIGIN=lb.example.org                 # var.origin_domain (shared Hetzner LB)
```

---

## 1. Terrakube workspace and backend

1. In Terrakube (`terrakube-api.serval-mark.ts.net`, organization `code4romania`), create the workspace `redirectioneaza-production` in project `redirectioneaza` (CLI-driven / API workflow). The `cloud {}` block in `providers.tf` already points there.
   - Pin its Terraform version to **1.17.3**. `providers.tf` pins `required_version = "1.17.3"` exactly.
   - The old root lives in the same organization and project, in workspace `redirectioneaza-production-old` (`terraform-old/providers.tf`). Steps 5 and 9 call it "the old workspace".
2. Authenticate and initialise:
   ```bash
   cd terraform
   terraform login terrakube-api.serval-mark.ts.net
   terraform init
   ```
3. Workspace variables (Terraform category, all non-secret):

   | Variable | Value |
   |---|---|
   | `env` | `production` |
   | `region` | `eu-central-1` (default; may be omitted) |
   | `domain_name` | the apex, e.g. `redirectioneaza.ro` |
   | `route_53_zone_id` | the existing hosted zone ID, same as `terraform-old` |
   | `origin_domain` | DNS name of the shared Hetzner LB. It must be a hostname, not an IP. Its certificate must cover `$DOMAIN` and `*.$DOMAIN` (step 7). |
   | `cutover` | `false` |

4. AWS credentials for the workspace: environment variables or Terrakube dynamic credentials.
   - They need rights on S3, CloudFront, ACM (us-east-1), Route 53, SES and IAM.
   - The variables are `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN` if you use one.
   - Mark them sensitive.

Every secret-bearing variable of the old root is gone: seed admin, Sentry, reCAPTCHA, Cognito and NGO Hub. These values now live only in the cluster's secret store (step 5).

### Pre-flight checks (read-only, before the first apply)

```bash
# No SES identity for the domain may exist yet in eu-central-1 (the old one is in eu-west-1).
aws sesv2 get-email-identity --email-identity "$DOMAIN" --region eu-central-1   # expect NotFoundException

# CloudFront names are account-global. This root uses "-k8s-" names to avoid
# terraform-old's "$NS-cache-policy" / "$NS-www-redirect"; confirm they are free:
aws cloudfront list-cache-policies --type custom --query "CachePolicyList.Items[].CachePolicy.CachePolicyConfig.Name"
aws cloudfront list-functions --query "FunctionList.Items[].Name"
```

## 2. Request SES production access in eu-central-1

The account is in the SES sandbox in eu-central-1, because production access is per region. Approval can take about a day, so request it now.

```bash
aws sesv2 put-account-details --region eu-central-1 \
  --production-access-enabled \
  --mail-type TRANSACTIONAL \
  --website-url "https://$DOMAIN" \
  --contact-language EN \
  --use-case-description "Transactional email for redirectioneaza.ro (Code for Romania): account verification, password resets and NGO notifications. Same use case as our existing eu-west-1 production sending, which is moving to eu-central-1."

# Check later:
aws sesv2 get-account --region eu-central-1 \
  --query '{production:ProductionAccessEnabled,status:EnforcementStatus,quota:SendQuota}'
```

## 3. First apply (`cutover = false`) and checks

Queue a run in Terrakube, or run `terraform apply` locally against the workspace. Review the plan:

- It should contain **only creates**.
- It should contain no `aws_route53_record.ipv4`, `ipv6`, `acm_validation`, `txt_dmarc` or `mail_from_*` records.

After the apply:

```bash
terraform output                                  # region, bucket names, CF id/domain, IAM user
terraform output -raw origin_auth_password        # sensitive. Basic-auth password for the ingress Secret (step 7)
```

### 3a. ACM: the validation CNAMEs are the ones terraform-old already manages

ACM uses the same validation CNAME for a given domain in a given account, and the apex and wildcard share it. So the new certificate should become `ISSUED` **without this root creating any record**. Check it:

```bash
# The root has no ACM outputs; read the new certificate's ARN from state (read-only).
export ACM_ARN=$(terraform state show -no-color aws_acm_certificate.main | awk -F'"' '/^ *arn *=/ {print $2; exit}')

# Status, plus the validation CNAME ACM wants for each name:
aws acm describe-certificate --region us-east-1 --certificate-arn "$ACM_ARN" \
  --query 'Certificate.{Status:Status,Validation:DomainValidationOptions[].[DomainName,ValidationStatus,ResourceRecord.Name,ResourceRecord.Value]}'

# The validation CNAMEs already in the zone (managed by terraform-old):
aws route53 list-resource-record-sets --hosted-zone-id "$ZONE_ID" \
  --query "ResourceRecordSets[?Type=='CNAME' && starts_with(Name, '_')].[Name,ResourceRecords[0].Value]" --output text
```

- **Expected:** name and value match an existing record, and the status is `ISSUED` within about 30 minutes.
- **If the name differs,** the gating assumption is wrong. Don't create the record by hand, and stop and revisit `acm.tf`. A differing name can't collide, so the record could then be created unconditionally.

### 3b. SES

```bash
aws sesv2 get-email-identity --email-identity "$DOMAIN" --region eu-central-1 \
  --query '{dkim:DkimAttributes.Status,sending:VerifiedForSendingStatus,mailFrom:MailFromAttributes.MailFromDomainStatus,onMxFailure:MailFromAttributes.BehaviorOnMxFailure}'
```

- **Expected:** `dkim = SUCCESS` and `sending = true`. Detection can take minutes to hours, up to 72h.
- **Expected and fine before cutover:** `mailFrom` = `PENDING` or `FAILED`.
  - `mail.$DOMAIN` MX still points to `feedback-smtp.eu-west-1.amazonses.com`.
  - SES allows exactly one MX there.
  - With `USE_DEFAULT_VALUE`, mail is still sent with an `amazonses.com` MAIL FROM. DMARC still passes via the aligned Easy DKIM signature.

## 4. App access key (kept out of Terraform state)

```bash
aws iam create-access-key --user-name "$NS-app" --output json
```

- Copy `AccessKeyId` and `SecretAccessKey` straight into the cluster's secret store as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.
- Don't save the output to disk or paste it into chat or tickets.
- Rotation:
  1. Create a second key (IAM allows 2).
  2. Roll the deployment.
  3. Run `aws iam delete-access-key --user-name "$NS-app" --access-key-id <old>`.

The user's inline policy allows:

- `s3:ListBucket` on the 3 buckets;
- Get, Put and Delete on objects, plus Get/PutObjectAcl, on the 3 buckets;
- `ses:SendEmail` and `ses:SendRawEmail` on the eu-central-1 identity and configuration set only;
- `ses:GetAccount`, `ses:ListIdentities` and `ses:GetSendStatistics` on `*`. django-ses calls `GetAccount` before sending, and these actions don't support resource-level permissions.

The old role's `s3:HeadBucket` was dropped: it isn't a real IAM action, and `s3:ListBucket` covers HeadBucket.

### How the app picks up AWS credentials and region (`backend/redirectioneaza/settings/`)

**Credentials:** explicit environment variables.

- S3, `storages.py:48-53`:
  - It uses `AWS_S3_SESSION_PROFILE` if set.
  - Otherwise, if `AWS_ACCESS_KEY_ID` is set, it passes `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` to django-storages.
- SES, `email.py:30-32`:
  - If `AWS_ACCESS_KEY_ID` is set, it hands the same pair to django-ses.
- With neither set, boto3's default chain applies. That's no use off AWS, so **both variables are required on k8s**.

**Region:**

- S3 uses `AWS_S3_REGION_NAME`, falling back to `AWS_REGION_NAME` (`storages.py:41`).
- SES uses `AWS_SES_REGION_NAME`, falling back to `AWS_REGION_NAME` (`email.py:23`).
- The endpoint is `email.<region>.amazonaws.com` (`email.py:24`).
- Setting **`AWS_REGION_NAME=eu-central-1`** covers both.

**SES API:** django-ses uses the SES v2 API by default (`AWS_SES_USE_V2`, `email.py:28`). The configuration set comes from `AWS_SES_CONFIGURATION_SET_NAME` (`email.py:20`).

## 5. Env vars and secrets for the GitOps deployment

Source: the `environment` and `secrets` blocks in `terraform-old/main.tf`, plus the app settings.

Legend:

- **unchanged**: same value as the old stack.
- **changed**: new value, from `terraform output`.
- **new**: not set in the old stack.
- **ext-DB**: supplied by the external PostgreSQL.

### Plain environment (ConfigMap / values)

| Variable | Status | Value |
|---|---|---|
| `DEBUG` | unchanged | `False` |
| `LOG_LEVEL` | unchanged | `WARNING` |
| `ENABLE_DJANGO_ADMIN` | unchanged | `True` |
| `ENABLE_CACHE` | unchanged | `False` |
| `USE_S3` | unchanged | `True` |
| `PROXY_SSL_HEADER` | unchanged | `HTTP_CLOUDFRONT_FORWARDED_PROTO`. CloudFront forwards `CloudFront-Forwarded-Proto` through the managed AllViewerAndCloudFrontHeaders policy. Only requests that come through CloudFront reach the app (the ingress requires CloudFront's basic-auth credential, step 7.3), so the header can't be spoofed through the LB. |
| `APEX_DOMAIN` | unchanged | `$DOMAIN` |
| `AWS_S3_PUBLIC_CUSTOM_DOMAIN` | unchanged | `$DOMAIN` |
| `AWS_S3_STATIC_CUSTOM_DOMAIN` | unchanged | `$DOMAIN` |
| `AWS_S3_STORAGE_DEFAULT_BUCKET_NAME` | **changed** | `terraform output -raw s3_private_bucket` |
| `AWS_S3_STORAGE_PUBLIC_BUCKET_NAME` | **changed** | `terraform output -raw s3_public_bucket` |
| `AWS_S3_STORAGE_STATIC_BUCKET_NAME` | **changed** | `terraform output -raw s3_static_bucket` |
| `AWS_S3_PUBLIC_ACL` | unchanged | `private` |
| `AWS_S3_STATIC_ACL` | unchanged | `private` |
| `AWS_S3_STATIC_PREFIX` | unchanged | `static` |
| `AWS_REGION_NAME` | **changed** | `eu-central-1` (was the old workspace's region, eu-west-1) |
| `EMAIL_BACKEND` | unchanged | `django_ses.SESBackend` |
| `DEFAULT_FROM_EMAIL` | unchanged | `no-reply@$DOMAIN` |
| `AWS_SES_CONFIGURATION_SET_NAME` | **new** (recommended) | `$NS`, i.e. `redirectioneaza-production`. `ses.tf` names the configuration set after `local.namespace`, and there is no output for it. If unset, django-ses sends without one and the identity's default set (the same set) applies. Setting it is explicit, and the IAM policy allows it. |
| `SENTRY_TRACES_SAMPLE_RATE` | unchanged | `0.3` |
| `SENTRY_PROFILES_SAMPLE_RATE` | unchanged | `0.5` |
| `GUNICORN_WORKERS_COUNT` | unchanged | `3` |
| `GUNICORN_WORKERS_TIMEOUT` | unchanged | `60` |
| `DJANGO_Q_WORKERS_COUNT` | unchanged | `2` |
| `DJANGO_Q_RECYCLE_RATE` | unchanged | `50` |
| `DJANGO_Q_TIMEOUT_SECONDS` | unchanged | `1200` |
| `DJANGO_Q_RETRY_AFTER_TIMEOUT_SECONDS` | unchanged | `120` |
| `DJANGO_Q_POLL_SECONDS` | unchanged | `4` |
| `TIMEDELTA_FORMS_DOWNLOAD_MINUTES` | unchanged | `20` |
| `REDIRECTIONS_LIMIT_DAY` | unchanged | `25` |
| `ENABLE_MULTIPLE_FORMS` | unchanged | `True` |
| `ENABLE_BYOF` | unchanged | `True` |
| `ENABLE_CSV_DOWNLOAD` | unchanged | `True` |
| `GOOGLE_ANALYTICS_ID` | unchanged | Value of the old workspace variable `google_analytics_id`. It is no longer a Terraform variable. |
| `CAPTCHA_REQUIRED_SCORE` | unchanged | Old workspace variable `recaptcha_required_score` (default `0.5`) |
| `USE_PROXY_FORWARDED_HOST` | **new** (leave unset / `False`) | Not needed. CloudFront forwards the viewer `Host` itself, and `PartnerDomainMiddleware` reads it via `request.get_host()` (`backend/partners/middleware.py:43`). Turn it on only if the ingress rewrites `Host`, which it must not. |
| `ALLOWED_HOSTS` | **new** (optional) | The default is `*`. If you restrict it to `$DOMAIN,.$DOMAIN`, the kubelet probes on `/health/` must send an allowed `Host` header (`httpGet.httpHeaders`). Otherwise Django answers 400. |

Image defaults that matter on k8s, from `docker/dockerfiles/Dockerfile:59-65`:

- `RUN_MIGRATIONS`, `RUN_COLLECT_STATIC`, `RUN_COMPILE_MESSAGES`, `RUN_CREATE_SUPER_USER` and `RUN_SEED_GROUPS` all default to `True`, and `IS_CONTAINERIZED=True`.
- Every pod start therefore runs `migrate` and `collectstatic`, as on ECS.

### Secrets (cluster secret store)

| Variable | Status | Source |
|---|---|---|
| `SECRET_KEY` | unchanged, **copy, don't regenerate** | eu-west-1 Secrets Manager `$NS-secret_key-<suffix>` |
| `ENCRYPT_KEY` | unchanged, **copy, don't regenerate** | eu-west-1 `$NS-encrypt_key-<suffix>`. It must stay exactly 32 characters (`settings/app_configs.py:64-67`). It is the Fernet key for `Donor.encrypted_cnp` and `Donor.encrypted_address`. A new key makes every stored CNP and address unreadable. |
| `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_HOST`, `DATABASE_PORT` | ext-DB | From the external PostgreSQL. They were in `$NS-db_credentials-<suffix>`. |
| `DJANGO_ADMIN_EMAIL`, `DJANGO_ADMIN_PASSWORD` | unchanged | eu-west-1 `$NS-seed_admin-<suffix>` (`email`, `password`) |
| `SENTRY_DSN` | unchanged | eu-west-1 `$NS-sentry_dns-<suffix>` (sic, "dns") |
| `CAPTCHA_PUBLIC_KEY`, `CAPTCHA_PRIVATE_KEY` | unchanged | eu-west-1 `$NS-recaptcha-<suffix>` (`public_key`, `private_key`) |
| `AWS_COGNITO_REGION`, `AWS_COGNITO_DOMAIN`, `AWS_COGNITO_USER_POOL_ID`, `AWS_COGNITO_CLIENT_ID`, `AWS_COGNITO_CLIENT_SECRET` | unchanged | eu-west-1 `$NS-ngohub_cognito-<suffix>`. `AWS_COGNITO_REGION` is NGO Hub's pool region; it is not this stack's region, so keep it as is. |
| `NGOHUB_API_ACCOUNT`, `NGOHUB_API_KEY` | unchanged | eu-west-1 `$NS-ngohub_api_credentials-<suffix>` (`account`, `key`) |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | **new** | Step 4 |

Reading the old secrets (read-only):

```bash
aws secretsmanager list-secrets --region eu-west-1 \
  --filters Key=name,Values="$NS-" --query 'SecretList[].Name' --output text

# One at a time, piped straight into your secret tooling. The values may contain
# shell/YAML special characters (random_password special=true), so quote carefully.
aws secretsmanager get-secret-value --region eu-west-1 \
  --secret-id "$NS-encrypt_key-<suffix>" --query SecretString --output text
```

After loading, check the length of the stored `ENCRYPT_KEY`: it must be 32 characters (`printf %s "$KEY" | wc -c`).

## 6. Copy S3 data from eu-west-1

`scripts/copy-old-s3.sh` copies every object from the old buckets into the new ones: `public` → `public`, `static` → `static`, `private` → `private`. It **only copies**: there's no `--delete`, so nothing in either bucket is removed, and the old objects stay until decommissioning (step 10).

Run it from `terraform/` with your **admin** AWS credentials. The app user can't read the old buckets.

```bash
scripts/copy-old-s3.sh --dry-run   # pairs, source sizes, and what would be copied
scripts/copy-old-s3.sh             # copy + verify; asks you to type "yes"
```

What it does:

1. **Finds the pairs.**
   - The new buckets come from `terraform output -raw s3_<kind>_bucket`, so the root must be initialised and logged in to Terrakube.
   - The old bucket is the single `$NS-<kind>-*` bucket in eu-west-1. A legacy `EU` location counts as eu-west-1.
   - It stops if a lookup finds zero or several buckets, if old and new are the same, or if either bucket is in the wrong region.
   - Override any pair with `OLD_PUBLIC`, `NEW_PUBLIC`, `OLD_STATIC`, `NEW_STATIC`, `OLD_PRIVATE` or `NEW_PRIVATE`. `ENV`, `OLD_REGION` and `NEW_REGION` are also read; see `--help`.
2. **Copies.** It runs a server-side `aws s3 sync` for each pair. The default `--copy-props` keeps `Content-Type`, `Cache-Control`, user metadata and tags.
3. **Verifies.** Every object listed in the old bucket before the copy must exist in the new bucket with the same size.
   - Extra objects in the new bucket are fine, e.g. files `collectstatic` already uploaded.
   - It prints up to 20 missing or mismatched keys and exits 1 if there are any.

Run it now for the bulk copy, and again during the cutover freeze for the delta (step 9.2). Each run copies only new or changed objects.

- **Cost:** cross-region transfer, about $0.02/GB.
- **`static` is copied too,** so static files work before `collectstatic` succeeds in the new pods.
  - Caveat: copied objects get the copy time as their timestamp. `collectstatic` skips a file when the S3 copy looks newer than the file in the image.
  - That's harmless while the old and new stacks run the same image (3.5.26).
  - If you ever deploy an image built *before* the copy, run `python3 manage.py collectstatic --noinput --clear` once in the pod, or empty `static/` in the new bucket first. Otherwise stale files stay.
- To look at the old buckets by hand:
  ```bash
  aws s3api list-buckets --query "Buckets[?starts_with(Name, '$NS-')].Name" --output text
  aws s3api get-bucket-location --bucket <name>        # old ones: eu-west-1
  aws s3 ls s3://<bucket> --recursive --summarize | tail -2
  ```

## 7. GitOps and ingress requirements

1. **Host rules.** Route both `$DOMAIN` and `*.$DOMAIN` to the app Service (container port 80).
   - Partner subdomains depend on the wildcard.
   - `www.` is redirected by the CloudFront function before it reaches the origin.
   - The ingress must pass `Host` through unchanged and must not strip `CloudFront-Forwarded-Proto`.
2. **TLS.** Use one cert-manager `Certificate` with `dnsNames: [$DOMAIN, "*.$DOMAIN"]` from a **DNS-01** issuer. Wildcards require DNS-01.
   - CloudFront forwards the viewer `Host` to an `https-only` origin. The origin certificate must therefore match the viewer hostname; otherwise CloudFront returns **502**.
   - **Manual `_acme-challenge` delegation:** create `_acme-challenge.$DOMAIN` in the Route 53 zone by hand, as a CNAME to the zone or acme-dns account your DNS-01 solver controls. One record covers both the apex and the wildcard.
   - Terraform must never manage this record (neither root does).
3. **Origin lock (basic auth).** CloudFront sends `Authorization: Basic base64("cloudfront:<password>")` to the origin (custom origin header in `cloudfront.tf`). The ingress rejects every request without that credential with **401**, so it never reaches the app.
   - ingress-nginx enforces it natively, reading the credential from a Secret. The public GitOps repo holds only the Secret's name; the hash travels as a sealed secret. The annotations, already added (uncommitted) in code4ro-k8s `apps/redirectioneaza/values.yaml`, are:
     - `nginx.ingress.kubernetes.io/auth-type: basic`
     - `nginx.ingress.kubernetes.io/auth-secret: redirectioneaza-origin-auth`
     - `nginx.ingress.kubernetes.io/auth-realm: origin`
   - The Secret needs one key, `auth`, holding an htpasswd line in apr1 format: nginx implements apr1 itself, and with a 48-character random password its weakness doesn't matter.
   - Run this from the `code4ro-k8s` root. `values.yaml` refers to the file name `sealed-secret-origin-auth.yaml`, so keep it.
     ```bash
     PW=$(terraform -chdir=../redirectioneaza/terraform output -raw origin_auth_password) && [ ${#PW} -ge 32 ] && \
     printf 'cloudfront:%s\n' "$(printf '%s\n' "$PW" | openssl passwd -apr1 -stdin)" | \
     kubectl create secret generic redirectioneaza-origin-auth -n redirectioneaza --dry-run=client --from-file=auth=/dev/stdin -o yaml | \
     kubeseal --controller-namespace sealed-secrets --controller-name sealed-secrets --format yaml > apps/redirectioneaza/sealed-secret-origin-auth.yaml
     ```
     - **The length check matters.** If `terraform output` fails (for example, the root isn't initialised), an unguarded pipeline would seal a hash of an **empty** password. nginx accepts `cloudfront:` with that hash, which opens the origin lock. The check stops the command before anything is written.
     - The password is passed through stdin, never as a process argument.
     - On this cluster, `kubeseal` needs the explicit controller namespace and name.
   - The username is exactly `cloudfront`.
   - CloudFront's header replaces any `Authorization` header a visitor sends. The app doesn't use that header (no DRF or token auth in `backend/`).
   - Kubelet probes hit pods directly, so they aren't affected.
   - **Rotation (single password, short 401 window).** nginx checks only the first htpasswd line for a username, so the old and new password can't both be valid for `cloudfront`. Expect 401s on app paths for part of the traffic while CloudFront rolls the new header out (typically a few minutes). Do it at low traffic.
     1. Generate only the new password; the distribution keeps sending the old one:
        ```bash
        terraform apply -replace=random_password.origin_verify -target=random_password.origin_verify
        ```
     2. Build and reseal the Secret from the new `origin_auth_password` (command above) and get the change ready in code4ro-k8s, but don't sync it yet.
     3. Run a full `terraform apply`. It updates the distribution's origin header. Sync the Secret as soon as the apply starts.
     4. Check that `curl -u "cloudfront:$OV"` (step 8) returns 200 and that the site works through CloudFront.

     If Terrakube won't run `-target`, use a plain `terraform apply -replace=random_password.origin_verify` and reseal and sync right after it. The window then also includes the reseal and sync time.
4. **Body size and timeouts.** The old in-container nginx allowed `client_max_body_size 200M` (`docker/nginx/nginx.conf:6`), and gunicorn has a 60s timeout. Set the ingress equivalents (e.g. ingress-nginx `proxy-body-size: 200m`). Otherwise logo and form uploads fail at the ingress.

## 8. Pre-cutover testing (straight to the LB)

Before cutover, `https://<id>.cloudfront.net/` on app paths **will return 502**. CloudFront forwards `Host: <id>.cloudfront.net`, the origin certificate can't match it, and the ingress has no such host rule anyway. Test against the LB instead:

```bash
LB_IP=$(dig +short A "$ORIGIN" | tail -1)
OV=$(terraform output -raw origin_auth_password)
H=(-u "cloudfront:$OV" -H "CloudFront-Forwarded-Proto: https")

curl -sv --resolve "$DOMAIN:443:$LB_IP" "${H[@]}" "https://$DOMAIN/health/"       # 200 JSON with version/revision; TLS cert = cert-manager's
curl -s  --resolve "$DOMAIN:443:$LB_IP" -o /dev/null -w '%{http_code}\n' "https://$DOMAIN/health/"   # 401 (no credential)
curl -s  --resolve "$DOMAIN:443:$LB_IP" -u "cloudfront:wrong" -o /dev/null -w '%{http_code}\n' "https://$DOMAIN/health/"   # 401 (wrong password)
curl -s  --resolve "$DOMAIN:443:$LB_IP" -u "cloudfront:" -o /dev/null -w '%{http_code}\n' "https://$DOMAIN/health/"        # 401 (empty password; a 200 means an empty-password hash was sealed)
curl -sI --resolve "$DOMAIN:443:$LB_IP" "${H[@]}" "https://$DOMAIN/"              # 200, home page
curl -sI --resolve "<partner>.$DOMAIN:443:$LB_IP" "${H[@]}" "https://<partner>.$DOMAIN/"   # partner page (unknown subdomain → 302 to apex)
```

- Send `CloudFront-Forwarded-Proto: https` by hand. Without it, Django treats the request as plain HTTP (`PROXY_SSL_HEADER`), so secure cookies and CSRF behave differently.
- Pages rendered this way link to `https://$DOMAIN/static/...`, which still resolves to the **old** distribution until cutover.

S3 origins don't depend on `Host`, so they can be tested through the new distribution now:

```bash
CF=$(terraform output -raw cloudfront_domain_name)
curl -sI "https://$CF/static/<a file collectstatic uploaded>"   # 200 from the new static bucket via OAC
curl -sI "https://$CF/logos/<an existing logo key>"             # 200 once step 6 copied the public bucket
```

In-app checks (pod exec):

```bash
kubectl exec -n redirectioneaza deploy/redirectioneaza -- python3 manage.py sendtestemail you@example.org   # SES eu-central-1; check DKIM=pass in headers
kubectl exec -n redirectioneaza deploy/redirectioneaza -- python3 manage.py shell -c \
  "from django.core.files.base import ContentFile; from django.core.files.storage import default_storage as s; n=s.save('cutover-test.txt', ContentFile(b'ok')); print(n, s.exists(n)); s.delete(n)"
```

For a browser check, add an `/etc/hosts` entry for `$DOMAIN` → `$LB_IP`. The browser asks for the basic-auth login (`cloudfront` / `$OV`). Use a header-injecting extension for `CloudFront-Forwarded-Proto: https`.

## 9. Cutover

### 9.1 Prepare (the day before, nothing applied)

1. The new root is applied with `cutover=false`. The ACM cert is `ISSUED` (3a). SES DKIM is `SUCCESS` and production access is granted (2, 3b). The app runs on k8s with the new env and secrets, and step 8 passes.
2. Prepare a **terraform-old branch** with these edits; **don't apply yet**:
   - `cloudfront.tf`:
     - set `aliases = []`;
     - add `wait_for_deployment = false` so the old apply returns as soon as CloudFront accepts the change;
     - keep the `viewer_certificate` block as is.
   - `route53.tf`: delete `aws_route53_record.ipv4` and `.ipv6`.
   - `acm.tf`: delete `aws_route53_record.acm_validation`. Keep `aws_acm_certificate.main`, which the old distribution still references.
   - `ses.tf`: delete `aws_route53_record.txt_dmarc`, `.mail_from_mx` and `.mail_from_spf`.
   - Add the forget blocks (Terraform ≥ 1.7 in that workspace; the old root allows `~> 1.5`, so check the workspace version):
     ```hcl
     removed {
       from = aws_route53_record.ipv4
       lifecycle { destroy = false }
     }
     removed {
       from = aws_route53_record.ipv6
       lifecycle { destroy = false }
     }
     removed {
       from = aws_route53_record.acm_validation
       lifecycle { destroy = false }
     }
     removed {
       from = aws_route53_record.txt_dmarc
       lifecycle { destroy = false }
     }
     removed {
       from = aws_route53_record.mail_from_mx
       lifecycle { destroy = false }
     }
     removed {
       from = aws_route53_record.mail_from_spf
       lifecycle { destroy = false }
     }
     ```
3. Run a speculative plan for both roots:
   - **Old root:** expect 1 in-place update (the distribution) and N records shown as "will no longer be managed". **No destroy.**
   - **New root** with `cutover=true` (plan only):
     - updated: the distribution (aliases + cert);
     - created: `acm_validation` (×2 instances, one shared record), `aws_acm_certificate_validation`, `ipv4`/`ipv6` (×2 each), `txt_dmarc`, `mail_from_mx`, `mail_from_spf`;
     - **no destroy**.

#### Which removal method for what

| Item in terraform-old | Method | Why |
|---|---|---|
| CloudFront aliases | **edit + apply** | They must really leave the old distribution. CloudFront rejects an alias that is attached elsewhere (`CNAMEAlreadyExists`). |
| A/AAAA apex + wildcard | **forget** (`removed`/`state rm`), never destroy | A destroy would delete live records and NXDOMAIN the site until the new apply. Forgetting leaves them serving, and the new root UPSERTs them in place (`allow_overwrite`). |
| ACM validation CNAME | **forget**, never destroy | The same record validates **both** certificates, and ACM renewal needs it to stay. |
| `_dmarc` TXT, `mail.` MX/SPF | **forget**, never destroy | Same as A/AAAA: no gap. The new root rewrites the MX to eu-central-1 in place. |

- `removed` blocks are safer than `terraform state rm`: the forget shows up in a reviewed plan, and it lands together with the code deletion.
- **Fallback** if the old workspace runs Terraform < 1.7: delete the same blocks, add `wait_for_deployment = false`, and before the old apply run:
  ```bash
  terraform state rm aws_route53_record.ipv4 aws_route53_record.ipv6 \
    aws_route53_record.acm_validation aws_route53_record.txt_dmarc \
    aws_route53_record.mail_from_mx aws_route53_record.mail_from_spf
  ```
  Then confirm the old plan shows no record changes at all.

### 9.2 Freeze

1. Announce maintenance and stop writes on the old app (e.g. scale the ECS service to 0).
2. Do the external DB final sync / switch.
3. Run the final S3 delta for all three buckets: `scripts/copy-old-s3.sh --yes` (step 6). It must end with `ok` for each bucket.

### 9.3 Old root: release the aliases and forget the records

Apply the prepared terraform-old branch.

- With `wait_for_deployment = false` it returns as soon as CloudFront accepts the update.
- **The outage window starts here:** `$DOMAIN` DNS still points to the old distribution, which is dropping the aliases. Viewers get CloudFront 403 errors.

### 9.4 New root: `cutover = true`

Set the workspace variable `cutover = true` and apply **immediately**.

- Terraform updates the distribution (aliases + ACM cert) and waits for it to deploy, typically a few minutes. It then UPSERTs the ACM, A/AAAA, `_dmarc` and `mail.` records.
- If the apply fails with `CNAMEAlreadyExists`, the old update hasn't released the aliases yet. Re-run the apply after a minute.
- **The window ends** when the new distribution is deployed with the aliases and the A/AAAA records point to it.

### 9.5 Verify

```bash
CF_ID=$(terraform output -raw cloudfront_distribution_id)
aws cloudfront get-distribution --id "$CF_ID" \
  --query 'Distribution.{status:Status,aliases:DistributionConfig.Aliases.Items,cert:DistributionConfig.ViewerCertificate.ACMCertificateArn}'
aws route53 list-resource-record-sets --hosted-zone-id "$ZONE_ID" \
  --query "ResourceRecordSets[?Name=='$DOMAIN.' || Name=='\\052.$DOMAIN.'].[Name,Type,AliasTarget.DNSName]" --output text   # = new CF domain
curl -s  "https://$DOMAIN/health/"                                   # app JSON (version/revision of the k8s image)
curl -sI "https://www.$DOMAIN/some/path" | grep -i '^location'        # 301 → https://$DOMAIN/some/path
curl -sI "https://<partner>.$DOMAIN/"                                 # partner page
curl -sI "https://$DOMAIN/static/<file>"                              # 200 from the new static bucket
dig +short MX "mail.$DOMAIN"                                          # 10 feedback-smtp.eu-central-1.amazonses.com.
aws sesv2 get-email-identity --email-identity "$DOMAIN" --region eu-central-1 \
  --query MailFromAttributes                                          # MailFromDomainStatus → SUCCESS (can take up to 72h; mail keeps flowing meanwhile)
aws acm describe-certificate --region us-east-1 --certificate-arn "$ACM_ARN" --query 'Certificate.{s:Status,inUse:InUseBy}'   # ACM_ARN from step 3a
```

Also check by hand:

- Log in as an NGO.
- Submit a redirection form (POST through CloudFront; CSRF).
- Download a generated form from the private bucket.
- Send a password-reset email.

### Keeping the window short

- The window covers two CloudFront propagations: the alias removal on the old distribution, then the alias addition on the new one. It is typically a few minutes, not tied to DNS TTLs.
  - The alias A/AAAA records are UPSERTed in place, so there is never an NXDOMAIN.
  - The MX/DMARC TTLs (300/600 s) only affect mail.
- Have both runs ready, with the plans reviewed in 9.1, and trigger 9.4 right after 9.3 returns.
- The old apply doesn't wait for deployment (`wait_for_deployment = false`).
- Nothing else may be pending in either workspace: no surprise resources in the critical path.
- Do it at low traffic. The donation season (Jan–May) is the worst time.
- Possible zero-gap alternative (not wired into this root): CloudFront can move an alias between distributions in the same account (`aws cloudfront update-domain-association`, or `associate-alias`, which needs `_.$DOMAIN`/`_*.$DOMAIN` TXT records).
  - It requires the ACM cert to already be on the new distribution, but this root only attaches the cert at cutover.
  - Using it means changing that gating. Verify the command in your AWS CLI version first.

### 9.6 Rollback

- Do **not** set `cutover=false`; it deletes the records (see the warning at the top).
- To go back quickly:
  1. In the console, remove the aliases from the new distribution.
  2. Add them back to the old distribution (its ACM cert is still attached).
  3. UPSERT the A/AAAA alias records to the old distribution's domain.
  4. Reconcile both roots' code and state afterwards.

## 10. Follow-ups

1. **Decommission the old stack (manual).** Do this only after the new stack has run cleanly for a while.
   - Prerequisite: the 9.3 apply has landed, so terraform-old no longer tracks the shared DNS records.
   - Check its destroy plan: the only Route 53 records it may delete are the **eu-west-1 DKIM CNAMEs** (`aws_route53_record.dkim`).
   - What goes:
     - the old CloudFront distribution, its cache and origin-request policies and its function;
     - the old ACM cert, but only once nothing uses it. The validation CNAME stays, owned by the new root.
     - ECS, ALB, the bastion, VPC/NAT and Secrets Manager. Remove the secrets only after confirming they're copied.
     - RDS: check `deletion_protection` and take a final snapshot first, after the external DB is confirmed.
     - the old S3 buckets: run `scripts/copy-old-s3.sh --yes` once more and empty them only if it ends with `ok` for all three; consider keeping a backup of `private`.
     - the eu-west-1 SES identity and configuration set.
2. **Optional:** once `MailFromDomainStatus` is `SUCCESS`, switch `behavior_on_mx_failure` back to `REJECT_MESSAGE` in `ses.tf` if you want the old strictness.
3. **Provider pins.** Revisit AWS provider **6.x** (and Terraform/random bumps) once **HCSEC-2026-64** is closed:
   - bump the exact pins in `providers.tf`;
   - re-run `terraform providers lock -platform=darwin_arm64 -platform=linux_amd64`;
   - check that `code4romania/s3/aws` has a release compatible with 6.x. 0.1.0 pins `~> 5.95`.

### Current versions (all released before 2026-12-04)

| Component | Version | Released | Where it's fixed |
|---|---|---|---|
| Terraform | 1.17.3 | 2026-12-02 | `required_version` in `providers.tf` |
| hashicorp/aws | 5.100.0 | 2025-06-12 (last 5.x) | `providers.tf` |
| hashicorp/random | 3.9.1 | 2026-09-11 | `.terraform.lock.hcl` only. `providers.tf` doesn't pin it; `random_password` and the S3 module still use it. |
| code4romania/s3/aws module | 0.1.0 | 2025-05-07 | `s3.tf` |
