# syntax=docker/dockerfile:1.7
# Evaluation harness (Kubernetes Job; Jenkins runs it nightly and compares with the baseline).
#   docker build -f jobs/evaluation/Dockerfile -t ideagate/evaluation:$(git rev-parse --short HEAD) .
FROM python:3.12.8-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY jobs/evaluation/requirements.txt ./requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12.8-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH" PYTHONPATH=/app
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --chown=app:app libs/common/ideagate_common ./ideagate_common
COPY --chown=app:app jobs/evaluation/evaluation ./evaluation
COPY --chown=app:app services/verdict/verdict ./verdict
COPY --chown=app:app config ./config
COPY --chown=app:app rubrics ./rubrics
COPY --chown=app:app eval/labelled ./eval/labelled
COPY --chown=app:app eval/baseline.json ./eval/baseline.json
USER 10001
ENTRYPOINT ["python", "-m", "evaluation"]
CMD ["run", "--baseline", "eval/baseline.json"]
