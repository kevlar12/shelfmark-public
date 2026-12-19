FROM python:3.12-slim-bookworm

# uv for fast, locked installs
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# yaz-client: talks Z39.50 to the National Library of Scotland catalogue (core/nls.py)
RUN apt-get update && apt-get install -y --no-install-recommends yaz \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    SHELFMARK_DATA_DIR=/data

# Dependencies first, for better layer caching
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Then the code
COPY README.md ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"
ENTRYPOINT ["shelfmark"]
CMD ["--help"]
