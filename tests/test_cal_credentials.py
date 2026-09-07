import keyring
import keyring.backend
import pytest

from src.domain import cal_credentials


class _InMemoryKeyring(keyring.backend.KeyringBackend):
    """Dict-backed fake so tests never touch the real OS keychain."""

    priority = 1

    def __init__(self):
        self._store = {}

    def get_password(self, service, username):
        return self._store.get((service, username))

    def set_password(self, service, username, password):
        self._store[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self._store[(service, username)]
        except KeyError:
            raise keyring.errors.PasswordDeleteError("not found")


@pytest.fixture(autouse=True)
def fake_keyring():
    original = keyring.get_keyring()
    keyring.set_keyring(_InMemoryKeyring())
    yield
    keyring.set_keyring(original)


def test_get_credentials_returns_none_when_unset():
    assert cal_credentials.get_credentials() is None


def test_set_then_get_credentials_round_trips():
    cal_credentials.set_credentials("aviv", "hunter2")

    assert cal_credentials.get_credentials() == ("aviv", "hunter2")


def test_set_credentials_overwrites_previous_value():
    cal_credentials.set_credentials("aviv", "first")
    cal_credentials.set_credentials("aviv", "second")

    assert cal_credentials.get_credentials() == ("aviv", "second")


def test_clear_credentials_removes_stored_values():
    cal_credentials.set_credentials("aviv", "hunter2")
    cal_credentials.clear_credentials()

    assert cal_credentials.get_credentials() is None


def test_clear_credentials_is_a_no_op_when_unset():
    cal_credentials.clear_credentials()  # must not raise

    assert cal_credentials.get_credentials() is None
