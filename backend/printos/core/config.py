"""Runtime configuration: data directory layout, port and auth token.

All user data stays local. On Windows the default location is
%APPDATA%\\PrintOS; elsewhere ~/.local/share/printos. The Tauri shell passes
--data-dir explicitly so that the desktop app and the backend agree.
"""
from __future__ import annotations

import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP_VERSION = "1.10.0"


def default_data_dir() -> Path:
    if os.environ.get("PRINTOS_DATA_DIR"):
        return Path(os.environ["PRINTOS_DATA_DIR"])
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return base / "PrintOS"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "PrintOS"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "printos"


def extend_tool_path() -> None:
    """An app started from the Finder (macOS) or a desktop menu (Linux) gets a minimal PATH, without
    Homebrew, ~/.local/bin or Flatpak: add them, so tools installed there (CalculiX, FFmpeg, OrcaSlicer)
    are found like in a terminal. No effect on Windows."""
    if sys.platform == "win32":
        return
    home = Path.home()
    extra = ["/opt/homebrew/bin", "/usr/local/bin", str(home / ".local" / "bin")]
    if sys.platform.startswith("linux"):
        extra += ["/var/lib/flatpak/exports/bin", str(home / ".local" / "share" / "flatpak" / "exports" / "bin")]
    cur = os.environ.get("PATH", "").split(os.pathsep)
    add = [d for d in extra if d not in cur and Path(d).is_dir()]
    if add:
        os.environ["PATH"] = os.pathsep.join([p for p in cur if p] + add)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    keyring: str = "PrintOS"           # name of our entries in the system's keyring
    host: str = "127.0.0.1"
    port: int = int(os.environ.get("PRINTOS_PORT", "8765"))
    token: str = field(default_factory=lambda: os.environ.get("PRINTOS_TOKEN") or secrets.token_urlsafe(32))
    # Background services can be disabled for tests.
    start_background: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / "printos.db"

    def sub(self, name: str) -> Path:
        p = self.data_dir / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def files_dir(self) -> Path:
        return self.sub("files")

    @property
    def thumbs_dir(self) -> Path:
        return self.sub("thumbnails")

    @property
    def photos_dir(self) -> Path:
        return self.sub("photos")

    @property
    def attachments_dir(self) -> Path:
        return self.sub("attachments")

    @property
    def reports_dir(self) -> Path:
        return self.sub("reports")

    @property
    def backups_dir(self) -> Path:
        return self.sub("backups")

    @property
    def analysis_dir(self) -> Path:
        return self.sub("analysis")

    @property
    def simulation_dir(self) -> Path:
        return self.sub("simulation")

    @property
    def slicing_dir(self) -> Path:
        return self.sub("slicing")

    @property
    def timelapses_dir(self) -> Path:
        return self.sub("timelapses")

    @property
    def skills_dir(self) -> Path:
        return self.sub("skills")

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        for p in (self.files_dir, self.thumbs_dir, self.photos_dir, self.attachments_dir,
                  self.reports_dir, self.backups_dir, self.analysis_dir, self.simulation_dir,
                  self.skills_dir, self.timelapses_dir):
            p.mkdir(parents=True, exist_ok=True)


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    from .tenancy import current
    tenant = current()
    if tenant is not None:
        return tenant.settings
    if _settings is None:
        _settings = Settings()
    return _settings


def set_settings(s: Settings) -> None:
    global _settings
    _settings = s
