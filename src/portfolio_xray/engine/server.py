"""Run the engine: take the port first, then open the database.

A second engine on the same port cannot take it and exits without having opened the database.
That is the single-instance guard; nothing relies on a file lock.
"""

from __future__ import annotations

import os
import socket
import sys

DEFAULT_PORT = 8502
HOST = "127.0.0.1"
PORT_ENV = "PORTFOLIO_ENGINE_PORT"
URL_ENV = "PORTFOLIO_ENGINE_URL"


class PortInUse(RuntimeError):
    pass


def engine_port() -> int:
    return int(os.environ.get(PORT_ENV) or DEFAULT_PORT)


def engine_url() -> str:
    return os.environ.get(URL_ENV) or f"http://{HOST}:{engine_port()}"


def bind(port: int, host: str = HOST) -> socket.socket:
    """The listening socket, taken before anything else. Raises `PortInUse`."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # no SO_REUSEADDR: a second engine must be refused while the first is listening
        s.bind((host, port))
        s.listen(128)
    except OSError as e:
        s.close()
        raise PortInUse(f"Another engine is already using port {port}.") from e
    s.set_inheritable(True)
    return s


def serve(paths, make_ctx=None, *, port: int | None = None, host: str = HOST) -> int:
    """Run until a stop signal. Returns the exit code."""
    import uvicorn

    from .app import create_app

    port = port if port is not None else engine_port()
    try:
        sock = bind(port, host)
    except PortInUse as e:
        print(str(e), file=sys.stderr)
        return 3
    app = create_app(paths, make_ctx, port=port)
    config = uvicorn.Config(app, log_level="warning", access_log=False, lifespan="on")
    server = uvicorn.Server(config)
    app.state.server = server
    server.run(sockets=[sock])
    return 0
