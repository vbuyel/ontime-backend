# ==============================================================================
# Multi-stage Dockerfile for On Time Backend
# Python version: 3.13-slim
# ==============================================================================

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install minimal OS dependencies for healthchecks
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python production dependencies from the lock file (single source of truth)
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy application codebase
COPY . .

# Security: non-root user
RUN useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Launch the uvicorn ASGI production server. Migrations are NOT run here: the one-shot
# `migrate` service (docker-compose.yml) applies them once before backend/worker start,
# so parallel replicas never race on the schema. The background worker uses the same
# image with `python -m workers`.
# --proxy-headers honours X-Forwarded-For only from FORWARDED_ALLOW_IPS (the trusted
# reverse proxy; defaults to 127.0.0.1) so rate limiting sees real client IPs.
# Keep a single worker while RATE_LIMIT_STORAGE_URI is the in-memory default.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
