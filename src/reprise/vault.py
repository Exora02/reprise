"""Where service tokens and secrets live.

The system keychain when there is one (macOS Keychain, Windows Credential Manager,
GNOME Keyring or KWallet through Secret Service). Without one, as on a headless
server, they go to reprise.db, which only your user account can read.
"""

from __future__ import annotations

import json
import os

from .store import Store

SERVICE = "reprise"


def _system_keyring():
    try:
        import keyring
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or getattr(backend, "priority", 1) <= 0:
            return None
        return backend
    except Exception:
        return None


class Vault:
    def __init__(self, store: Store, backend=...):
        self.store = store
        self.keyring = _system_keyring() if backend is ... else backend
        self.where = "the system keychain" if self.keyring else "reprise.db, readable only by you"
        if not self.keyring and store.path:
            os.chmod(store.path, 0o600)

    def get(self, name: str) -> dict:
        if self.keyring:
            raw = self.keyring.get_password(SERVICE, name)
            return json.loads(raw) if raw else {}
        return self.store.get_setting(f"secret.{name}", {})

    def set(self, name: str, value: dict) -> None:
        if self.keyring:
            self.keyring.set_password(SERVICE, name, json.dumps(value))
        else:
            self.store.set_setting(f"secret.{name}", value)

    def delete(self, name: str) -> None:
        if self.keyring:
            try:
                self.keyring.delete_password(SERVICE, name)
            except Exception:  # already gone
                pass
        else:
            self.store.delete_setting(f"secret.{name}")
