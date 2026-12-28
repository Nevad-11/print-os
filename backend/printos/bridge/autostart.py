"""Starting the Bridge with this computer: for its user, without administrator rights, with what the system offers for it.

Windows: a value under HKCU…\\Run. macOS: a LaunchAgent. Linux: a systemd user service. Only the Bridge itself is
registered there, with its own folder; nothing that comes from the cloud reaches this module."""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from ..core.i18n import tr

NAME, LABEL, UNIT = "PRINT OS Bridge", "app.printos.bridge", "printos-bridge.service"
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_ENGINE = Path(__file__).resolve().parents[2]          # what `python -m printos.bridge` needs as its folder


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def program() -> str:
    """What to type to call it."""
    return "printos-bridge" if packaged() else "python -m printos.bridge"


def command(folder: Path) -> list[str]:
    return [sys.executable, *([] if packaged() else ["-m", "printos.bridge"]), "--data-dir", str(folder.resolve()), "run", "--background"]


def _systemd_word(x: str) -> str:
    return '"' + x.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def unit_text(folder: Path) -> str:
    where = "" if packaged() else f"WorkingDirectory={str(_ENGINE).replace('%', '%%')}\n"
    return (f"[Unit]\nDescription={NAME}\n\n[Service]\nExecStart={' '.join(_systemd_word(x) for x in command(folder))}\n{where}"
            "Restart=on-failure\nRestartSec=30\n\n[Install]\nWantedBy=default.target\n")


def agent(folder: Path) -> bytes:
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": command(folder), "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
                           "ThrottleInterval": 30, "ProcessType": "Background"} | ({} if packaged() else {"WorkingDirectory": str(_ENGINE)}))


def _file() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / UNIT


def _system(*args: str, must: bool = True) -> None:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        why = "" if r.returncode == 0 else (r.stderr or r.stdout).strip() or str(r.returncode)
    except (OSError, subprocess.TimeoutExpired) as e:
        why = str(e)
    if why and must:
        raise ValueError(tr("Le système refuse de démarrer le Bridge avec l'ordinateur : {0}", why[:300]))


def registered() -> str | None:
    """What the system starts, as it is written there. None: nothing."""
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
                return str(winreg.QueryValueEx(k, NAME)[0])
        except FileNotFoundError:
            return None
    try:
        if sys.platform == "darwin":
            return subprocess.list2cmdline(plistlib.loads(_file().read_bytes())["ProgramArguments"])
        return next(x.partition("=")[2] for x in _file().read_text("utf-8").splitlines() if x.startswith("ExecStart="))
    except FileNotFoundError:
        return None


def turn_on(folder: Path) -> None:
    """Registered, and started now."""
    if sys.platform == "win32":
        import winreg
        if not packaged():
            raise ValueError(tr("Sous Windows, seul le programme printos-bridge.exe peut démarrer avec l'ordinateur."))
        line = subprocess.list2cmdline(command(folder))
        if len(line) > 260:                                        # Windows ignores a longer one without a word
            raise ValueError(tr("Le dossier du Bridge a un chemin trop long pour Windows : placez-le plus près de la racine du disque."))
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, line)
        subprocess.Popen(command(folder), creationflags=0x00000008 | 0x00000200, close_fds=True,       # DETACHED_PROCESS, new group: outlives this window
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    f = _file()
    before = f.read_bytes() if f.exists() else None
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "darwin":
            _system("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}", must=False)
            f.write_bytes(agent(folder))
            _system("launchctl", "bootstrap", f"gui/{os.getuid()}", str(f))
        else:
            f.write_text(unit_text(folder), "utf-8")
            _system("systemctl", "--user", "daemon-reload")
            _system("systemctl", "--user", "enable", UNIT)
            _system("systemctl", "--user", "restart", UNIT)
    except ValueError:                                             # refused: nothing half done is left behind
        if before is None:
            f.unlink(missing_ok=True)
        else:
            f.write_bytes(before)
        raise


def turn_off() -> None:
    """No longer registered, and the one that the system started is stopped (on Windows by __main__, which knows it)."""
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, NAME)
        except FileNotFoundError:
            pass
        return
    f = _file()
    if not f.exists():
        return
    if sys.platform == "darwin":
        _system("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}", must=False)
        f.unlink()
    else:
        _system("systemctl", "--user", "disable", "--now", UNIT)
        f.unlink()
        _system("systemctl", "--user", "daemon-reload", must=False)


def needs_a_session() -> bool:
    """Linux: a user service waits for its user to sign in, unless the system was told otherwise."""
    if not sys.platform.startswith("linux"):
        return False
    import getpass
    return not Path("/var/lib/systemd/linger", getpass.getuser()).exists()
