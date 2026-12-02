import keyring
import keyring.backend
import keyring.errors
import pytest


class MemoryKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.refuse = False  # act like a user who clicks "Deny"
        self.reads = 0

    def get_password(self, service, username):
        self.reads += 1
        if self.refuse:
            raise keyring.errors.KeyringLocked("User canceled the operation.")
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if self.store.pop((service, username), None) is None:
            raise keyring.errors.PasswordDeleteError(username)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Each test gets its own data folder and an in-memory keychain."""
    from binjari import inventory

    monkeypatch.setenv("BINJARI_HOME", str(tmp_path))
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    inventory.retry_keychain()
    yield backend
