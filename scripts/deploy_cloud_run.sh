#!/usr/bin/env bash
# Deploy the RFP Engine (Streamlit UI + engine) to Google Cloud Run.
#
# Usage
#   PROJECT_ID=my-project BUCKET=my-project-rfp-data scripts/deploy_cloud_run.sh
#
# Parameters (environment variables)
#   PROJECT_ID   (required) GCP project id
#   BUCKET       (required) GCS bucket for run folders, evidence snapshots and the LLM cache (created if missing)
#   REGION       (default europe-west2)
#   SERVICE      (default rfp-engine)
#   RUNTIME_SA   (default: the project's default compute service account)
#   LANGFUSE_BASE_URL (default https://cloud.langfuse.com) - plain env var, used for trace links
#   BUILD_SA     (optional) a user-managed service account email for Cloud Build to build the image with (it needs
#                roles/cloudbuild.builds.builder). Leave unset to use the project's default build account.
#
# Build permissions: on new projects the default build account is the compute default service account, which may
# have no roles. If the deploy fails with "default service account is missing required IAM permissions", a project
# owner grants it the builder role once:
#   gcloud projects add-iam-policy-binding PROJECT_ID \
#     --member=serviceAccount:PROJECT_NUMBER-compute@developer.gserviceaccount.com --role=roles/cloudbuild.builds.builder
#   MIN_INSTANCES / MAX_INSTANCES (default 1 / 1) - one always-on instance: a long run never loses its
#                instance when the browser tab closes, and only one process writes the shared bucket.
#                Set MIN_INSTANCES=0 after the demo to stop paying for an idle instance.
#
# What it does
#   1. Enables Cloud Run, Cloud Build, Artifact Registry, Secret Manager and Cloud Storage APIs.
#   2. Creates the bucket if missing and lets the runtime service account read/write it.
#   3. Ensures Secret Manager secrets exist (see below) and grants the runtime service account access.
#   4. `gcloud run deploy --source .` (Cloud Build builds the Dockerfile) with:
#        4 GiB / 2 vCPU, 3600 s request timeout, concurrency 10, 1 instance (see above), session affinity
#        (Streamlit keeps a websocket per browser session), gen2 + CPU always allocated (runs execute in a
#        background thread and must keep CPU between requests), the bucket mounted at /data via Cloud Storage
#        FUSE, and RFP_RUNS_DIR / RFP_EVIDENCE_DIR / RFP_CACHE_DIR pointing into it.
#   5. Prints the service URL.
#
# Secrets (Secret Manager; secret name == env var name inside the container)
#   OPENROUTER_API_KEY   required - set a spend limit on this key: the URL is public behind a password
#   APP_PASSWORD         required - the UI's password gate
#   LANGFUSE_PUBLIC_KEY  optional - tracing is a no-op without both Langfuse keys
#   LANGFUSE_SECRET_KEY  optional
# If a secret is missing and the same-named variable is set in your shell, the script creates it from that
# variable (the value is piped to gcloud on stdin and never printed). To create or rotate one by hand:
#   printf '%s' "$OPENROUTER_API_KEY" | gcloud secrets create OPENROUTER_API_KEY --data-file=- --project "$PROJECT_ID"
#   printf '%s' "$OPENROUTER_API_KEY" | gcloud secrets versions add OPENROUTER_API_KEY --data-file=- --project "$PROJECT_ID"
#
# Notes
#   * Cloud Storage FUSE appends rewrite the object; event files stay small, so this is acceptable for a demo.
#   * With MIN_INSTANCES=0 an idle instance can be stopped mid-run once no browser tab is connected; keep the
#     default of 1 while runs may be in progress.
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID}"
: "${BUCKET:?set BUCKET}"
REGION="${REGION:-europe-west2}"
SERVICE="${SERVICE:-rfp-engine}"
LANGFUSE_BASE_URL="${LANGFUSE_BASE_URL:-https://cloud.langfuse.com}"
MIN_INSTANCES="${MIN_INSTANCES:-1}"
MAX_INSTANCES="${MAX_INSTANCES:-1}"
REQUIRED_SECRETS=(OPENROUTER_API_KEY APP_PASSWORD)
OPTIONAL_SECRETS=(LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY)

cd "$(dirname "$0")/.."
gc() { gcloud --project "$PROJECT_ID" --quiet "$@"; }

echo "==> Enabling services"
gc services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com

if [[ -z "${RUNTIME_SA:-}" ]]; then
  PROJECT_NUMBER="$(gc projects describe "$PROJECT_ID" --format='value(projectNumber)')"
  RUNTIME_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
fi
echo "    runtime service account: $RUNTIME_SA"

echo "==> Bucket gs://$BUCKET"
if ! gc storage buckets describe "gs://$BUCKET" >/dev/null 2>&1; then
  gc storage buckets create "gs://$BUCKET" --location="$REGION" --uniform-bucket-level-access
fi
gc storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member="serviceAccount:$RUNTIME_SA" --role=roles/storage.objectUser >/dev/null

# ensure_secret NAME REQUIRED -> succeeds if the secret exists (creating it from $NAME when possible)
ensure_secret() {
  local name="$1" required="$2"
  if gc secrets describe "$name" >/dev/null 2>&1; then
    return 0
  fi
  if [[ -n "${!name:-}" ]]; then
    printf '%s' "${!name}" | gc secrets create "$name" --data-file=- --replication-policy=automatic >/dev/null
    echo "    created secret $name"
    return 0
  fi
  if [[ "$required" == "yes" ]]; then
    echo "ERROR: secret $name is missing; export $name and re-run, or create it (see header)." >&2
    exit 1
  fi
  return 1
}

echo "==> Secrets"
SECRET_FLAGS=()
for name in "${REQUIRED_SECRETS[@]}"; do
  ensure_secret "$name" yes
  SECRET_FLAGS+=("$name=$name:latest")
done
for name in "${OPTIONAL_SECRETS[@]}"; do
  if ensure_secret "$name" no; then
    SECRET_FLAGS+=("$name=$name:latest")
  else
    echo "    $name not set - skipped (optional)"
  fi
done
for flag in "${SECRET_FLAGS[@]}"; do
  gc secrets add-iam-policy-binding "${flag%%=*}" \
    --member="serviceAccount:$RUNTIME_SA" --role=roles/secretmanager.secretAccessor >/dev/null
done
SECRETS_ARG="$(IFS=,; echo "${SECRET_FLAGS[*]}")"

BUILD_FLAGS=()
if [[ -n "${BUILD_SA:-}" ]]; then
  BUILD_FLAGS=(--build-service-account "projects/$PROJECT_ID/serviceAccounts/$BUILD_SA")
  echo "    build service account: $BUILD_SA"
fi

echo "==> Deploying $SERVICE to $REGION (Cloud Build builds the Dockerfile)"
gc run deploy "$SERVICE" \
  --source . ${BUILD_FLAGS[@]+"${BUILD_FLAGS[@]}"} \
  --region "$REGION" \
  --service-account "$RUNTIME_SA" \
  --allow-unauthenticated \
  --execution-environment gen2 \
  --memory 4Gi --cpu 2 --no-cpu-throttling \
  --timeout 3600 --concurrency 10 \
  --min-instances "$MIN_INSTANCES" --max-instances "$MAX_INSTANCES" \
  --session-affinity \
  --add-volume "name=data,type=cloud-storage,bucket=$BUCKET" \
  --add-volume-mount "volume=data,mount-path=/data" \
  --set-env-vars "RFP_RUNS_DIR=/data/runs,RFP_EVIDENCE_DIR=/data/evidence_store,RFP_CACHE_DIR=/data/cache,LANGFUSE_BASE_URL=$LANGFUSE_BASE_URL,LANGFUSE_HOST=$LANGFUSE_BASE_URL" \
  --set-secrets "$SECRETS_ARG"

URL="$(gc run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')"
echo "==> Deployed: $URL"
