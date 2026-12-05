# syntax=docker/dockerfile:1.7
# M13 AgenticOps. Build from the repository root (modules share libs/common):
#   docker build -f services/agentops/Dockerfile -t ideagate/agentops:$(git rev-parse --short HEAD) .
FROM python:3.12.8-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
# Requirements before source: editing code does not re-run pip.
COPY services/agentops/requirements.txt ./requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12.8-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH" PYTHONPATH=/app
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --chown=app:app libs/common/ideagate_common ./ideagate_common
COPY --chown=app:app services/agentops/agentops ./agentops
COPY --chown=app:app config ./config
COPY --chown=app:app rubrics ./rubrics
COPY --chown=app:app prompts ./prompts
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"
# Exec form: uvicorn is PID 1 and gets SIGTERM directly during rolling updates.
CMD ["uvicorn", "agentops.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "20"]
