FROM ghcr.io/astral-sh/uv:0.13.0 AS uv
FROM python:3.12-slim

COPY --from=uv /uv /uvx /bin/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy
WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
COPY app ./app
COPY semantic ./semantic
COPY scripts ./scripts
COPY infra/demo/create_approved_views.sql ./infra/demo/create_approved_views.sql
COPY web ./web
RUN uv sync --locked --no-dev --no-install-project

RUN mkdir -p /var/lib/data-analyst && chown 10001:10001 /var/lib/data-analyst
USER 10001:10001
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
