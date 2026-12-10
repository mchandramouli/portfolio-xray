"""Settings the user changes while the app runs: the SEC contact and an OpenFIGI key.

The app writes them into the data folder: the contact into `config/config.yaml` (owner-only,
other lines and comments kept), the key into the secrets store. Values are never logged or
echoed, and an error message never contains them.
"""

from __future__ import annotations

import json
import os
import re

from .config import ConfigError, load_config
from .paths import DataPaths
from .secrets import OPENFIGI_KEY, SecretStore

_KEY_LINE = re.compile(r"^sec_user_agent\s*:.*$", re.MULTILINE)


def sec_contact_is_set(paths: DataPaths) -> bool:
    try:
        return bool(load_config(paths.config_file).sec_contact())
    except ConfigError:
        return False


def save_sec_contact(paths: DataPaths, contact: str) -> None:
    """Write `sec_user_agent` to config.yaml, replacing the line or adding it."""
    contact = " ".join(contact.split())
    if len(contact) < 5 or "\n" in contact:
        raise ConfigError("the SEC contact must be a name and an email, e.g. 'Name name@host.tld'")
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    old = paths.config_file.read_text() if paths.config_file.exists() else ""
    line = f"sec_user_agent: {json.dumps(contact)}"  # a JSON string is a valid YAML string
    new = (
        _KEY_LINE.sub(lambda _: line, old, count=1)
        if _KEY_LINE.search(old)
        else (old + ("" if not old or old.endswith("\n") else "\n") + line + "\n")
    )
    tmp = paths.config_file.with_name(".config.yaml.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(new)
    os.chmod(tmp, 0o600)
    os.replace(tmp, paths.config_file)
    load_config(paths.config_file)  # still valid


def save_openfigi_key(paths: DataPaths, key: str, store: SecretStore | None = None) -> str:
    """Save the key; returns where it went ("keychain" or "file")."""
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", key):
        raise ConfigError("that does not look like an OpenFIGI key")
    return (store or SecretStore(paths.root)).set(OPENFIGI_KEY, key)


def clear_openfigi_key(paths: DataPaths, store: SecretStore | None = None) -> None:
    (store or SecretStore(paths.root)).delete(OPENFIGI_KEY)


__all__ = ["save_sec_contact", "save_openfigi_key", "clear_openfigi_key", "sec_contact_is_set"]
