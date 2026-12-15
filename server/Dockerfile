# syntax=docker/dockerfile:1
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 socat \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/server
ENV PATH="/app/server/.venv/bin:${PATH}" \
    PYTHONPATH=/app/server/src \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY docker-entrypoint.sh ./docker-entrypoint.sh

EXPOSE 8001 18001
CMD ["sh", "docker-entrypoint.sh"]
