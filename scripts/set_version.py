"""Set the PRINT OS version everywhere it is written, and print the CHANGELOG notes for it.

    python scripts/set_version.py 1.3.0                 # update the files of this checkout
    python scripts/set_version.py 1.3.0 --root ../old   # update another checkout (release of an older tag)
    python scripts/set_version.py 1.3.0 --notes         # print this version's section of CHANGELOG.md
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent   # the CHANGELOG is read from the script's own checkout
ROOT = HERE
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def notes(version: str) -> str:
    text = (HERE / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(version)}\b.*?$(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else f"Version {version}."


def set_version(version: str) -> list[str]:
    """Rewrites only the version line of each file (formatting kept)."""
    json_version = r'(?m)^(  "version": )"[^"]+"'
    targets = (
        ("package.json", json_version, rf'\g<1>"{version}"'),
        ("frontend/package.json", json_version, rf'\g<1>"{version}"'),
        ("src-tauri/tauri.conf.json", json_version, rf'\g<1>"{version}"'),
        ("src-tauri/Cargo.toml", r'(?m)^version = "[^"]+"', f'version = "{version}"'),
        ("backend/printos/core/config.py", r'(?m)^APP_VERSION = "[^"]+"', f'APP_VERSION = "{version}"'),
        ("src-tauri/Cargo.lock", r'(?m)^(name = "print-os"\nversion = )"[^"]+"', rf'\g<1>"{version}"'),
    )
    changed = []
    for rel, rx, repl in targets:
        p = ROOT / rel
        text, n = re.subn(rx, repl, p.read_text(encoding="utf-8"), count=1)
        if n != 1:
            raise SystemExit(f"version introuvable dans {rel}")
        p.write_text(text, encoding="utf-8")
        changed.append(rel)
    for rel in ("package.json", "frontend/package.json", "src-tauri/tauri.conf.json"):
        if json.loads((ROOT / rel).read_text(encoding="utf-8"))["version"] != version:
            raise SystemExit(f"échec de la mise à jour de {rel}")
    return changed


if __name__ == "__main__":
    if len(sys.argv) < 2 or not SEMVER.match(sys.argv[1].lstrip("v")):
        raise SystemExit(__doc__)
    v = sys.argv[1].lstrip("v")
    if "--root" in sys.argv:
        ROOT = Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
    if "--notes" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        print(notes(v))
    else:
        print("\n".join(set_version(v)))
