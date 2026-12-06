# Deploy to Google Cloud Run

One script, [`scripts/deploy_cloud_run.sh`](../scripts/deploy_cloud_run.sh), deploys the Streamlit UI and the
engine as one Cloud Run service. Run data lives in a Cloud Storage bucket, secrets live in Secret Manager.

---

## Credentials: sign in yourself, do not share keys

- **Recommended:** run the script on your own machine, signed in with your own Google account:
  ```bash
  gcloud auth login                       # opens the browser; uses your own account
  gcloud config set project <PROJECT_ID>
  ```
  The script only uses the `gcloud` CLI, so this login is all it needs.
- **Do not create a service-account JSON key to share** (with a colleague, a CI job or an AI assistant). A key
  is a long-lived password to the project; anyone holding it can spend money there. If someone else must deploy,
  add their Google account to the project with the roles below instead, and remove it afterwards.
- Roles the person who deploys needs (Owner on a demo project covers all of them):
  - Cloud Run Admin (`roles/run.admin`)
  - Cloud Build Editor (`roles/cloudbuild.builds.editor`)
  - Artifact Registry Administrator (`roles/artifactregistry.admin`)
  - Secret Manager Admin (`roles/secretmanager.admin`)
  - Storage Admin (`roles/storage.admin`)
  - Service Account User (`roles/iam.serviceAccountUser`) on the runtime service account
  - Service Usage Admin (`roles/serviceusage.serviceUsageAdmin`), to enable the APIs on first deploy
- The running service uses its own **runtime service account** (by default the project's Compute Engine default
  account; override with `RUNTIME_SA`). The script grants it access to the bucket and to the secrets. No key file is
  ever created for it.

---

## Steps

1. **Prerequisites:** the `gcloud` CLI, a Google Cloud project with billing enabled, and the login above.
2. **Put the secrets in your shell** (they are read from the environment, piped to Secret Manager and never printed):
   ```bash
   export OPENROUTER_API_KEY=...      # required; set a spend limit on this key in OpenRouter
   export APP_PASSWORD=...            # required; the UI's password gate
   export LANGFUSE_PUBLIC_KEY=...     # optional; tracing is off without both Langfuse keys
   export LANGFUSE_SECRET_KEY=...
   ```
   A secret that already exists in Secret Manager is left as it is.
3. **Deploy:**
   ```bash
   PROJECT_ID=my-project BUCKET=my-project-rfp-data scripts/deploy_cloud_run.sh
   ```
   Optional variables: `REGION` (default `europe-west2`), `SERVICE` (default `rfp-engine`), `RUNTIME_SA`,
   `LANGFUSE_BASE_URL` (default `https://cloud.langfuse.com`).
4. **Open the printed URL** and sign in with `APP_PASSWORD`.

## What the script does

1. Enables the Cloud Run, Cloud Build, Artifact Registry, Secret Manager and Cloud Storage APIs.
2. Creates the bucket if it is missing and lets the runtime service account read and write it.
3. Makes sure the Secret Manager secrets exist (creating them from your shell variables) and lets the runtime
   service account read them.
4. Runs `gcloud run deploy --source .`: Cloud Build builds the [`Dockerfile`](../Dockerfile) (Python 3.12, uv,
   LibreOffice, poppler) and deploys it with:
   - 4 GiB memory, 2 vCPU, 3600 s request timeout, concurrency 10, exactly 1 always-on instance
     (`MIN_INSTANCES`/`MAX_INSTANCES`, default 1/1);
   - session affinity (Streamlit keeps one websocket per browser session);
   - second-generation runtime with CPU always allocated (runs execute in a background thread);
   - the bucket mounted at `/data`, with `RFP_RUNS_DIR`, `RFP_EVIDENCE_DIR` and `RFP_CACHE_DIR` pointing into it.
5. Prints the service URL.

## Rotating a secret

```bash
printf '%s' "$OPENROUTER_API_KEY" | gcloud secrets versions add OPENROUTER_API_KEY --data-file=- --project "$PROJECT_ID"
```

New instances pick up the `latest` version; redeploy (or wait for the next cold start) to apply it.

## Run it locally in the same container

```bash
docker build -t rfp-engine . && docker run -p 8080:8080 --env-file .env rfp-engine
```

## Notes and limits

- The URL is public behind a password. The spend limit on the OpenRouter key is the real protection against
  someone spending your credits.
- Cloud Storage FUSE rewrites a whole object on every append. Event files are small, so this is fine for a demo.
- One always-on instance (the default) means a long run never loses its instance when the browser tab closes, and
  only one process writes the shared bucket. After the demo, redeploy with `MIN_INSTANCES=0` to stop paying for
  an idle instance (an idle instance can then be stopped mid-run once no tab is connected).
- **Runs recorded before the stage-numbered layout** (artifact files without a stage prefix, such as
  `artifacts/extraction.json` instead of `artifacts/01_extraction.json`) cannot be read by this version: their tabs show
  "not available", and a revision of such a run fails in `01_intake`. Before redeploying over a bucket that holds them,
  migrate them to the new names (artifact files, stage names in `events.jsonl`, `llm_calls.jsonl` and `manifest.json`)
  or archive them out of the runs folder, e.g. `gcloud storage mv "gs://$BUCKET/runs/<run_id>" "gs://$BUCKET/archive/"`.
