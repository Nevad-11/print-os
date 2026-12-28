# PRINT OS Cloud: the web interface and the service. Build from the root of the repository:
#   docker build -f deploy/cloud/Dockerfile -t printos-cloud .
FROM node:22-slim AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build:cloud

# `docker compose run --rm backup` (docs/saas/operations.md): the tools of the server's own version, and restic
FROM postgres:16 AS backup
RUN apt-get update && apt-get install -y --no-install-recommends restic rclone ca-certificates && rm -rf /var/lib/apt/lists/*
COPY deploy/cloud/backup.sh deploy/cloud/restore.sh deploy/cloud/bucket.sh /usr/local/bin/
ENV PRINTOS_CLOUD_DATA_DIR=/data
ENTRYPOINT []
CMD ["backup.sh"]

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app/backend
COPY backend/requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-cloud.txt && useradd --system --home /data printos && install -d -o printos /data
COPY LICENSE THIRD_PARTY_LICENSES.md /app/
COPY backend/printos/ printos/
COPY backend/printos_cloud/ printos_cloud/
COPY --from=web /src/frontend/dist-cloud/ /app/frontend/dist-cloud/
ENV PRINTOS_CLOUD_HOST=0.0.0.0 PRINTOS_CLOUD_DATA_DIR=/data
USER printos
EXPOSE 8790
CMD ["python", "-m", "printos_cloud", "serve"]
