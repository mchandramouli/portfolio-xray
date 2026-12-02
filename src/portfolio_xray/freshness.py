"""One age limit for stored lookups, and what a failed refresh does.

`lookup_max_age_days` (config, default 90) is the only age. A stored lookup older than that is
asked for again; when that fails for any reason (no network, an error status, a timeout, a bad
answer) the stored data is used and the lookup is tried again on the next run: a failed refresh
is never stamped as checked. A lookup with nothing stored is the only one that can fail.

`Freshness` is one per run (the engine builds a new context for each). It remembers which hosts
failed, so a host that failed is asked once per run and not once per position, and counts what
could not be refreshed and how old the stored data used was. It holds names and dates only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

DEFAULT_MAX_AGE_DAYS = 90
HOST_ERRORS = (OSError, TimeoutError)  # httpx's errors are OSError-free: see `host_failure`


class FetchError(RuntimeError):
    """A host answered with an error status. `status` is None for a transport failure."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def host_failure(exc: BaseException) -> bool:
    """True when the failure says the host cannot be reached or is overloaded, so asking it
    again this run is pointless: transport errors, timeouts, 429 and 5xx. A 404 or a bad answer
    is about one item and does not take the host out."""
    if isinstance(exc, FetchError):
        return exc.status is None or exc.status == 429 or exc.status >= 500
    name = type(exc).__name__
    return isinstance(exc, HOST_ERRORS) or name in {
        "NotRecorded", "ConnectError", "ConnectTimeout", "ReadTimeout", "TimeoutException",
        "NetworkError", "TransportError", "ProxyError", "SecContactMissing", "ProviderError",
    }  # fmt: skip


def parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    t = datetime.fromisoformat(ts)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


class Freshness:
    def __init__(self, max_age_days: int = DEFAULT_MAX_AGE_DAYS):
        self.max_age_days = max_age_days
        self.max_age = timedelta(days=max_age_days)
        self.down: set[str] = set()
        self.failed: set[tuple[str, str]] = set()
        self.oldest_used: datetime | None = None

    def is_fresh(self, fetched_at: str | None) -> bool:
        """A row with no fetch date is a placeholder, not a stale lookup (it never refreshes)."""
        t = parse_ts(fetched_at)
        return True if t is None else datetime.now(UTC) - t <= self.max_age

    def cutoff(self) -> str:
        return (datetime.now(UTC) - self.max_age).isoformat(timespec="seconds")

    def host_down(self, host: str) -> bool:
        return host in self.down

    def failure(
        self, host: str, item: str, exc: BaseException | None = None, *, stored: bool = True
    ) -> None:
        """A refresh of `item` at `host` did not happen. With `stored`, stored data is used
        instead and the failure is counted; without it nothing was stored (the one lookup that
        can fail), which is not a failed refresh and is not counted."""
        if stored:
            self.failed.add((host, item))
        if exc is None or host_failure(exc):
            self.down.add(host)

    def used_stored(self, fetched_at: str | None) -> None:
        t = parse_ts(fetched_at)
        if t is not None and (self.oldest_used is None or t < self.oldest_used):
            self.oldest_used = t

    # --- what the run says -------------------------------------------------------------
    def report(self) -> dict:
        n = len(self.failed)
        oldest = self.oldest_used.date().isoformat() if self.oldest_used else None
        return {
            "failed": n,
            "hosts": sorted(self.down),
            "oldest_used": oldest,
            "line": line(n, oldest),
        }


def line(failed: int, oldest: str | None) -> str | None:
    """One plain sentence, no amount. None when nothing failed."""
    if not failed:
        return None
    what = "1 stored lookup" if failed == 1 else f"{failed} stored lookups"
    tail = f" The oldest data used was fetched {oldest}." if oldest else ""
    return (
        f"Could not refresh {what}, so the stored data was used. It is tried again next run.{tail}"
    )
