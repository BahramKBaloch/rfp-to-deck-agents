# RFP Engine demo UI + engine, for Google Cloud Run.
#   Build/deploy: scripts/deploy_cloud_run.sh (uses `gcloud run deploy --source .`, i.e. Cloud Build builds this file)
#   Local:        docker build -t rfp-engine . && docker run -p 8080:8080 --env-file .env rfp-engine
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

# LibreOffice (pptx -> pdf), fonts for faithful rendering, poppler (pdf -> png thumbnails)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-impress fonts-liberation fonts-dejavu fonts-crosextra-carlito poppler-utils \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

WORKDIR /app

# Dependencies first (cached layer), then the project itself
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8080
CMD ["streamlit", "run", "app.py", "--server.port=8080", "--server.address=0.0.0.0", "--server.headless=true"]
