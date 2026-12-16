# syntax=docker/dockerfile:1
FROM python:3.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 socat \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/server
ENV PATH="/app/server/.venv/bin:${PATH}" \
    PYTHONPATH=/app/server/src:/app/server \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src

EXPOSE 8001 18001
# Keep the Graph callback forwarder running while Uvicorn reloads its worker.
CMD ["sh", "-ec", "socat TCP4-LISTEN:18001,reuseaddr,fork TCP4:127.0.0.1:\"${HAN_GRAPH_CALLBACK_PORT:-8101}\" & exec uvicorn main:app --host 0.0.0.0 --port 8001 --reload --reload-dir src"]
