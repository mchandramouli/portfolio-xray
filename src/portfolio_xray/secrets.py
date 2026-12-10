"""One store for the account salt and API keys.

Order: the OS keychain when one works, else an owner-only file under `<data>/secrets/`.
A value already in either place is found first, so an existing keychain salt keeps working.
Values are never printed, logged, put in an error message or shown by `repr`.
"""

from __future__ import annotations

import os
import secrets as _stdlib_secrets
import stat
from pathlib import Path
from typing import Protocol

KEYCHAIN_SERVICE = "portfolio-xray"
SALT = "account-salt"  # same keychain entry as before the store existed
OPENFIGI_KEY = "openfigi-api-key"
_NAME_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789-_")


class Keychain(Protocol):
    def get_password(self, service: str, user: str) -> str | None: ...
    def set_password(self, service: str, user: str, value: str) -> None: ...
    def delete_password(self, service: str, user: str) -> None: ...


class SecretsError(RuntimeError):
    """Never carries a secret value."""


def system_keychain() -> Keychain | None:
    """The OS keychain, or None when there is none that works (a container, a headless box)."""
    if os.environ.get("PORTFOLIO_NO_KEYCHAIN"):  # containers and tests: the file store only
        return None
    try:
        import keyring
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or "null" in type(backend).__name__.lower():
            return None
        return keyring
    except Exception:
        return None


class SecretStore:
    def __init__(self, data_dir: Path | str, keychain: Keychain | None | str = "system"):
        self.dir = Path(data_dir) / "secrets"
        self._keychain = system_keychain() if keychain == "system" else keychain

    def __repr__(self) -> str:
        return f"SecretStore({self.dir})"

    # --- files ------------------------------------------------------------------------
    def _path(self, name: str) -> Path:
        if not name or set(name) - _NAME_CHARS:
            raise SecretsError("invalid secret name")
        return self.dir / name

    def _read_file(self, name: str) -> str | None:
        path = self._path(name)
        try:
            if stat.S_IMODE(path.stat().st_mode) & 0o077:
                path.chmod(0o600)  # tighten a file someone loosened
            return path.read_text(encoding="utf-8").strip() or None
        except FileNotFoundError:
            return None

    def _write_file(self, name: str, value: str) -> None:
        path = self._path(name)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.dir.chmod(0o700)
        tmp = path.with_name(f".{name}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    # --- keychain ---------------------------------------------------------------------
    def _read_keychain(self, name: str) -> str | None:
        if self._keychain is None:
            return None
        try:
            return self._keychain.get_password(KEYCHAIN_SERVICE, name) or None
        except Exception:
            return None

    def _write_keychain(self, name: str, value: str) -> bool:
        if self._keychain is None:
            return False
        try:
            self._keychain.set_password(KEYCHAIN_SERVICE, name, value)
            return self._keychain.get_password(KEYCHAIN_SERVICE, name) == value
        except Exception:
            return False

    # --- public -----------------------------------------------------------------------
    def get(self, name: str) -> str | None:
        return self._read_keychain(name) or self._read_file(name)

    def set(self, name: str, value: str) -> str:
        """Save a value; returns where it went: "keychain" or "file"."""
        value = value.strip()
        if not value:
            raise SecretsError("empty secret")
        if self._write_keychain(name, value):
            return "keychain"
        self._write_file(name, value)
        return "file"

    def delete(self, name: str) -> None:
        """Remove the value from the keychain and from the file."""
        path = self._path(name)
        if self._keychain is not None:
            try:
                self._keychain.delete_password(KEYCHAIN_SERVICE, name)
            except Exception:  # nothing stored there, or no backend: the file still goes
                pass
        path.unlink(missing_ok=True)

    def get_salt(self) -> str:
        """The account salt, created on first use. If it is lost, files stop matching their
        accounts; backing up the data folder backs it up when it is in the file."""
        salt = self.get(SALT)
        if salt:
            return salt
        salt = _stdlib_secrets.token_hex(32)
        self.set(SALT, salt)
        return salt

    def openfigi_key(self) -> str | None:
        """From the environment first, then the store."""
        return os.environ.get("OPENFIGI_API_KEY", "").strip() or self.get(OPENFIGI_KEY)
