"""Backups and restore.

A backup is a zip containing:
  manifest.json      version, schema, timestamp, sha256 of every entry
  printos.db         consistent snapshot via the SQLite online-backup API
  files/ thumbnails/ photos/ attachments/ reports/ skills/ analysis/ queue/

Excluded on purpose: secrets (OS keyring / secret.key / secrets.enc) — API
keys must be re-entered after restoring on another machine.

Restore validates the archive (manifest, hashes, PRAGMA integrity_check,
schema version), takes a safety backup of the current state, then swaps the
data in place under the global write lock.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from ..core import db
from ..core.config import APP_VERSION, get_settings
from ..core.events import bus
from ..core.i18n import tr

DIRS = ("files", "thumbnails", "photos", "attachments", "reports", "skills", "analysis", "queue")


def _copy_db(source: Path, target: Path) -> None:
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target, timeout=30)) as dst:
        src.backup(dst)


def create_backup(label: str = "manual", include_simulations: bool = False,
                  include_timelapses: bool | None = None) -> dict[str, Any]:
    s = get_settings()
    ts = time.strftime("%Y%m%d-%H%M%S")
    try:
        # Stage on the destination filesystem so only complete archives are listed.
        with tempfile.TemporaryDirectory(dir=s.backups_dir) as td:
            name = f"printos-{ts}-{time.time_ns() % 10**9:09d}-{Path(td).name}-{label}.zip"
            dest = s.backups_dir / name
            archive = Path(td) / name
            snap = Path(td) / "printos.db"
            with db.WRITE_LOCK:
                _copy_db(s.db_path, snap)
            entries: dict[str, str] = {}
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                def add(path: Path) -> None:
                    arc = "printos.db" if path == snap else path.relative_to(s.data_dir).as_posix()
                    with path.open("rb") as source:
                        entries[arc] = hashlib.file_digest(source, "sha256").hexdigest()
                    z.write(path, arc)

                add(snap)
                if include_timelapses is None:
                    include_timelapses = bool(db.get_setting("backup", {}).get("include_timelapses"))
                dirs = (list(DIRS) + (["simulation"] if include_simulations else [])
                        + (["timelapses"] if include_timelapses else []))
                for d in dirs:
                    base = s.data_dir / d
                    for f in base.rglob("*"):
                        # the simulation cache (meshes, solved cases) is rebuilt on demand
                        if f.is_file() and not (d == "simulation" and f.relative_to(base).parts[0] == "_cache"):
                            add(f)
                manifest = {"app": "PRINT OS", "app_version": APP_VERSION, "schema_version": db.schema_version(),
                            "created_at": time.time(), "label": label, "entries": entries}
                z.writestr("manifest.json", json.dumps(manifest, indent=1))
            if label in ("auto", "before-restore"):
                verify(archive)
            archive.replace(dest)
        info = {"name": name, "size": dest.stat().st_size, "entries": len(entries), "created_at": time.time()}
        db.audit("system", "backup.create", info)
        bus.emit("backup.completed", info)
        _apply_retention()
        return info
    except Exception as e:
        bus.emit("backup.failed", {"error": str(e)})
        raise


def _apply_retention() -> None:
    keep = int(db.get_setting("backup", {}).get("keep", 10) or 10)
    autos = sorted(get_settings().backups_dir.glob("printos-*-auto.zip"))
    for old in autos[:-keep] if keep > 0 else []:
        old.unlink(missing_ok=True)


def list_backups() -> list[dict[str, Any]]:
    out = []
    for f in sorted(get_settings().backups_dir.glob("*.zip"), reverse=True):
        out.append({"name": f.name, "size": f.stat().st_size, "created_at": f.stat().st_mtime})
    return out


def backup_path(name: str) -> Path:
    p = (get_settings().backups_dir / name).resolve()
    if p.parent != get_settings().backups_dir.resolve() or p.suffix != ".zip" or not p.exists():
        raise FileNotFoundError(name)
    return p


def verify(path: Path) -> dict[str, Any]:
    if not zipfile.is_zipfile(path):
        raise ValueError(tr("Le fichier n'est pas une archive zip valide"))
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "manifest.json" not in names or "printos.db" not in names:
            raise ValueError(tr("Archive invalide : manifest.json ou printos.db manquant"))
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("app") != "PRINT OS":
            raise ValueError(tr("Ce fichier n'est pas une sauvegarde PRINT OS"))
        for arc, digest in manifest.get("entries", {}).items():
            if arc not in names:
                raise ValueError(tr("Entrée manquante : {0}", arc))
            if Path(arc).is_absolute() or ".." in Path(arc).parts:
                raise ValueError(tr("Chemin dangereux dans l'archive : {0}", arc))
            with z.open(arc) as fh:
                digest_ok = hashlib.file_digest(fh, "sha256").hexdigest() == digest
            if not digest_ok:
                raise ValueError(tr("Empreinte invalide pour {0} (archive corrompue)", arc))
        with tempfile.TemporaryDirectory() as td:
            z.extract("printos.db", td)
            with closing(sqlite3.connect(Path(td) / "printos.db")) as c:
                ok = c.execute("PRAGMA integrity_check").fetchone()[0]
                ver = c.execute("PRAGMA user_version").fetchone()[0]
        if ok != "ok":
            raise ValueError(tr("Base de données corrompue : {0}", ok))
        if ver > len(db.MIGRATIONS):
            raise ValueError(tr("Sauvegarde créée par une version plus récente de PRINT OS"))
    return manifest


def restore(path: Path) -> dict[str, Any]:
    manifest = verify(path)
    # Preserve optional data whenever the incoming archive will replace it.
    folders = {Path(arc).parts[0] for arc in manifest["entries"]}
    safety = create_backup("before-restore", include_simulations="simulation" in folders,
                           include_timelapses=True if "timelapses" in folders else None)
    s = get_settings()
    from ..printers.monitor import monitor
    monitor.stop_all()
    with db.WRITE_LOCK, tempfile.TemporaryDirectory(dir=s.data_dir) as td:
        with zipfile.ZipFile(path) as z:
            z.extractall(td, members=manifest["entries"])
        # SQLite's backup API works with open handles and WAL on Windows.
        _copy_db(Path(td) / "printos.db", s.db_path)
        for d in DIRS + ("simulation", "timelapses"):
            src, dst = Path(td) / d, s.data_dir / d
            # Queued files belong exclusively to the restored database.
            if dst.exists() and (src.exists() or d == "queue"):
                shutil.rmtree(dst)
            if src.exists():
                shutil.move(str(src), dst)
    db.init_db()  # migrate older backups forward
    from ..core.i18n import reset_cache
    reset_cache()  # the restored data may hold another language setting
    from ..core.search import rebuild_all
    rebuild_all()
    monitor.start_all()
    db.audit("user", "backup.restore", {"from": path.name, "safety_backup": safety["name"]})
    return {"restored": path.name, "safety_backup": safety["name"], "schema_version": db.schema_version()}
