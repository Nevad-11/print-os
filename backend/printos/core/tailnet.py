"""Phone access from anywhere, through the user's private Tailscale network.

PRINT OS ships a small helper, printos-tailnet (Go, tailscale.com/tsnet, see tailnet/main.go), that joins the
user's tailnet as its own device: nothing to install on the computer, no driver, no administrator rights. It
forwards what reaches it to the phone listener (core/remote.py), so the phone access key is still required.
Only the user's devices signed in to the same Tailscale account can reach it; there is no public address.

The helper's identity (Tailscale state) lives in <data dir>/tailscale; signing out deletes it.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger("printos.tailnet")

EXE = "printos-tailnet.exe" if sys.platform == "win32" else "printos-tailnet"
HOSTNAME = "printos"


def helper_path() -> Path | None:
    """The bundled helper: next to the frozen engine, or tailnet/ in a source checkout (PRINTOS_TAILNET_BIN overrides)."""
    env = os.environ.get("PRINTOS_TAILNET_BIN")
    if env:
        return Path(env) if Path(env).exists() else None
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / EXE)
    candidates.append(Path(__file__).resolve().parents[3] / "tailnet" / EXE)
    return next((c for c in candidates if c.exists()), None)


def state_dir() -> Path:
    from .config import get_settings
    return Path(get_settings().data_dir) / "tailscale"


class Tailnet:
    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {}
        self.target_port: int | None = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, target_port: int) -> None:
        """Starts the helper (or restarts it for another port). Idempotent."""
        with self._lock:
            if self.running and self.target_port == target_port:
                return
            self._stop_locked()
            exe = helper_path()
            if exe is None:
                self._state = {"state": "Unavailable"}
                return
            d = state_dir()
            d.mkdir(parents=True, exist_ok=True)
            from ..camera.ffmpeg import popen_kwargs
            cmd = [sys.executable, str(exe)] if exe.suffix == ".py" else [str(exe)]   # .py: test stand-in
            try:
                self._proc = subprocess.Popen(
                    [*cmd, "-dir", str(d), "-hostname", HOSTNAME, "-target", f"127.0.0.1:{target_port}"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", bufsize=1, **popen_kwargs())
            except OSError as e:
                self._state = {"state": "Error", "error": str(e)}
                return
            self.target_port = target_port
            self._state = {"state": "Starting"}
            proc = self._proc
            threading.Thread(target=self._read, args=(proc,), name="tailnet-out", daemon=True).start()
            threading.Thread(target=self._drain, args=(proc,), name="tailnet-err", daemon=True).start()

    def _read(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                st = json.loads(line)
            except ValueError:
                continue
            if proc is self._proc and isinstance(st, dict):
                if st.get("state") != self._state.get("state"):
                    log.info("Tailscale: %s", st.get("state"))
                self._state = st
        code = proc.wait()
        if proc is self._proc and self._state.get("state") not in ("LoggedOut",):
            self._state = {"state": "Stopped", "error": self._state.get("error") or (f"exit {code}" if code else None)}

    @staticmethod
    def _drain(proc: subprocess.Popen[str]) -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            log.debug("tailnet: %s", line.rstrip())

    def _stop_locked(self) -> None:
        p, self._proc = self._proc, None
        if p is None:
            return
        try:   # end of input: the helper closes its Tailscale connection and exits
            if p.stdin:
                p.stdin.close()
            p.wait(timeout=8)
        except Exception:  # noqa: BLE001
            p.kill()
        self.target_port = None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()
            self._state = {}

    def logout(self) -> None:
        """Signs this computer out of Tailscale and forgets its identity (a new sign-in is needed next time)."""
        with self._lock:
            p = self._proc
            if p is not None and p.poll() is None and p.stdin:
                try:
                    p.stdin.write("logout\n")
                    p.stdin.flush()
                    p.wait(timeout=20)
                except Exception:  # noqa: BLE001
                    pass
            self._stop_locked()
            self._state = {}
            shutil.rmtree(state_dir(), ignore_errors=True)

    def status(self) -> dict[str, Any]:
        st = dict(self._state)
        st.setdefault("state", "Off")
        st["available"] = helper_path() is not None
        st["running"] = self.running
        return st


tailnet = Tailnet()
