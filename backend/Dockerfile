# ---------- Stage 1: builder (uv installs dependencies) ----------
FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app

# Dependency files first, so code changes reuse the cached dependency layer
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# Then the code; a non-editable install keeps the runtime independent of src/
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# ---------- Stage 2: runtime (only the .venv, no uv or build tools) ----------
FROM python:3.13-slim
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
CMD ["uvicorn", "resume_agent.api:app", "--host", "0.0.0.0", "--port", "8000"]
