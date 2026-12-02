"""One age limit for stored lookups, and what a failed refresh does.

`lookup_max_age_days` (config, default 90) is the only age. A stored lookup older than that is
asked for again; when that fails for any reason (no network, an error status, a timeout, a bad
answer) the stored data is used and the lookup is tried again on the next run: a failed refresh
is never stamped as checked. A lookup with nothing stored is the only one that can fail.

`Freshness` is one per run (the engine builds a new context for each). It remembers which hosts
failed: a host that fails three times in a row (or refuses at once, offline) is not asked again
this run, rather than once per position. It counts what could not be refreshed and how old the
stored data used was. It holds names and dates only.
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
    """True when the failure says the host cannot be reached or is overloaded: transport errors,
    timeouts, 429, 5xx, a refused request, a provider error. These count toward giving the host
    up for the run (see `Freshness`). A 404 or a bad answer is about one item and never counts."""
    if isinstance(exc, FetchError):
        return exc.status is None or exc.status == 429 or exc.status >= 500
    name = type(exc).__name__
    return isinstance(exc, HOST_ERRORS) or name in {
        "NotRecorded", "ConnectError", "ConnectTimeout", "ReadTimeout", "TimeoutException",
        "NetworkError", "TransportError", "ProxyError", "SecContactMissing", "ProviderError",
    }  # fmt: skip


def gives_up_at_once(exc: BaseException) -> bool:
    """An offline refusal or a missing SEC contact: nothing will be sent this run, so the host
    is out at the first one."""
    return type(exc).__name__ in {"NotRecorded", "SecContactMissing"}


def parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    t = datetime.fromisoformat(ts)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


STRIKES = 3  # failures in a row that take a host out for the rest of the run


class Freshness:
    """One run's memory of what could not be refreshed. `reset()` forgets it all (a save from
    the page starts clean).

    A host is out for the run after `STRIKES` failures in a row (any success resets the count),
    or at the first offline refusal or missing SEC contact. A 404 or a bad answer about one item
    never counts."""

    def __init__(self, max_age_days: int = DEFAULT_MAX_AGE_DAYS):
        self.max_age_days = max_age_days
        self.max_age = timedelta(days=max_age_days)
        self.reset()

    def reset(self) -> None:
        self.down: set[str] = set()
        self.strikes: dict[str, int] = {}
        self.failed: set[tuple[str, str]] = set()  # stored data used instead of a refresh
        self.kinds: dict[tuple[str, str], str] = {}  # (host, item) -> profile|filing|stock|list
        self.missing: set[tuple[str, str]] = set()  # nothing stored, and the lookup failed
        self.oldest_used: datetime | None = None

    def is_fresh(self, fetched_at: str | None) -> bool:
        """A row with no fetch date is a placeholder, not a stale lookup (it never refreshes)."""
        t = parse_ts(fetched_at)
        return True if t is None else datetime.now(UTC) - t <= self.max_age

    def cutoff(self) -> str:
        return (datetime.now(UTC) - self.max_age).isoformat(timespec="seconds")

    def host_down(self, host: str) -> bool:
        return host in self.down

    def success(self, host: str, item: str | None = None) -> None:
        """The host answered: the streak starts again. `item` is now known, so it is not missing."""
        self.strikes[host] = 0
        if item is not None:
            self.missing.discard((host, item))

    def failure(
        self, host: str, item: str, exc: BaseException | None = None, *, stored: bool = True,
        kind: str = "stock",
    ) -> None:  # fmt: skip
        """A refresh or lookup of `item` at `host` did not happen. With `stored`, stored data is
        used instead (counted in `failed`); without it nothing was stored (counted in `missing`).
        `exc` None means it was not asked (the host is already out, or this item failed earlier
        this run), so no strike is counted."""
        key = (host, item)
        if stored:
            self.failed.add(key)
            self.kinds[key] = kind
        elif kind != "list":  # no fund list stored is not a holding that could not be looked up
            self.missing.add(key)
        if exc is None:
            return
        if gives_up_at_once(exc):
            self.down.add(host)
        elif host_failure(exc):
            self.strikes[host] = self.strikes.get(host, 0) + 1
            if self.strikes[host] >= STRIKES:
                self.down.add(host)

    def lookup_missing(self, item: str) -> bool:
        return any(i == item for _, i in self.missing)

    def used_stored(self, fetched_at: str | None) -> None:
        t = parse_ts(fetched_at)
        if t is not None and (self.oldest_used is None or t < self.oldest_used):
            self.oldest_used = t

    # --- what the run says -------------------------------------------------------------
    def report(self, series_of=None, held=None) -> dict:
        """`series_of(ticker)` gives a fund's series ID, so a fund whose profile and filing both
        failed counts once. `held(series_id)` says whether the user holds that fund directly:
        `funds` counts those only. `funds_all` counts every fund that failed (reference funds
        and funds inside funds too)."""
        funds: set[str] = set()
        stocks = lists = 0
        for key in self.failed:
            kind, item = self.kinds.get(key, "stock"), key[1]
            if kind == "filing":
                funds.add(item)
            elif kind == "profile":
                funds.add((series_of(item) if series_of else None) or item)
            elif kind == "list":
                lists += 1
            else:
                stocks += 1
        funds_all = len(funds)
        if held is not None:
            funds = {f for f in funds if held(f)}
        oldest = self.oldest_used.date().isoformat() if self.oldest_used else None
        return {
            "failed": len(self.failed),
            "funds": len(funds),
            "funds_all": funds_all,
            "stocks": stocks,
            "missing": len(self.missing),
            "hosts": sorted(self.down),
            "oldest_used": oldest,
            "line": line(len(funds), stocks, len(self.missing), oldest, lists),
        }


def line(funds: int, stocks: int, missing: int, oldest: str | None, lists: int = 0) -> str | None:
    """Plain sentences with no amount. None when there is nothing to say."""
    parts = []
    if funds or stocks or lists:
        if funds:
            what = "1 fund and its holdings" if funds == 1 else f"{funds} funds and their holdings"
            head = f"Could not refresh data for {what}"
        elif stocks:
            head = "Could not refresh stock details"
        else:
            head = "Could not refresh the list of funds"
        tail = f" The oldest data used was fetched {oldest}." if oldest else ""
        parts.append(f"{head}, so the stored data was used. It is tried again next run.{tail}")
    if missing:
        who = "1 holding could not be" if missing == 1 else f"{missing} holdings could not be"
        parts.append(f"{who} looked up and {'is' if missing == 1 else 'are'} shown at fund level "
                     "or as Unclassified.")  # fmt: skip
    return " ".join(parts) or None
