"""Secret store: keychain when it works, else an owner-only file. Offline; no real keychain."""

import logging
import os
import stat

import pytest

from portfolio_xray.secrets import OPENFIGI_KEY, SALT, SecretsError, SecretStore


class FakeKeychain:
    def __init__(self, items=None, *, broken=False, lossy=False):
        self.items, self.broken, self.lossy = dict(items or {}), broken, lossy

    def get_password(self, service, user):
        if self.broken:
            raise RuntimeError("no backend")
        return self.items.get((service, user))

    def set_password(self, service, user, value):
        if self.broken:
            raise RuntimeError("no backend")
        if not self.lossy:
            self.items[(service, user)] = value


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_with_no_keychain_the_salt_is_created_in_an_owner_only_file_and_reused(tmp_path):
    s1 = SecretStore(tmp_path, keychain=None)
    salt = s1.get_salt()
    f = tmp_path / "secrets" / SALT
    assert len(salt) == 64 and f.read_text() == salt
    assert mode(f) == 0o600 and mode(f.parent) == 0o700
    assert SecretStore(tmp_path, keychain=None).get_salt() == salt  # next run


def test_an_existing_keychain_salt_is_still_found(tmp_path):
    kc = FakeKeychain({("portfolio-xray", "account-salt"): "old-salt"})
    store = SecretStore(tmp_path, keychain=kc)
    assert store.get_salt() == "old-salt"
    assert not (tmp_path / "secrets").exists()


def test_a_working_keychain_gets_a_new_salt_and_no_file(tmp_path):
    kc = FakeKeychain()
    salt = SecretStore(tmp_path, keychain=kc).get_salt()
    assert kc.items[("portfolio-xray", "account-salt")] == salt
    assert not (tmp_path / "secrets" / SALT).exists()


@pytest.mark.parametrize("kc", [FakeKeychain(broken=True), FakeKeychain(lossy=True)])
def test_a_keychain_that_fails_or_forgets_falls_back_to_the_file(tmp_path, kc):
    store = SecretStore(tmp_path, keychain=kc)
    salt = store.get_salt()
    assert (tmp_path / "secrets" / SALT).read_text() == salt
    assert store.get_salt() == salt


def test_a_loosened_file_is_tightened_when_read(tmp_path):
    store = SecretStore(tmp_path, keychain=None)
    store.set(OPENFIGI_KEY, "abc")
    f = tmp_path / "secrets" / OPENFIGI_KEY
    f.chmod(0o644)
    assert store.get(OPENFIGI_KEY) == "abc" and mode(f) == 0o600


def test_set_reports_where_it_went_and_rejects_empty_and_bad_names(tmp_path):
    assert SecretStore(tmp_path, keychain=None).set("k", "v") == "file"
    assert SecretStore(tmp_path, FakeKeychain()).set("k", "v") == "keychain"
    with pytest.raises(SecretsError):
        SecretStore(tmp_path, keychain=None).set("k", "  ")
    with pytest.raises(SecretsError):
        SecretStore(tmp_path, keychain=None).get("../x")


def test_the_openfigi_key_prefers_the_environment(tmp_path, monkeypatch):
    store = SecretStore(tmp_path, keychain=None)
    monkeypatch.delenv("OPENFIGI_API_KEY", raising=False)
    assert store.openfigi_key() is None
    store.set(OPENFIGI_KEY, "from-file")
    assert store.openfigi_key() == "from-file"
    monkeypatch.setenv("OPENFIGI_API_KEY", "from-env")
    assert store.openfigi_key() == "from-env"


def test_the_salt_is_never_printed_or_logged(tmp_path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    store = SecretStore(tmp_path, keychain=None)
    salt = store.get_salt()
    store.get_salt()
    out = capsys.readouterr()
    assert salt not in out.out + out.err + caplog.text
    assert salt not in repr(store) and salt not in str(SecretsError("empty secret"))


def test_no_temp_file_is_left_behind(tmp_path):
    SecretStore(tmp_path, keychain=None).set("k", "v")
    assert os.listdir(tmp_path / "secrets") == ["k"]
