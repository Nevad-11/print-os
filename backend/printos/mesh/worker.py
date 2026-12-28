"""Analysis or repair of one file in a process of its own, with a limit on its memory and its time.

A server uses it (printos_cloud/compute.py): the files come from people, a damaged or enormous one must not take the
service with it. `python -m printos.mesh.worker` reads one request on its input and writes lines of JSON:
{"p": 0.4, "m": "…"} as it goes, then {"result": …} or {"error": "…"}.
"""
from __future__ import annotations

import json
import sys
import traceback
from typing import Any


def limit(memory_mb: int, seconds: int) -> None:
    try:
        import resource
    except ImportError:                    # Windows
        return
    for what, most in ((resource.RLIMIT_AS, memory_mb << 20), (resource.RLIMIT_CPU, seconds), (resource.RLIMIT_FSIZE, 1 << 30), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(what, (most, most))


def main() -> int:
    r = json.load(sys.stdin)
    limit(r["memory_mb"], r["seconds"])
    from ..core import tenancy
    from ..core.i18n import tr

    def say(line: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(line) + "\n")
        sys.stdout.flush()

    def progress(p: float, m: str = "") -> None:
        say({"p": p, "m": m})

    with tenancy.use_language(r["lang"]):
        try:
            if r["do"] == "analyze":
                from .analysis import analyze
                result = analyze(r["path"], min_wall_mm=r["min_wall_mm"], progress=progress)
            else:
                from .repair import RepairOptions, repair_file
                result = repair_file(r["path"], r["out"], RepairOptions.model_validate(r["options"]), progress)
            say({"result": result})
        except MemoryError:
            say({"error": tr("Ce modèle demande trop de mémoire pour être traité ici : simplifiez-le ou découpez-le.")})
        except ValueError as e:            # written for the person
            say({"error": str(e)})
        except Exception:  # noqa: BLE001
            say({"error": tr("Le traitement de ce modèle a échoué."), "trace": traceback.format_exc()[-3000:]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
