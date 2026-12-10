"""How a command reaches the engine: a running one, or one it runs for its own length.

`session(paths)` returns a client. When an engine answers at the engine address the command is
its client and nothing else happens. When none does, the command starts an engine in this
process (taking the port first, so two commands at once cannot both do it) and stops it when the
command ends. A second command that loses the port race becomes the first one's client.
"""

from __future__ import annotations

import time
from contextlib import contextmanager

from .client import EngineClient
from .server import EmbeddedEngine, PortInUse, engine_port, engine_url


@contextmanager
def session(paths, make_ctx=None, *, port: int | None = None, retries: int = 100):
    """Yield `(client, embedded)`: a client for the engine, and True when this process is it."""
    port = port if port is not None else engine_port()
    url = engine_url(port)
    client = EngineClient(url)
    try:
        if client.is_up():
            yield client, False
            return
        emb = None
        for _ in range(retries):
            try:
                emb = EmbeddedEngine(paths, make_ctx, port=port).start()
                break
            except PortInUse:  # another command took the port a moment ago: use its engine
                if client.is_up():
                    yield client, False
                    return
                time.sleep(0.1)
        if emb is None:
            raise PortInUse(f"Could not reach or start an engine on port {port}.")
        try:
            yield client, True
        finally:
            emb.stop()
    finally:
        client.close()
