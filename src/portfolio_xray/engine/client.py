"""The engine's client: the only thing the web app, the command line and a later agent use to
reach the data. Plain `httpx`, no database, no engine code."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

import httpx

CLIENT_HEADER = "X-Portfolio-Client"
CLIENT_NAME = "portfolio-xray"
DEFAULT_URL = "http://127.0.0.1:8502"


class EngineUnreachable(RuntimeError):
    """No engine answers at the address."""


class EngineError(RuntimeError):
    """The engine refused or failed; the message is a plain sentence for the user."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class EngineClient:
    def __init__(self, url: str | None = None, *, transport: httpx.BaseTransport | None = None,
                 timeout: float = 30.0, http: httpx.Client | None = None):  # fmt: skip
        self.url = (url or os.environ.get("PORTFOLIO_ENGINE_URL") or DEFAULT_URL).rstrip("/")
        self._http = http or httpx.Client(
            base_url=self.url, transport=transport, timeout=timeout,
            headers={CLIENT_HEADER: CLIENT_NAME}, trust_env=False,
        )  # fmt: skip

    def request(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self._http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise EngineUnreachable("The engine is not reachable.") from e
        if r.status_code >= 400:
            try:
                msg = r.json().get("error") or "The engine refused the request."
            except ValueError:
                msg = "The engine refused the request."
            raise EngineError(msg, r.status_code)
        return r.json()

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, json=body if body is not None else {})

    def delete(self, path: str, **params: Any) -> Any:
        return self.request(
            "DELETE", path, params={k: v for k, v in params.items() if v is not None}
        )

    def delete_saved_filter(self, name: str) -> Any:
        """Delete a saved filter. The name is one path segment: `?`, `#`, `%` and `/` in it are
        encoded here so the engine sees the whole name."""
        return self.delete(f"/saved-filters/{quote(name, safe='')}")

    def delete_plan(self, name: str) -> Any:
        """Delete a saved plan; the name is one path segment, encoded here."""
        return self.delete(f"/projection/plans/{quote(name, safe='')}")

    def health(self) -> dict:
        return self.get("/health")

    def state(self) -> dict:
        return self.get("/state")

    def is_up(self) -> bool:
        try:
            return bool(self.health().get("ok"))
        except (EngineUnreachable, EngineError):
            return False

    def close(self) -> None:
        self._http.close()
