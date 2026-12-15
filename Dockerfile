FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

ENV UV_MANAGED_PYTHON=1 \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python \
    PATH="/app/.venv/bin:${PATH}" \
    PORT=8000

COPY pyproject.toml uv.lock .python-version README.md ./
COPY src/ src/
COPY assets/catalog.json assets/catalog.json

RUN --mount=type=bind,source=.,target=/context set -eu; \
    for directory in data scripts; do \
        if [ -d "/context/$directory" ]; then cp -a "/context/$directory" .; fi; \
    done; \
    mkdir -p src/autosnab/static; \
    uv sync --frozen --no-dev; \
    uv pip install --no-deps openpyxl==3.1.5 et-xmlfile==2.0.0

EXPOSE ${PORT}

CMD ["sh", "-c", "exec uvicorn autosnab.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
