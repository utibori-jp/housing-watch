# One image for the daily job and the MCP server.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

# uid 1000 / gid 100, the same owner the honeypot volumes use, so fsGroup on
# the pod lines up with what the image expects.
RUN useradd --uid 1000 --gid 100 --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv

# Dependencies first, from the lockfile alone, so they stay cached while the
# source changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src/ src/
RUN uv sync --frozen --no-dev

ENV PATH=/app/.venv/bin:$PATH \
    HOUSING_DATA_DIR=/data \
    HOUSING_SEARCHES=/data/searches/searches.yaml

USER 1000:100

ENTRYPOINT ["housing-watch"]
