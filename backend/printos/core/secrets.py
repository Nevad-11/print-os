"""Secret storage for API keys and printer credentials.

Primary backend: the operating system keyring (Windows Credential Manager on
Windows, Keychain on macOS, Secret Service on Linux). Secrets never touch the
SQLite database and are never returned in full to the UI.

Fallback (only when no OS keyring is usable, e.g. a headless Linux box): a
Fernet-encrypted file in the data directory. The key file sits next to it, so
this only protects against casual disclosure (e.g. a backup shared by
mistake — the key is excluded from backups). The UI reports which backend is
active so the limitation is explicit.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from . import tenancy
from .config import get_settings
from .i18n import tr

log = logging.getLogger("printos.secrets")
_lock = threading.Lock()


def _keyring_usable() -> bool:
    if os.environ.get("PRINTOS_DISABLE_KEYRING") == "1":
        return False
    try:
        import keyring
        from keyring.backends import fail
        kr = keyring.get_keyring()
        if isinstance(kr, fail.Keyring):
            return False
        name = type(kr).__name__.lower()
        if "null" in name or "fail" in name:
            return False
        # chainer with no usable backends
        if hasattr(kr, "backends") and not getattr(kr, "backends"):
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


class SecretStore:
    def __init__(self) -> None:
        self._use_keyring: bool | None = None
        self.vault: Any = None           # PRINT OS Cloud: the few secrets a workspace may give it (printos_cloud/vault.py)

    @property
    def backend(self) -> str:
        if self._use_keyring is None:
            self._use_keyring = _keyring_usable()
        return "os-keyring" if self._use_keyring else "encrypted-file"

    def look_again(self) -> None:
        """The system's keyring may open after this program."""
        self._use_keyring = None

    def describe(self) -> dict[str, Any]:
        if self.backend == "os-keyring":
            import keyring
            return {"backend": "os-keyring", "detail": type(keyring.get_keyring()).__name__,
                    "secure": True}
        return {"backend": "encrypted-file", "secure": False,
                "detail": tr("Aucun trousseau système disponible : chiffrement Fernet local "
                          "(clé stockée dans le dossier de données, exclue des sauvegardes).")}

    # -- encrypted file fallback
    def _fernet(self):
        from cryptography.fernet import Fernet
        key_path = get_settings().data_dir / "secret.key"
        if not key_path.exists():
            key_path.write_bytes(Fernet.generate_key())
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
        return Fernet(key_path.read_bytes())

    def _file_path(self):
        return get_settings().data_dir / "secrets.enc"

    def _load_file(self) -> dict[str, str]:
        p = self._file_path()
        if not p.exists():
            return {}
        return json.loads(self._fernet().decrypt(p.read_bytes()).decode())

    def _save_file(self, data: dict[str, str]) -> None:
        p = self._file_path()
        p.write_bytes(self._fernet().encrypt(json.dumps(data).encode()))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    # -- public API
    def set(self, name: str, value: str) -> None:
        if tenancy.current() is not None:
            if self.vault is None or not self.vault.holds(name):
                # printer credentials stay on the Bridge, in the workshop: the cloud never holds them
                raise ValueError(tr("Ce code s'enregistre sur le Bridge, pas dans le cloud."))
            return self.vault.set(name, value)
        with _lock:
            if self.backend == "os-keyring":
                import keyring
                keyring.set_password(get_settings().keyring, name, value)
            else:
                d = self._load_file()
                d[name] = value
                self._save_file(d)

    def get(self, name: str) -> str | None:
        if tenancy.current() is not None:
            return self.vault.get(name) if self.vault and self.vault.holds(name) else None
        with _lock:
            if self.backend == "os-keyring":
                import keyring
                return keyring.get_password(get_settings().keyring, name)
            return self._load_file().get(name)

    def delete(self, name: str) -> None:
        if tenancy.current() is not None:
            if self.vault and self.vault.holds(name):
                self.vault.delete(name)
            return
        with _lock:
            if self.backend == "os-keyring":
                import keyring
                from keyring.errors import PasswordDeleteError
                try:
                    keyring.delete_password(get_settings().keyring, name)
                except PasswordDeleteError:
                    pass
            else:
                d = self._load_file()
                d.pop(name, None)
                self._save_file(d)

    def masked(self, name: str) -> dict[str, Any]:
        v = self.get(name)
        if not v:
            return {"configured": False}
        return {"configured": True, "hint": "…" + v[-4:] if len(v) >= 8 else "…"}


secrets_store = SecretStore()
