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

import hashlib
import json
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from . import autostart
from ..core import db
from ..core.config import APP_VERSION, get_settings
from ..core.events import bus
from ..core.i18n import tr

DIRS = ("files", "thumbnails", "photos", "attachments", "reports", "skills", "analysis", "queue")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(label: str = "manual", include_simulations: bool = False,
                  include_timelapses: bool | None = None) -> dict[str, Any]:
    s = get_settings()
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"printos-{ts}-{label}.zip"
    dest = s.backups_dir / name
    try:
        with tempfile.TemporaryDirectory() as td:
            snap = Path(td) / "printos.db"
            with db.WRITE_LOCK:
                src = sqlite3.connect(s.db_path)
                dst = sqlite3.connect(snap)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
            entries: dict[str, str] = {"printos.db": _sha256(snap)}
            with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                z.write(snap, "printos.db")
                if include_timelapses is None:
                    include_timelapses = bool(db.get_setting("backup", {}).get("include_timelapses"))
                dirs = (list(DIRS) + (["simulation"] if include_simulations else [])
                        + (["timelapses"] if include_timelapses else []))
                for d in dirs:
                    base = s.data_dir / d
                    if not base.exists():
                        continue
                    for f in base.rglob("*"):
                        # the simulation cache (meshes, solved cases) is rebuilt on demand
                        if f.is_file() and not (d == "simulation" and f.relative_to(base).parts[0] == "_cache"):
                            arc = f.relative_to(s.data_dir).as_posix()
                            entries[arc] = _sha256(f)
                            z.write(f, arc)
                manifest = {"app": "PRINT OS", "app_version": APP_VERSION, "schema_version": db.schema_version(),
                            "created_at": time.time(), "label": label, "entries": entries}
                z.writestr("manifest.json", json.dumps(manifest, indent=1))
        info = {"name": name, "size": dest.stat().st_size, "entries": len(entries), "created_at": time.time()}
        db.audit("system", "backup.create", info)
        bus.emit("backup.completed", info)
        _apply_retention()
        return info
    except Exception as e:
        if dest.exists():
            dest.unlink()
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
            h = hashlib.sha256()
            with z.open(arc) as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != digest:
                raise ValueError(tr("Empreinte invalide pour {0} (archive corrompue)", arc))
        with tempfile.TemporaryDirectory() as td:
            z.extract("printos.db", td)
            c = sqlite3.connect(Path(td) / "printos.db")
            try:
                ok = c.execute("PRAGMA integrity_check").fetchone()[0]
                ver = c.execute("PRAGMA user_version").fetchone()[0]
            finally:
                c.close()
        if ok != "ok":
            raise ValueError(tr("Base de données corrompue : {0}", ok))
        if ver > len(db.MIGRATIONS):
            raise ValueError(tr("Sauvegarde créée par une version plus récente de PRINT OS"))
    return manifest


@autostart.serialized
def restore(path: Path) -> dict[str, Any]:
    from ..core.jobs import jobs
    if any(j.kind in ("send", "cloud-print") and j.status in ("queued", "running") for j in jobs.list()):
        raise ValueError(tr("Un transfert est en cours. Attendez sa fin avant de restaurer."))
    manifest = verify(path)
    safety = create_backup("before-restore")
    s = get_settings()
    from ..printers.monitor import monitor
    monitor.stop_all()
    with db.WRITE_LOCK:
        with tempfile.TemporaryDirectory(dir=s.data_dir) as td:
            with zipfile.ZipFile(path) as z:
                for arc in manifest["entries"]:
                    z.extract(arc, td)
            # Copy the snapshot into the live database with SQLite's online-backup API:
            # page-level, transactional and safe with the WAL and other open connections
            # (no file deletion, which Windows refuses while a handle is open).
            src = sqlite3.connect(Path(td) / "printos.db")
            dst = sqlite3.connect(s.db_path, timeout=30)
            try:
                # Strip permissions in the staged DB, before it can ever become live,
                # including when the process crashes halfway through a restore.
                src.execute("DELETE FROM settings WHERE key = 'autostart'")
                # Phone access belongs to this computer, not to the archive: an old backup must neither open
                # it nor show "off" while the listener runs.
                src.execute("DELETE FROM settings WHERE key = 'remote'")
                remote = db.get_setting("remote")
                if remote:
                    src.execute("INSERT INTO settings(key, value) VALUES ('remote', ?)", (json.dumps(remote),))
                src.commit()
                src.backup(dst)
            finally:
                src.close()
                dst.close()
            for d in DIRS + ("simulation", "timelapses"):
                src = Path(td) / d
                dst = s.data_dir / d
                if src.exists():
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.move(str(src), dst)
                elif d == "queue" and dst.exists():
                    shutil.rmtree(dst)  # queued files belong to the restored database only
    db.init_db()  # migrate older backups forward
    from ..core.i18n import reset_cache
    reset_cache()  # the restored data may hold another language setting
    from ..core.search import rebuild_all
    rebuild_all()
    from . import printqueue
    printqueue.recover()      # a launch under way when the backup was made is not under way any more
    monitor.start_all()
    db.audit("user", "backup.restore", {"from": path.name, "safety_backup": safety["name"]})
    return {"restored": path.name, "safety_backup": safety["name"], "schema_version": db.schema_version()}
