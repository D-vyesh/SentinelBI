# SentinelBI — Hardened Multi-Stage FastAPI Production Image (Python 3.12 + uv)
# Build from repository root so both `backend/` and `semantic/` YAML models are packaged:
#   docker build -f backend/Dockerfile -t sentinelbi-backend:local .

FROM ghcr.io/astral-sh/uv:0.6-python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app/backend

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./alembic.ini
RUN uv sync --frozen --no-dev --no-editable


FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:$PATH" \
    SEMANTIC_DIR="/app/semantic" \
    LAKEHOUSE_DIR="/app/lakehouse"

RUN groupadd --gid 10001 sentinel \
    && useradd --uid 10001 --gid sentinel --shell /usr/sbin/nologin --create-home sentinel \
    && mkdir -p /app/backend /app/semantic /app/lakehouse \
    && chown -R sentinel:sentinel /app

WORKDIR /app/backend

COPY --from=builder --chown=sentinel:sentinel /app/backend/.venv /app/backend/.venv
COPY --from=builder --chown=sentinel:sentinel /app/backend/app /app/backend/app
COPY --from=builder --chown=sentinel:sentinel /app/backend/alembic /app/backend/alembic
COPY --from=builder --chown=sentinel:sentinel /app/backend/alembic.ini /app/backend/alembic.ini
COPY --chown=sentinel:sentinel semantic /app/semantic

USER sentinel

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"]
