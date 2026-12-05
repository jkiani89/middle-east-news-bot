# syntax=docker/dockerfile:1.7
# Multi-stage Dockerfile for Middle East News Bot
# Builder installs Python deps into /install; runtime keeps only what is needed to run.
#
# Native build toolchain lives in the builder stage only: whenever pip falls back to
# the lxml sdist (no wheel matching the target interpreter/platform), lxml is
# compiled there against the libxml2/libxslt headers.
# The runtime stage carries the lxml shared libraries but no gcc or -dev headers.

FROM python:3.15.2-slim AS builder
WORKDIR /build

# gcc + libxml2/libxslt/zlib headers are required to compile the lxml sdist.
# They stay in this stage and are never inherited by the runtime image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gcc \
        libxml2-dev \
        libxslt1-dev \
        zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

# Install dependencies from requirements.txt into /install
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install --no-deps 'aiogram==3.22.0' \
    && pip install --no-cache-dir --prefix=/install -r requirements.txt


FROM python:3.15.2-slim AS runtime

# tzdata is required for ZoneInfo('Asia/Tehran').
# libxml2/libxslt1.1 are the runtime shared libraries the compiled lxml links
# against; without them every import of lxml.etree fails with a missing .so.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tzdata \
        libxml2 \
        libxslt1.1 \
    && rm -rf /var/lib/apt/lists/*

# Copy installed Python packages from builder
COPY --from=builder /install /usr/local

# Create non-root user
RUN useradd --create-home --shell /bin/bash --uid 1000 appuser

# Application code (owned by appuser, not root)
WORKDIR /app
COPY --chown=appuser:appuser app/ ./app/
COPY --chown=appuser:appuser alembic/ ./alembic/
COPY --chown=appuser:appuser alembic.ini .
COPY --chown=appuser:appuser requirements.txt .
# editorial/sources.json is required at startup by app.collectors.source_manager
COPY --chown=appuser:appuser editorial/ ./editorial/
# Vazirmatn fonts are required to render the Persian daily-report PDF (Phase R-4)
COPY --chown=appuser:appuser assets/ ./assets/

# Python runtime settings
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

USER appuser

# Default command (overridden by docker-compose for migrations)
CMD ["python", "-m", "app.main"]
