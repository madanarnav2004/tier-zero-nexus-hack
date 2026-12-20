#!/bin/sh
# Upload an allowlist from an independent staging directory. No repository-wide upload.
set -eu
: "${TIER_ZERO_PROJECT:?Set the Cloud project ID}"
: "${TIER_ZERO_REGION:?Set the Cloud Run region}"
: "${TIER_ZERO_SERVICE_ACCOUNT:?Set the runtime service account email}"
: "${TIER_ZERO_BUCKET:?Set the private snapshot bucket name}"
case "$TIER_ZERO_BUCKET" in
  *[!a-z0-9._-]*) echo "Invalid snapshot bucket" >&2; exit 1 ;;
esac
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/web/fonts"
cp deploy/Dockerfile "$stage/"
cp hosted.py server.py ledger.py routing.py scanner.py js_scanner.py public_repo.py pricing.py pricing.json "$stage/"
cp web/app.js web/index.html web/style.css web/zero.js "$stage/web/"
cp web/fonts/DM.woff2 web/fonts/Instrument.woff2 web/fonts/Plex.woff2 "$stage/web/fonts/"
cp web/fonts/dm-sans.txt web/fonts/instrument-serif.txt web/fonts/ibm-plex-mono.txt "$stage/web/fonts/"
gcloud run deploy tier-zero-nexus --project="$TIER_ZERO_PROJECT" --region="$TIER_ZERO_REGION" \
  --source="$stage" --no-allow-unauthenticated --invoker-iam-check \
  --service-account="$TIER_ZERO_SERVICE_ACCOUNT" \
  --set-env-vars="TIER_ZERO_BUCKET=$TIER_ZERO_BUCKET" \
  --min=0 --max=1 --max-instances=1 --cpu=1 --memory=512Mi --concurrency=8 --timeout=120 --quiet
