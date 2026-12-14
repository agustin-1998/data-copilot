# API image for the EC2 deployment (issue #31, ADR 0012).
# Built on the server itself: the t4g instance is arm64, and python:3.13-slim
# publishes an arm64 variant, so no cross-building is needed.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /bin/uv

# Compile .pyc files now (the app user cannot write next to the code later),
# keep no download cache in the image, and use the image's own Python.
ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app/backend

# Dependencies first: Docker reuses this layer until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# Then the project itself, installed editable: config.py finds the repository
# root three folders above its own file, which is /app here.
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN uv sync --locked --no-dev

# Run as a user without root rights. It owns only the folder where the seed
# downloads the dataset (/app/db/data); the code stays read-only to it.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/db/data \
    && chown app:app /app/db/data
USER app

ENV PATH="/app/backend/.venv/bin:$PATH"
EXPOSE 8000

# One process: paused questions live in memory (ADR 0012).
# --no-proxy-headers turns off uvicorn's own X-Forwarded-For handling, so only
# the app's middleware reads it, and only from Caddy (TRUSTED_PROXIES).
CMD ["uvicorn", "data_copilot.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
