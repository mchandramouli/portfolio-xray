"""Account identity, naming, closing and the account rules from the design."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

from .config import Config
from .db.repo import Repo
from .models import Statement, last_four

ACCOUNT_TYPES = ("taxable", "IRA", "Roth", "401k", "HSA")
UNKNOWN_TYPE = "Unknown type"


class SaltStore(Protocol):
    def get_salt(self) -> str: ...


class FixedSalt:
    """For tests."""

    def __init__(self, salt: str = "test-salt"):
        self.salt = salt

    def get_salt(self) -> str:
        return self.salt


def _norm(s: str) -> str:
    return "".join(ch for ch in s if ch.isalnum()).upper()


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


def account_key(salt: str, institution: str, ident: str) -> str:
    return _digest(salt, institution.lower(), _norm(ident))


def number_hash(salt: str, ident: str) -> str:
    """Institution-free hash, so the same number at two institutions can be noticed."""
    return _digest(salt, "number", _norm(ident))


def make_label(institution: str, account_id: str | None, name: str | None) -> str:
    inst = institution.replace("_", " ").title()
    if name and not account_id:
        return f"{inst} {name}"
    tail = last_four(account_id)
    return f"{inst} …{tail}" if tail else inst


class NeedsName(Exception):
    """The statement has no account number and the user has not named the account yet."""

    def __init__(self, institution: str, source_id: str):
        super().__init__(f"{institution}: file has no account number; name the account")
        self.institution, self.source_id = institution, source_id


class SourceConflict(Exception):
    """A second source tried to write an account that already has an authoritative source."""


@dataclass(frozen=True)
class Resolved:
    account_key: str
    label: str
    created: bool
    ignored: bool = False  # an ignored duplicate: callers skip its snapshot
    closed: bool = False  # a closed account: callers skip its snapshot and say so


class Accounts:
    def __init__(self, repo: Repo, salt: SaltStore, config: Config | None = None):
        self.repo, self.config = repo, config or Config()
        self._salt = salt

    @property
    def salt(self) -> str:
        return self._salt.get_salt()

    # --- identity -----------------------------------------------------------------
    def resolve(
        self, st: Statement, user_name: str | None = None, file_hash: str | None = None
    ) -> Resolved:
        """Find or create the account for a statement. Never stores a clear account number."""
        inst = st.institution.lower()
        ident = st.account_id or user_name
        if not ident:
            ref = {"institution": inst, "source": st.source_id}
            if file_hash:  # one item per file, so naming one file closes only its own
                ref["file_hash"] = file_hash
            self.repo.add_review_item("unnamed_account", ref)
            raise NeedsName(inst, st.source_id)
        key = account_key(self.salt, inst, ident)
        row = self.repo.get_account(key)
        if row:
            if row["status"] == "closed":  # ignored before the source check: nothing is written
                return Resolved(key, row["shown_name"], False, closed=True)
            if row["authoritative_source"] != st.source_id:
                raise SourceConflict(
                    f"{row['shown_name']} is fed by {row['authoritative_source']!r}; "
                    f"{st.source_id!r} is not authoritative (use accounts set-source)"
                )
            return Resolved(key, row["shown_name"], False, row["status"] == "ignored_duplicate")

        name = user_name or st.label_hint
        label = make_label(inst, st.account_id, None if st.account_id else name)
        nh = number_hash(self.salt, st.account_id) if st.account_id else None
        atype = None
        self.repo.insert_account(key, inst, label, st.source_id, atype, nh)
        if st.account_type_hint:
            # A suggestion only: the user confirms it, so the type stays unknown until then.
            self.repo.add_review_item(
                "unknown_account_type", {"account": key, "suggested": st.account_type_hint}
            )
        else:
            self.repo.add_review_item("unknown_account_type", {"account": key})
        self._flag_duplicates(key, nh)
        return Resolved(key, label, True)

    # --- type, name, close --------------------------------------------------------
    def type_label(self, account_key_: str) -> str:
        row = self.repo.get_account(account_key_)
        return row["account_type"] or UNKNOWN_TYPE

    def set_type(self, account_key_: str, account_type: str) -> None:
        if account_type not in ACCOUNT_TYPES:
            raise ValueError(f"account type must be one of {ACCOUNT_TYPES}")
        self._require(account_key_)
        self.repo.update_account(account_key_, account_type=account_type)
        for item in self.repo.list_review_items("open", "unknown_account_type"):
            import json

            if json.loads(item["ref"]).get("account") == account_key_:
                self.repo.set_review_status(item["item_id"], "resolved")

    def rename(self, account_key_: str, name: str) -> None:
        """Set the friendly name; an empty name clears it. The label is never changed."""
        self._require(account_key_)
        self.repo.update_account(account_key_, friendly_name=" ".join(name.split()) or None)

    def close(self, account_key_: str, on: date | None = None) -> None:
        """Remove from the current view from `on`. History is kept."""
        self._require(account_key_)
        self.repo.update_account(
            account_key_, status="closed", closed_on=(on or date.today()).isoformat()
        )

    def find(self, text: str) -> str:
        """An account key from a key prefix or a fragment of its label or friendly name; exactly
        one must match."""
        rows = self.repo.list_accounts()
        exact = [r for r in rows if text in (r["account_key"], r["label"], r["friendly_name"])]
        low = text.lower()
        hits = exact or [
            r
            for r in rows
            if r["account_key"].startswith(text)
            or low in r["label"].lower()
            or low in (r["friendly_name"] or "").lower()
        ]
        if len(hits) != 1:
            raise LookupError(f"{text!r} matches {len(hits)} accounts")
        return hits[0]["account_key"]

    def _require(self, key: str) -> None:
        if not self.repo.get_account(key):
            raise LookupError(f"no account {key}")

    # --- duplicates and authoritative source ----------------------------------------
    def _flag_duplicates(self, key: str, nh: str | None) -> None:
        if not nh:
            return
        for other in self.repo.accounts_by_number_hash(nh):
            if other["account_key"] != key and other["status"] != "ignored_duplicate":
                self.repo.add_review_item(
                    "duplicate_account", {"accounts": sorted([key, other["account_key"]])}
                )

    def find_identical_positions(self) -> list[tuple[str, str]]:
        """Pairs of open accounts at different institutions with identical positions."""
        rows = [r for r in self.repo.list_accounts() if r["status"] == "open"]
        prints = {r["account_key"]: self.repo.position_fingerprint(r["account_key"]) for r in rows}
        out = []
        for i, a in enumerate(rows):
            for b in rows[i + 1 :]:
                fa, fb = prints[a["account_key"]], prints[b["account_key"]]
                if a["institution"] != b["institution"] and fa and fa == fb:
                    out.append((a["account_key"], b["account_key"]))
                    self.repo.add_review_item(
                        "duplicate_account",
                        {"accounts": sorted([a["account_key"], b["account_key"]])},
                    )
        return out

    def mark_authoritative(self, keep: str, ignore: str) -> None:
        """The user decides which of two views of one account counts. The other is ignored."""
        self._require(keep)
        self._require(ignore)
        self.repo.update_account(ignore, status="ignored_duplicate", duplicate_of=keep)
        self.repo.resolve_review_where("duplicate_account", {"accounts": sorted([keep, ignore])})

    def set_source(self, account_key_: str, source_id: str) -> None:
        self._require(account_key_)
        self.repo.update_account(account_key_, authoritative_source=source_id)

    # --- warnings ----------------------------------------------------------------
    def warnings(self, today: date | None = None) -> list[str]:
        today = today or date.today()
        rows = self.repo.latest_statement_dates()
        out = []
        dates = []
        for r in rows:
            d = date.fromisoformat(r["statement_date"])
            dates.append(d)
            if today - d > timedelta(days=self.config.stale_account_days):
                out.append(
                    f"stale: {r['shown_name']} last statement {d} ({(today - d).days} days ago)"
                )
        if dates and (max(dates) - min(dates)).days > self.config.mixed_dates_days:
            out.append(
                f"mixed dates: statements span {min(dates)} to {max(dates)} "
                f"({(max(dates) - min(dates)).days} days)"
            )
        return out
