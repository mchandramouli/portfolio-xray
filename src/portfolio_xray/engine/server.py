"""Run the engine: take the port first, then open the database.

A second engine on the same port cannot take it and exits without having opened the database.
That is the single-instance guard; nothing relies on a file lock.

`serve` runs the engine until a stop signal. `EmbeddedEngine` runs one in a thread for the
length of a command that found none running; both go through `prepare`.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time

DEFAULT_PORT = 8502
HOST = "127.0.0.1"
PORT_ENV = "PORTFOLIO_ENGINE_PORT"
URL_ENV = "PORTFOLIO_ENGINE_URL"


class PortInUse(RuntimeError):
    pass


def engine_port() -> int:
    return int(os.environ.get(PORT_ENV) or DEFAULT_PORT)


def engine_url(port: int | None = None) -> str:
    if port is None and os.environ.get(URL_ENV):
        return os.environ[URL_ENV]
    return f"http://{HOST}:{port if port is not None else engine_port()}"


def bind(port: int, host: str = HOST) -> socket.socket:
    """The listening socket, taken before anything else. Raises `PortInUse`."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # SO_REUSEADDR lets a new engine start at once after one stopped, while the old
        # connections sit in TIME_WAIT. It does not let two engines listen at once: a bind
        # is still refused while any socket is listening on the port.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        s.listen(128)
    except OSError as e:
        s.close()
        raise PortInUse(f"Another engine is already using port {port}.") from e
    s.set_inheritable(True)
    return s


def prepare(paths, make_ctx, port: int, host: str = HOST):
    """(socket, started Engine). The port is taken first; only then is the database opened.
    Raises `PortInUse`, or whatever the engine's start raises (a `ConfigError` for an
    unreadable settings file), after closing the socket."""
    from .core import Engine

    sock = bind(port, host)
    eng = Engine(paths, make_ctx)
    try:
        eng.start()
    except BaseException:
        eng.stop()
        sock.close()
        raise
    return sock, eng


def serve(paths, make_ctx=None, *, port: int | None = None, host: str = HOST) -> int:
    """Run until a stop signal. Returns the exit code: 0 stopped, 2 unreadable settings,
    3 another engine has the port."""
    import uvicorn

    from ..config import ConfigError
    from .app import create_app

    port = port if port is not None else engine_port()
    try:
        sock, eng = prepare(paths, make_ctx, port, host)
    except PortInUse as e:
        print(str(e), file=sys.stderr)
        return 3
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    app = create_app(paths, make_ctx, port=port, engine=eng)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    app.state.server = server
    try:
        server.run(sockets=[sock])  # a stop signal ends this; the lifespan then stops the engine
    finally:
        sock.close()
    return 0


class EmbeddedEngine:
    """An engine in a thread of this process, for the length of one command. It owns the port
    and the database exactly as a separate engine would; the command is its client."""

    def __init__(self, paths, make_ctx=None, *, port: int | None = None):
        self.paths, self.make_ctx = paths, make_ctx
        self.port = port if port is not None else engine_port()
        self.server = None
        self.thread: threading.Thread | None = None
        self.engine = None
        self._sock: socket.socket | None = None

    def start(self) -> EmbeddedEngine:
        """Take the port, open the database, serve. Raises `PortInUse` or `ConfigError`."""
        import uvicorn

        from .app import create_app

        sock, self.engine = prepare(self.paths, self.make_ctx, self.port)
        self._sock = sock
        app = create_app(self.paths, self.make_ctx, port=self.port, engine=self.engine)
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [sock]}, name="embedded-engine"
        )
        self.thread.start()
        deadline = time.monotonic() + 30
        while not self.server.started and time.monotonic() < deadline and self.thread.is_alive():
            time.sleep(0.01)
        return self

    @property
    def url(self) -> str:
        return engine_url(self.port)

    def stop(self) -> None:
        """End the server and give the port back. The listening socket is closed here: uvicorn
        stops accepting on it but does not close a socket it was handed."""
        if self.server is not None:
            self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(30)
        if self._sock is not None:
            self._sock.close()
            self._sock = None
