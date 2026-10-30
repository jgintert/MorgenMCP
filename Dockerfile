# morgenmcp for chupa: the MCP server as a sidecar behind agentgateway
# (chupa-agentgateway, docs/superpowers/specs/2026-10-26-phase4-morgen-connectbase-design.md,
# decisions D6 and D7). The server code is af6e426's, unchanged: the daily journal runs that
# commit as a stdio server, and this commit adds only this file and .dockerignore.
#
# Build from a clean `git clone` at a tag, never from a working tree (chupa-agentgateway's
# deploy/build-mcp-morgen.sh does). Configured by environment only; no .env is read.
# The sidecar runs the CMD below with FASTMCP_HOST, FASTMCP_PORT, FASTMCP_STATELESS_HTTP,
# MORGENMCP_DATA_DIR and MORGEN_API_KEY set by compose.

# Digest-pinned so a rebuild cannot move Python or uv underneath us. The same pins as
# obsidian-brain's chupa-2 image, so chupa already has both.
FROM python:3.14-slim@sha256:a2b82f3c48559aa0a8446d9af49826b6e2b2016f4cd2afabfe6013ec53729170 AS base

COPY --from=ghcr.io/astral-sh/uv:0.12.2@sha256:069a51314a7bb6031777a9273205fe1b0b19e914ef418207d1338b268df641dd /uv /usr/local/bin/uv

# Use the image's Python, never a uv-downloaded one (.python-version is not copied, so a
# patch-level mismatch with it cannot fail the build). Bytecode is compiled at build time.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# Dependencies first, as their own layer. --frozen installs exactly uv.lock.
# --no-install-project: pyproject.toml has no [build-system], so installing the project
# would fetch an unpinned build backend. PYTHONPATH below makes the package importable.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY morgenmcp/ morgenmcp/

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1

CMD ["python", "-c", "from morgenmcp.server import mcp; mcp.run(transport='http')"]

# The suite inside the image. Built only on request (`docker build --target test`) and run
# with --network none, so a mis-selected live test fails instead of reaching Morgen. The
# integration tests stay deselected by pyproject's addopts. The runtime image below is the
# last stage and holds neither the tests nor the dev dependencies.
FROM base AS test
RUN uv sync --frozen --extra dev --no-install-project
COPY tests/ tests/
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]

FROM base
