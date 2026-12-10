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
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORTFOLIO_NO_KEYCHAIN=1 \
    PORTFOLIO_DATA_DIR=/data \
    PORTFOLIO_INBOX_DIR=/statements/inbox \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    PORTFOLIO_EXEC_UI=1
# A non-root user. The compose file runs the container as the user who started it, so files
# in the mounted folders belong to that user; this one is the fallback.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data /statements \
    && chown app:app /data /statements
COPY --from=build /app /app
USER app
WORKDIR /app
VOLUME ["/data", "/statements"]
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health').status==200 else 1)"
# `portfolio ui` runs the web app. A stop signal reaches it; the sync, if one is running, is a
# separate process and is recovered on the next start.
CMD ["portfolio", "ui", "--port", "8501", "--address", "0.0.0.0"]
