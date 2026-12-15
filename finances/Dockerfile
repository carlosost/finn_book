# syntax=docker/dockerfile:1
# ---------- Stage 1: build do ambiente ----------
FROM python:3.13-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Camada de dependências: invalida apenas quando pyproject/uv.lock mudam.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev

# ---------- Stage 2: runtime ----------
FROM python:3.13-slim-bookworm

RUN useradd --create-home --uid 10001 app
WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app . /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER app
EXPOSE 8050

# 1 worker: o app persiste estado em CSV no diretório de trabalho; múltiplos
# workers geram escrita concorrente no mesmo arquivo. Threads dão concorrência de I/O.
CMD ["gunicorn", "myindex:server", "--bind", "0.0.0.0:8050", "--workers", "1", "--threads", "4", "--timeout", "60"]
