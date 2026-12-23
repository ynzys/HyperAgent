# Virus definitions are architecture-independent. The official ClamAV image has
# no arm64 manifest, so extract its data from the amd64 stage for every target.
ARG SIGNATURES_PLATFORM=linux/amd64
FROM node:22-bookworm-slim AS node
FROM --platform=$SIGNATURES_PLATFORM clamav/clamav:stable AS signatures
FROM python:3.11-slim-bookworm AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends clamav libstdc++6 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 hyperagent \
    && mkdir -p /state/data /state/projects /state/published /state/logs \
    && chown -R hyperagent:hyperagent /state
COPY --from=node /usr/local/bin/node /usr/local/bin/node
WORKDIR /opt/hyperagent
COPY packages/hyperagent-runtime/ packages/hyperagent-runtime/
COPY backend/pyproject.toml backend/
RUN pip install --no-cache-dir ./packages/hyperagent-runtime './backend[deepagents]' && pip check && node --version
COPY --from=signatures /var/lib/clamav/ /var/lib/clamav/
COPY product.config.json .
COPY backend/app/ backend/app/
COPY frontend/dist/ frontend/dist/
ENV HYPERAGENT_MODE=web HYPERAGENT_WEB_HOST=0.0.0.0 HYPERAGENT_WEB_PORT=8866 HYPERAGENT_RUNTIME_PORT=8866 \
    HYPERAGENT_WEB_STATIC_DIR=/opt/hyperagent/frontend/dist HYPERAGENT_WEB_DATA_DIR=/state/data \
    HYPERAGENT_DATA_DIR=/state/data HYPERAGENT_WEB_PROJECT_ROOT=/state/projects \
    HYPERAGENT_PUBLISH_DIR=/state/published HYPERAGENT_PUBLISH_PUBLIC_HOST=0.0.0.0 \
    HYPERAGENT_PUBLISH_PORT=8870 HYPERAGENT_PUBLISH_PUBLIC_PORT=18870 \
    HYPERAGENT_LOG_DIR=/state/logs PYTHONDONTWRITEBYTECODE=1
USER hyperagent
RUN clamscan --no-summary product.config.json
WORKDIR /opt/hyperagent/backend
HEALTHCHECK --interval=5s --timeout=4s --retries=18 CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8866/health',timeout=3)"]
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8866","--timeout-graceful-shutdown","10"]
