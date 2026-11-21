# check=skip=SecretsUsedInArgOrEnv
# schedule-mcp, hosted mode: streamable HTTP with OAuth, for clients that cannot
# run a local stdio server (a claude.ai scheduled routine, for one).
#
# Secrets are never baked in. At run time:
#   env_file (compose)         the settings, from a mode-600 file on the host
#   /config/projects.toml      the project registry, mounted read-only
#   /data                      google_token.json, oauth_state.json (writable volume)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv

COPY --from=ghcr.io/astral-sh/uv:0.8.17 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY schedule_mcp ./schedule_mcp
RUN uv sync --frozen --no-dev

RUN useradd --uid 10001 --create-home app && mkdir -p /data /config && chown app /data
USER app

ENV PROJECTS_FILE=/config/projects.toml \
    GOOGLE_TOKEN_FILE=/data/google_token.json \
    GOOGLE_CREDENTIALS_FILE=/data/google_credentials.json \
    OAUTH_STATE_FILE=/data/oauth_state.json \
    BIND_HOST=0.0.0.0 BIND_PORT=8765

EXPOSE 8765
ENTRYPOINT ["/app/.venv/bin/schedule-mcp"]
CMD ["serve-http"]
