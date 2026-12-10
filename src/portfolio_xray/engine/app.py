"""The engine's HTTP API (FastAPI).

`create_app(make_ctx)` takes a function that builds the context once the database is open, so
tests inject an offline one. Nothing here returns a clear account number, the SEC contact or a
key; errors are plain sentences with no values in them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..paths import DataPaths
from .core import Engine

CLIENT_HEADER = "X-Portfolio-Client"
log = logging.getLogger("portfolio_xray.engine")


class ApiError(Exception):
    """A refusal with a plain sentence for the user and an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


def _allowed_hosts(host: str, port: int | None) -> set[str]:
    hosts = {"127.0.0.1", "localhost", "[::1]"}
    names = set(hosts)
    if port is not None:
        names |= {f"{h}:{port}" for h in hosts}
    names.add(host)
    return names


def create_app(
    paths: DataPaths,
    make_ctx: Callable[..., Any] | None = None,
    *,
    port: int | None = None,
    engine: Engine | None = None,
) -> FastAPI:
    eng = engine or Engine(paths, make_ctx)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        eng.start()  # opens the database, seeds, recovers: only after the port is taken
        try:
            yield
        finally:
            eng.stop()

    app = FastAPI(title="Portfolio X-Ray engine", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)  # fmt: skip
    app.state.engine = eng
    app.state.allowed = _allowed_hosts("", port)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # A page open in the browser cannot set this header on a cross-site request, and a
        # rebinding attack arrives with another Host: both are refused before anything runs.
        host = request.headers.get("host", "")
        allowed = app.state.allowed
        host_ok = host in allowed or host.split(":")[0] in (
            "127.0.0.1",
            "localhost",
            "[::1]",
            "testserver",
        )
        if not request.headers.get(CLIENT_HEADER) or not host_ok:
            return JSONResponse({"error": "This request is not allowed."}, status_code=403)
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError):
        return JSONResponse({"error": e.message}, status_code=e.status)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, e: Exception):
        log.error("unexpected error: %s", type(e).__name__)  # the type only; never a value
        return JSONResponse({"error": "Something went wrong. Try again."}, status_code=500)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "ready": eng.ready}

    @app.get("/state")
    def state() -> dict:
        return eng.state()

    @app.post("/sync")
    def start_sync() -> dict:
        res = eng.job.start()
        return {"run_id": res.run_id, "started": res.started}

    @app.get("/sync")
    def get_sync() -> dict:
        return eng.job.snapshot()

    return app
