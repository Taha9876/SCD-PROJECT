# syntax=docker/dockerfile:1.7
# M6i ingestion jobs (CronJob after the scouts, and the bootstrap Job that loads the snapshot).
#   docker build -f jobs/ingestion/Dockerfile -t ideagate/ingestion:$(git rev-parse --short HEAD) .
FROM python:3.12.8-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY jobs/ingestion/requirements.txt ./requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12.8-slim-bookworm AS models
WORKDIR /m
COPY scripts/fetch_models.py ./
RUN python fetch_models.py /models

FROM python:3.12.8-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH" PYTHONPATH=/app EMBEDDER_DIR=/models
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
COPY --from=models /models /models
WORKDIR /app
COPY --chown=app:app libs/common/ideagate_common ./ideagate_common
COPY --chown=app:app jobs/ingestion/ingestion ./ingestion
COPY --chown=app:app data/snapshot ./data/snapshot
USER 10001
ENTRYPOINT ["python", "-m", "ingestion"]
CMD ["run"]
