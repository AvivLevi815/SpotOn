import keyring

# CAL login is username+password only (no OTP), so both fit in one
# keyring service under fixed, non-secret account names — the OS keychain
# (or whatever backend keyring resolves to) is what actually encrypts
# these at rest, not this module.
SERVICE_NAME = "spoton-cal"
_USERNAME_ACCOUNT = "username"
_PASSWORD_ACCOUNT = "password"


def get_credentials() -> tuple[str, str] | None:
    """(username, password), or None if either half hasn't been set yet."""

    username = keyring.get_password(SERVICE_NAME, _USERNAME_ACCOUNT)
    password = keyring.get_password(SERVICE_NAME, _PASSWORD_ACCOUNT)

    if username is None or password is None:
        return None

    return username, password


def set_credentials(username: str, password: str) -> None:
    keyring.set_password(SERVICE_NAME, _USERNAME_ACCOUNT, username)
    keyring.set_password(SERVICE_NAME, _PASSWORD_ACCOUNT, password)


def clear_credentials() -> None:
    """Deletes both stored values, if present. Used by the settings UI's "forget credentials" action."""

    for account in (_USERNAME_ACCOUNT, _PASSWORD_ACCOUNT):
        try:
            keyring.delete_password(SERVICE_NAME, account)
        except keyring.errors.PasswordDeleteError:
            pass
