# syntax=docker/dockerfile:1
FROM python:3.13-slim-trixie AS builder

COPY --from=ghcr.io/astral-sh/uv:0.12.1 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Set to anything to include the optional Yahoo quotes.
ARG QUOTES=
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project ${QUOTES:+--extra quotes}
COPY README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable ${QUOTES:+--extra quotes}

FROM python:3.13-slim-trixie
# The base image lags behind Debian's security updates; pip is not needed at run time.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* && pip uninstall -y pip
RUN useradd --create-home --uid 10001 app && install -d -o app -g app -m 700 /data
COPY --from=builder /app/.venv /app/.venv
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FINN_DATA_DIR=/data \
    FINN_HOST=0.0.0.0 \
    FINN_PORT=8050 \
    FINN_COMMAND="docker compose run --rm app finn-book" \
    FINN_QUOTES_HOWTO="make docker-up QUOTES=1"
USER app
VOLUME /data
EXPOSE 8050
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --start-interval=1s CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8050/healthz', headers={'Host': '127.0.0.1:' + os.environ.get('FINN_PUBLIC_PORT', '8050')}), timeout=4)"]
CMD ["finn-book", "serve"]
