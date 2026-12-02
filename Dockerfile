# Portfolio X-Ray. Builds with no secrets and no personal data: the SEC contact and any
# OpenFIGI key are entered in the web app (or the environment) and live in the data folder.
FROM python:3.12-slim AS build
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

FROM python:3.12-slim
# One container, two processes, started and watched by `portfolio start`:
#   * the engine owns the database and the data folder; it listens on 127.0.0.1 INSIDE the
#     container, so its port cannot be reached from the host even if someone publishes ports;
#   * the web app listens on 0.0.0.0 inside the container (so the host's published port reaches
#     it) and talks to the engine over loopback. It is given no data path.
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORTFOLIO_NO_KEYCHAIN=1 \
    PORTFOLIO_DATA_DIR=/data \
    PORTFOLIO_INBOX_DIR=/statements/inbox \
    PORTFOLIO_INBOX_LABEL=/statements/inbox \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
# A non-root user. The compose file runs the container as the user who started it, so files in
# the mounted folders belong to that user; this one is the fallback when none is given.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data /statements \
    && chown app:app /data /statements
COPY --from=build /app /app
USER app
WORKDIR /app
VOLUME ["/data", "/statements"]
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request as u,sys; o=u.build_opener(u.ProxyHandler({})); sys.exit(0 if o.open('http://127.0.0.1:8501/_stcore/health').status==200 else 1)"
# `portfolio start` passes SIGTERM to the engine first and waits for it (it ends a run at the
# next position and discards the snapshot being built), then stops the web app. If either
# process ends, it exits, the container stops, and `restart: unless-stopped` starts it again.
CMD ["portfolio", "start", "--port", "8501", "--address", "0.0.0.0", "--data-dir", "/data"]
