#!/usr/bin/env bash
# Copy every object from terraform-old's eu-west-1 buckets into this root's
# eu-central-1 buckets: public -> public, static -> static, private -> private.
#
# Copies only: nothing is ever deleted in either bucket (no `--delete`).
# Safe to re-run; each run copies only new or changed objects, which makes it
# the delta step during the cutover freeze (RUNBOOK.md, steps 6 and 9.2).
#
# Usage (from terraform/, with admin AWS credentials that can read the old and
# write the new buckets — not the app user's):
#   scripts/copy-old-s3.sh --dry-run     # show what would be copied
#   scripts/copy-old-s3.sh               # copy + verify, asks for confirmation
#   scripts/copy-old-s3.sh --yes         # same, no prompt
#
# Environment overrides:
#   ENV          environment in the bucket names (default: production)
#   OLD_REGION   region of the old buckets (default: eu-west-1)
#   NEW_REGION   region of the new buckets (default: eu-central-1)
#   OLD_PUBLIC, OLD_STATIC, OLD_PRIVATE   old bucket names (skip the lookup)
#   NEW_PUBLIC, NEW_STATIC, NEW_PRIVATE   new bucket names (skip `terraform output`)

set -euo pipefail

ENV="${ENV:-production}"
PREFIX="redirectioneaza-${ENV}"

OLD_REGION="${OLD_REGION:-eu-west-1}"
NEW_REGION="${NEW_REGION:-eu-central-1}"
OLD_PUBLIC=redirectioneaza-production-public-yajp
NEW_PUBLIC=redirectioneaza-production-public-vqav
OLD_STATIC=redirectioneaza-production-static-khot
NEW_STATIC=redirectioneaza-production-static-tgia
OLD_PRIVATE=redirectioneaza-production-private-wkmv
NEW_PRIVATE=redirectioneaza-production-private-knev

KINDS=(public static private)
TF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

DRY_RUN=false
ASSUME_YES=false

die() {
  echo "error: $*" >&2
  exit 1
}

usage() {
  sed -n '2,/^$/s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"
}

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=true ;;
    --yes) ASSUME_YES=true ;;
    -h | --help)
      usage
      exit 0
      ;;
    *) die "unknown argument: $arg (see --help)" ;;
  esac
done

command -v aws >/dev/null || die "aws CLI not found"
command -v terraform >/dev/null || die "terraform not found"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

# Region of a bucket. Buckets created with the legacy "EU" constraint report
# "EU", which is eu-west-1; us-east-1 reports no constraint at all.
bucket_region() {
  local region
  region="$(aws s3api get-bucket-location --bucket "$1" --query LocationConstraint --output text)" ||
    return 1
  case "$region" in
    EU) echo "eu-west-1" ;;
    None | "") echo "us-east-1" ;;
    *) echo "$region" ;;
  esac
}

# The single bucket named "<prefix>-<kind>-*" that lives in $OLD_REGION.
find_old_bucket() {
  local kind="$1" names name matches=()
  names="$(aws s3api list-buckets \
    --query "Buckets[?starts_with(Name, '${PREFIX}-${kind}-')].Name" --output text)" ||
    die "could not list buckets"
  for name in $names; do
    [[ "$name" == "None" ]] && continue
    if [[ "$(bucket_region "$name")" == "$OLD_REGION" ]]; then
      matches+=("$name")
    fi
  done
  case "${#matches[@]}" in
    1) echo "${matches[0]}" ;;
    0) die "no ${PREFIX}-${kind}-* bucket found in ${OLD_REGION}; set OLD_$(tr '[:lower:]' '[:upper:]' <<<"$kind")" ;;
    *) die "several ${PREFIX}-${kind}-* buckets in ${OLD_REGION} (${matches[*]}); set OLD_$(tr '[:lower:]' '[:upper:]' <<<"$kind")" ;;
  esac
}

find_new_bucket() {
  local kind="$1" name
  name="$(terraform -chdir="$TF_DIR" output -raw "s3_${kind}_bucket")" ||
    die "terraform output s3_${kind}_bucket failed (is terraform/ initialised and logged in?); set NEW_$(tr '[:lower:]' '[:upper:]' <<<"$kind")"
  [[ -n "$name" ]] || die "terraform output s3_${kind}_bucket is empty"
  echo "$name"
}

# "key<TAB>size" for every object, sorted bytewise. An empty bucket prints
# "None" (no tab), which the awk filter drops.
list_objects() {
  local bucket="$1" region="$2" out="$3"
  aws s3api list-objects-v2 --bucket "$bucket" --region "$region" \
    --query 'Contents[].[Key,Size]' --output text |
    awk -F'\t' 'NF == 2' | LC_ALL=C sort >"$out"
}

summary() {
  awk -F'\t' '{ n++; s += $2 } END { printf "%d objects, %.1f MiB", n, s / 1048576 }' "$1"
}

# Old objects missing from the new bucket or with a different size.
missing_in_new() {
  LC_ALL=C comm -23 "$1" "$2"
}

# --- Resolve and check the bucket pairs --------------------------------------

# Indexed arrays, parallel to KINDS (no associative arrays: macOS ships bash 3.2).
OLD=()
NEW=()
for i in "${!KINDS[@]}"; do
  kind="${KINDS[$i]}"
  upper="$(tr '[:lower:]' '[:upper:]' <<<"$kind")"
  old_var="OLD_${upper}"
  new_var="NEW_${upper}"

  if [[ -n "${!old_var:-}" ]]; then
    OLD[i]="${!old_var}"
  else
    OLD[i]="$(find_old_bucket "$kind")" || exit 1
  fi
  if [[ -n "${!new_var:-}" ]]; then
    NEW[i]="${!new_var}"
  else
    NEW[i]="$(find_new_bucket "$kind")" || exit 1
  fi

  [[ "${OLD[i]}" != "${NEW[i]}" ]] ||
    die "$kind: old and new bucket are the same (${OLD[i]})"

  old_region="$(bucket_region "${OLD[i]}")" || die "$kind: cannot read the region of ${OLD[i]}"
  new_region="$(bucket_region "${NEW[i]}")" || die "$kind: cannot read the region of ${NEW[i]}"
  [[ "$old_region" == "$OLD_REGION" ]] ||
    die "$kind: old bucket ${OLD[i]} is in ${old_region}, expected ${OLD_REGION}"
  [[ "$new_region" == "$NEW_REGION" ]] ||
    die "$kind: new bucket ${NEW[i]} is in ${new_region}, expected ${NEW_REGION}"
done

# --- Preview ------------------------------------------------------------------

echo "Copy plan (nothing is deleted anywhere):"
for i in "${!KINDS[@]}"; do
  kind="${KINDS[$i]}"
  list_objects "${OLD[i]}" "$OLD_REGION" "$WORK_DIR/$kind.old"
  printf '  %-8s %s (%s) -> %s (%s)\n' "$kind" "${OLD[i]}" "$OLD_REGION" "${NEW[i]}" "$NEW_REGION"
  printf '           source: %s\n' "$(summary "$WORK_DIR/$kind.old")"
done

if $DRY_RUN; then
  for i in "${!KINDS[@]}"; do
    kind="${KINDS[$i]}"
    echo
    echo "== $kind (dry run)"
    aws s3 sync "s3://${OLD[i]}" "s3://${NEW[i]}" \
      --source-region "$OLD_REGION" --region "$NEW_REGION" --dryrun >"$WORK_DIR/$kind.dryrun"
    echo "would copy $(grep -c '^(dryrun) copy:' "$WORK_DIR/$kind.dryrun" || true) objects; first 10:"
    head -n 10 "$WORK_DIR/$kind.dryrun"
  done
  exit 0
fi

if ! $ASSUME_YES; then
  echo
  read -r -p "Type 'yes' to copy: " answer || die "no confirmation (use --yes when not interactive)"
  [[ "$answer" == "yes" ]] || die "aborted"
fi

# --- Copy and verify ----------------------------------------------------------

failed=0
for i in "${!KINDS[@]}"; do
  kind="${KINDS[$i]}"
  echo
  echo "== $kind: copying ${OLD[i]} -> ${NEW[i]}"
  aws s3 sync "s3://${OLD[i]}" "s3://${NEW[i]}" \
    --source-region "$OLD_REGION" --region "$NEW_REGION" --only-show-errors

  # Verify against the listing taken before the copy, so objects the old app
  # writes meanwhile don't cause false alarms (the next run picks them up).
  list_objects "${NEW[i]}" "$NEW_REGION" "$WORK_DIR/$kind.new"
  missing_in_new "$WORK_DIR/$kind.old" "$WORK_DIR/$kind.new" >"$WORK_DIR/$kind.missing"
  if [[ -s "$WORK_DIR/$kind.missing" ]]; then
    failed=1
    echo "   FAILED: $(wc -l <"$WORK_DIR/$kind.missing" | tr -d ' ') objects missing or with a different size (key<TAB>size, first 20):"
    head -n 20 "$WORK_DIR/$kind.missing" | sed 's/^/     /'
  else
    echo "   ok: all $(wc -l <"$WORK_DIR/$kind.old" | tr -d ' ') source objects are in the new bucket with the same size"
    echo "   new bucket now holds $(summary "$WORK_DIR/$kind.new")"
  fi
done

exit "$failed"
