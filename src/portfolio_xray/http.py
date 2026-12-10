"""The one HTTP client. Per-host headers and rate limits, plus record and replay.

Rules (build-spec "Network rules"):
- SEC hosts get the SEC contact as User-Agent. With no contact, no request is made.
- Every other host gets a generic client name. The SEC contact never leaves for them.
- Callers never pass a User-Agent.
- Recorded fixtures hold the request method, URL and body and the response. No request headers.

Modes: `live` (network), `record` (network, and save each answer), `replay` (saved answers only;
a request with no saved answer raises, so tests never reach the network).
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

CLIENT_NAME = "portfolio-xray/0.1"
SEC_SUFFIX = "sec.gov"
OPENFIGI_HOST = "api.openfigi.com"


class SecContactMissing(RuntimeError):
    """A request to an SEC host was asked for while no SEC contact is configured."""


class NotRecorded(RuntimeError):
    """Replay mode has no saved answer for this request."""


@dataclass(frozen=True)
class HostPolicy:
    min_interval: float  # seconds between requests to this host
    user_agent: str | None  # None = the SEC contact


SEC_POLICY = HostPolicy(0.15, None)  # about 7 a second; the limit is 10
FIGI_POLICY = HostPolicy(2.5, CLIENT_NAME)  # 25 requests a minute without a key
FIGI_KEY_POLICY = HostPolicy(0.25, CLIENT_NAME)  # 250 a minute with a key (documented limit)
DEFAULT_POLICY = HostPolicy(0.0, CLIENT_NAME)


def is_sec_host(host: str) -> bool:
    return host == SEC_SUFFIX or host.endswith("." + SEC_SUFFIX)


@dataclass(frozen=True)
class Response:
    status: int
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def request_key(method: str, url: str, params: Mapping[str, Any] | None, body: Any) -> str:
    q = urlencode(sorted((params or {}).items()))
    blob = json.dumps(
        {"m": method.upper(), "u": url, "q": q, "b": body}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


class Recorder:
    """Saved answers, one JSON file per request, named by request hash.

    An entry is {method, url, params, body, status, text | b64 | file}. `file` points at a
    fixture next to the entries (`.gz` is decompressed), so a large filing is not stored twice.
    """

    def __init__(self, directory: Path):
        self.dir = Path(directory)

    def path(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def load(self, key: str) -> Response | None:
        p = self.path(key)
        if not p.exists():
            return None
        e = json.loads(p.read_text())
        if "file" in e:
            raw = (p.parent / e["file"]).read_bytes()
            content = gzip.decompress(raw) if e["file"].endswith(".gz") else raw
        elif "b64" in e:
            content = base64.b64decode(e["b64"])
        else:
            content = e.get("text", "").encode()
        return Response(e["status"], content)

    def save(self, key: str, method: str, url: str, params: Any, body: Any, resp: Response) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {
            "method": method.upper(), "url": url, "params": params, "body": body,
            "status": resp.status,
        }  # fmt: skip
        try:
            entry["text"] = resp.content.decode("utf-8")
        except UnicodeDecodeError:
            entry["b64"] = base64.b64encode(resp.content).decode()
        self.path(key).write_text(json.dumps(entry, indent=1, sort_keys=True))


HOST_GROUPS = ("sec.gov", OPENFIGI_HOST)


def count_host(host: str) -> str:
    """The name a host is counted under: every SEC host is `sec.gov`."""
    return SEC_SUFFIX if is_sec_host(host) else host


def _blank() -> dict[str, Any]:
    return {"sent": 0, "failed": {"total": 0, "429": 0, "5xx": 0, "timeout": 0, "other": 0}}


class RequestCounts:
    """Requests sent to each host and how many failed, as counts only (no URL, no item).

    `failed` is split into 429, 5xx, timeout and other; any other error status (a 404, say) and
    any other transport error are `other`. `take()` is the totals so far; `since(before)` is the
    difference, which is how one run's report gets its own numbers."""

    def __init__(self) -> None:
        self._by: dict[str, dict[str, Any]] = {}

    def sent(self, host: str, failure: str | None = None) -> None:
        c = self._by.setdefault(host, _blank())
        c["sent"] += 1
        if failure is not None:
            c["failed"]["total"] += 1
            c["failed"][failure] += 1

    def take(self) -> dict[str, dict[str, Any]]:
        return json.loads(json.dumps(self._by))

    @staticmethod
    def take_all(by_host: dict) -> dict:
        """`by_host` with a missing or empty entry made a zero one (so `since` can subtract)."""
        return {h: v if v and "sent" in v else _blank() for h, v in by_host.items()}

    @staticmethod
    def since(now: dict, before: dict, hosts: tuple[str, ...]) -> dict[str, dict[str, Any]]:
        """`now` minus `before` for each host in `hosts` (all zeros for a host never asked)."""
        out = {}
        for h in hosts:
            a, b = now.get(h) or _blank(), before.get(h) or _blank()
            out[h] = {
                "sent": a["sent"] - b["sent"],
                "failed": {k: a["failed"][k] - b["failed"][k] for k in a["failed"]},
            }
        return out


def failure_kind(status: int | None = None, exc: BaseException | None = None) -> str | None:
    """None for a good answer; else 429, 5xx, timeout or other."""
    if exc is not None:
        return "timeout" if isinstance(exc, httpx.TimeoutException | TimeoutError) else "other"
    if status is None or status < 400:
        return None
    return "429" if status == 429 else "5xx" if status >= 500 else "other"


class HttpClient:
    def __init__(
        self,
        *,
        sec_contact: str | None = None,
        openfigi_key: str | None = None,
        mode: str = "live",
        recorder: Recorder | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 60.0,
    ):
        if mode not in ("live", "record", "replay"):
            raise ValueError(f"unknown mode {mode!r}")
        if mode in ("record", "replay") and recorder is None:
            raise ValueError(f"mode {mode} needs a recorder")
        self._contact = (sec_contact or "").strip() or None
        self._figi_key = openfigi_key
        self.mode = mode
        self.recorder = recorder
        self._client = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True)
        self._clock, self._sleep = clock, sleep
        self._last: dict[str, float] = {}
        self.requests_made = 0  # network requests actually sent
        self.counts = RequestCounts()  # per host, for the run report

    @property
    def has_figi_key(self) -> bool:
        return bool(self._figi_key)

    def __repr__(self) -> str:  # never shows the contact or the key
        return f"HttpClient(mode={self.mode!r}, figi_key={'set' if self._figi_key else 'none'})"

    # --- policy ------------------------------------------------------------------
    def policy_for(self, host: str) -> HostPolicy:
        if is_sec_host(host):
            return SEC_POLICY
        if host == OPENFIGI_HOST:
            return FIGI_KEY_POLICY if self._figi_key else FIGI_POLICY
        return DEFAULT_POLICY

    def headers_for(self, host: str) -> dict[str, str]:
        if is_sec_host(host):
            if not self._contact:
                raise SecContactMissing("sec_user_agent is not set; no request was made")
            return {"User-Agent": self._contact, "Accept-Encoding": "gzip"}
        h = {"User-Agent": CLIENT_NAME}
        if host == OPENFIGI_HOST and self._figi_key:
            h["X-OPENFIGI-APIKEY"] = self._figi_key
        return h

    def _throttle(self, host: str, interval: float) -> None:
        last = self._last.get(host)
        if last is not None:
            wait = interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last[host] = self._clock()

    # --- requests ----------------------------------------------------------------
    def get(self, url: str, params: Mapping[str, Any] | None = None) -> Response:
        return self._counted("GET", url, params, None)

    def post_json(self, url: str, body: Any) -> Response:
        return self._counted("POST", url, None, body)

    def _counted(self, method: str, url: str, params, body) -> Response:
        """Send, and count it for the run report. A request that was never sent (no contact set,
        no recorded answer in replay) is not counted; a timeout or a transport error is."""
        host = count_host((urlsplit(url).hostname or "").lower())
        try:
            resp = self._send(method, url, params, body)
        except (NotRecorded, SecContactMissing):
            raise
        except Exception as e:
            self.counts.sent(host, failure_kind(exc=e))
            raise
        self.counts.sent(host, failure_kind(status=resp.status))
        return resp

    def _send(self, method: str, url: str, params: Mapping[str, Any] | None, body: Any) -> Response:
        host = (urlsplit(url).hostname or "").lower()
        key = request_key(method, url, params, body)
        if self.mode in ("replay",):
            hit = self.recorder.load(key)  # type: ignore[union-attr]
            if hit is None:
                raise NotRecorded(f"{method} {url} {dict(params or {})} has no recorded answer")
            return hit
        headers = self.headers_for(host)  # raises before any request for SEC with no contact
        self._throttle(host, self.policy_for(host).min_interval)
        r = self._client.request(
            method, url, params=params, json=body if method == "POST" else None, headers=headers
        )
        self.requests_made += 1
        resp = Response(r.status_code, r.content)
        if self.mode == "record" and resp.status < 500:
            self.recorder.save(key, method, url, dict(params or {}) or None, body, resp)  # type: ignore[union-attr]
        return resp

    def close(self) -> None:
        self._client.close()


def client_from_config(config, *, openfigi_key: str | None = None, **kw) -> HttpClient:
    """Build the client with the SEC contact from config (or SEC_USER_AGENT)."""
    return HttpClient(sec_contact=config.sec_contact(), openfigi_key=openfigi_key, **kw)
