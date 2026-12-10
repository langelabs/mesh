FROM python:3.11-slim AS base

FROM base AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.14 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group container --no-install-project --no-editable
COPY README.md ./
COPY mesh/ mesh/
RUN uv sync --locked --no-dev --group container --no-editable

FROM base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
COPY --from=build /app/.venv .venv
COPY container_app.py ./

USER 10001:10001
EXPOSE 2047
CMD ["/app/.venv/bin/uvicorn", "container_app:app", "--host", "0.0.0.0", "--port", "2047", "--no-proxy-headers", "--ws", "websockets-sansio", "--ws-max-size", "1048576"]
