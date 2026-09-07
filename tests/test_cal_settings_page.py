from pathlib import Path

import keyring
import keyring.backend
import pytest
from streamlit.testing.v1 import AppTest

from src.domain import cal_credentials

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "cal_settings.py"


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


def test_page_shows_no_credentials_warning_when_unset():
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("No CAL credentials saved yet" in w.value for w in at.warning)


def test_saving_credentials_persists_via_keyring():
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="cal_username_input").set_value("aviv")
    at.text_input(key="cal_password_input").set_value("hunter2")
    at.button(key="FormSubmitter:cal_credentials_form-Save credentials").click().run()

    assert not at.exception
    assert cal_credentials.get_credentials() == ("aviv", "hunter2")
    assert any("Credentials are set for username **aviv**" in i.value for i in at.info)


def test_forgetting_credentials_clears_keyring():
    cal_credentials.set_credentials("aviv", "hunter2")

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    at.button(key="cal_forget_credentials_button").click().run()

    assert not at.exception
    assert cal_credentials.get_credentials() is None
