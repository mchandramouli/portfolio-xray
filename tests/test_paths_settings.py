"""Data folders and run-time settings (task 3.4)."""

import os
import stat

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.config import ConfigError, load_config
from portfolio_xray.paths import INBOX_ENV, DataPaths
from portfolio_xray.secrets import OPENFIGI_KEY, SecretStore
from portfolio_xray.settings import (
    clear_openfigi_key,
    save_openfigi_key,
    save_sec_contact,
    sec_contact_is_set,
)

CONTACT = "Test Person person@example.invalid"  # fake, reserved domain
FOLDERS = ["config", "secrets", "inbox", "processed", "failed", "reports", "backups"]


def snapshot(root):
    return sorted(
        (str(p.relative_to(root)), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()
    ), sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_dir())


def test_first_start_on_an_empty_folder_creates_everything(tmp_path, monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    root = tmp_path / "d"
    made = DataPaths.for_root(root).ensure()
    assert {p.name for p in made} >= set(FOLDERS) and root.is_dir()
    assert stat.S_IMODE((root / "secrets").stat().st_mode) == 0o700


def test_a_second_start_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    root = tmp_path / "d"
    DataPaths.for_root(root).ensure()
    (root / "inbox" / "a.csv").write_text("x")
    before = snapshot(root)
    assert DataPaths.for_root(root).ensure() == []
    assert snapshot(root) == before


def test_make_context_creates_the_folders_and_is_stable(tmp_path, monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    cli.make_context(tmp_path / "d", FixedSalt(), raw_fetch=lambda t: None).repo.close()
    assert all((tmp_path / "d" / f).is_dir() for f in FOLDERS)
    before = snapshot(tmp_path / "d")[1]
    cli.make_context(tmp_path / "d", FixedSalt(), raw_fetch=lambda t: None).repo.close()
    assert snapshot(tmp_path / "d")[1] == before


def test_the_inbox_can_point_elsewhere_and_keeps_its_siblings(tmp_path, monkeypatch):
    monkeypatch.setenv(INBOX_ENV, str(tmp_path / "statements" / "inbox"))
    p = DataPaths.for_root(tmp_path / "d")
    p.ensure()
    assert p.inbox == tmp_path / "statements" / "inbox"
    assert p.processed == tmp_path / "statements" / "processed"
    assert p.failed == tmp_path / "statements" / "failed"
    assert not (tmp_path / "d" / "inbox").exists()
    assert (tmp_path / "d" / "reports").is_dir()  # the rest stays in the data folder


def test_save_contact_creates_the_file_owner_only_and_the_config_reads_it(tmp_path):
    p = DataPaths.for_root(tmp_path)
    p.ensure()
    assert not sec_contact_is_set(p)
    save_sec_contact(p, CONTACT)
    assert load_config(p.config_file).sec_user_agent == CONTACT
    assert sec_contact_is_set(p)
    assert stat.S_IMODE(p.config_file.stat().st_mode) == 0o600


def test_save_contact_keeps_other_settings_and_replaces_the_old_value(tmp_path):
    p = DataPaths.for_root(tmp_path)
    p.ensure()
    p.config_file.write_text(
        '# my settings\nkeep_processed: all\nsec_user_agent: "Old old@example.invalid"\n'
    )
    save_sec_contact(p, CONTACT)
    text = p.config_file.read_text()
    assert "# my settings" in text and "keep_processed: all" in text
    assert text.count("sec_user_agent") == 1
    cfg = load_config(p.config_file)
    assert cfg.keep_processed == "all" and cfg.sec_user_agent == CONTACT


@pytest.mark.parametrize("bad", ["", "  ", "ab"])
def test_a_bad_contact_is_refused_and_not_echoed(tmp_path, bad):
    p = DataPaths.for_root(tmp_path)
    with pytest.raises(ConfigError) as e:
        save_sec_contact(p, bad)
    assert bad.strip() == "" or bad not in str(e.value)
    assert not p.config_file.exists()


def test_openfigi_key_is_saved_to_the_secrets_store_and_never_to_config(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENFIGI_API_KEY", raising=False)
    p = DataPaths.for_root(tmp_path)
    p.ensure()
    store = SecretStore(tmp_path, keychain=None)
    assert save_openfigi_key(p, "abcd-1234-efgh", store) == "file"
    assert store.get(OPENFIGI_KEY) == "abcd-1234-efgh"
    assert os.listdir(p.config_dir) == []
    clear_openfigi_key(p, store)
    assert store.get(OPENFIGI_KEY) is None


def test_a_malformed_key_is_refused_without_echo(tmp_path):
    p = DataPaths.for_root(tmp_path)
    with pytest.raises(ConfigError) as e:
        save_openfigi_key(p, "bad key!", SecretStore(tmp_path, keychain=None))
    assert "bad key" not in str(e.value)
