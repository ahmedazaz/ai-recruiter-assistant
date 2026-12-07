# The recruiter API and its worker (Phase 12). Build context: the repository root.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.8.22 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
# Service dependencies only: no dataset generation or test tools.
RUN uv sync --frozen --no-dev --no-default-groups --no-install-project

COPY src ./src
COPY api ./api
COPY config ./config
COPY db ./db

RUN useradd --uid 10001 --no-create-home app && mkdir -p /data/storage && chown app /data/storage
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --retries=5 --start-period=10s \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health').status == 200 else 1)"
CMD ["sh", "-c", "python src/recruiter/db.py migrate && exec uvicorn api.app.main:app --host 0.0.0.0 --port 8000"]
