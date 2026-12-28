"""The Bridge on its own, for a computer without the application: set up by questions, started with the computer, and
followed while it runs in the background. With PRINTOS_TEST_BRIDGE=…/printos-bridge the packaged program is tested."""
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).parents[1]
PROGRAM = [os.environ["PRINTOS_TEST_BRIDGE"]] if os.environ.get("PRINTOS_TEST_BRIDGE") else [sys.executable, "-m", "printos.bridge"]


def eventually(check, what, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.2)
    raise AssertionError(f"did not happen in time: {what}")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A person's folders of their own, and the programs of the system played by a script that notes how it was called."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    folder = tmp_path / "bin"
    folder.mkdir()
    if sys.platform != "win32":
        for name in ("systemctl", "launchctl"):
            f = folder / name
            f.write_text(f'#!/bin/sh\necho "{name} $*" >> "{tmp_path}/calls"\n[ ! -e "{tmp_path}/refuses" ] || {{ echo "no session bus" >&2; exit 1; }}\n')
            f.chmod(0o755)
        monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return tmp_path


def calls(home):
    f = home / "calls"
    said = f.read_text().splitlines() if f.exists() else []
    f.unlink(missing_ok=True)
    return said


# ------------------------------------------------------------------ the questions

@pytest.fixture()
def talk(client, data_dir, monkeypatch, home):
    """Answers to the questions, in order; the test fails when one is left, or missing."""
    from printos.bridge import setup
    from printos.bridge.store import BridgeStore
    monkeypatch.delenv("PRINTOS_BRIDGE_CLOUD", raising=False)
    asked = []

    def cloud(url, json, **k):
        asked.append((url, json))
        good = json["code"] == "K7QXP-2M9TR"
        body = {"workspace": "Atelier", "organization": "Ada", "device_id": "d1"} if good else {"detail": "Code inconnu ou expiré"}
        return httpx.Response(200 if good else 404, json=body, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", cloud)
    found = [{"driver": "moonraker", "name": "neptune4", "connection": {"type": "moonraker", "base_url": "http://192.0.2.7:7125"}},
             {"driver": "bambu", "name": "P1S", "connection": {"type": "bambu", "host": "192.0.2.8", "serial": "01P00A"}},
             {"driver": "sdcp", "name": "Saturn", "connection": {"type": "sdcp", "host": "192.0.2.9"}}]

    def discover(*a):
        from printos.modules import registry
        have = {p["connection"].get("base_url") or p["connection"].get("host") for p in registry.printers.list(limit=50)}
        return {"found": [f | {"known": (f["connection"].get("base_url") or f["connection"].get("host")) in have} for f in found]}
    monkeypatch.setattr("printos.printers.discovery.discover_all", discover)
    monkeypatch.setattr(setup, "someone", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda q: "12345678")

    def run(*answers):
        left = list(answers)
        monkeypatch.setattr("builtins.input", lambda q="": (print(q), left.pop(0))[1])
        end = setup.guide(data_dir)
        assert left == [], "a question was not asked"
        return end
    run.asked, run.store, run.found = asked, BridgeStore, found
    return run


def test_from_nothing_to_a_followed_workshop(talk, capsys, data_dir):
    from printos.core.db import connect
    from printos.core.secrets import secrets_store
    from printos.modules import registry
    from printos.printers.adapters import secret_name
    # a wrong address, a wrong code, then the right ones; two printers; two permissions, one of them given up; not with the computer
    assert talk("cloud.example/page", "K7QXP-2M9TR", "cloud.example", "WRONG-CODE1", "", "K7QXP-2M9TR", "o",
                "o", "4", "1, 3 2", "", "", "r", "Bambu",
                "2 6", "o", "n", "", "n", "o") is True
    out = capsys.readouterr().out
    assert "Adresse du cloud invalide" in out and "Code inconnu ou expiré" in out and "« Atelier » de « Ada »" in out and "Empreinte de ce Bridge" in out
    assert "Des numéros de la liste" in out                            # 4 is not one of them
    store = talk.store()
    assert store.link["cloud"] == "https://cloud.example" and store.policy["machine_control"] is True and store.policy["cameras"] is False
    assert "Une machine peut alors chauffer et bouger" in out and "passent devant ces caméras" in out
    printers = registry.printers.list(limit=9, order="id ASC")
    assert [(p["name"], p["kind"], p["connection"]["type"]) for p in printers] == [("neptune4", "fdm", "moonraker"), ("Saturn", "resin", "sdcp"), ("Bambu", "fdm", "bambu")]
    assert secrets_store.get(secret_name(printers[2]["id"])) == "12345678" and "12345678" not in out + json.dumps(printers)
    with connect() as c:
        assert {"bridge.pair", "printer.create", "bridge.allow"} <= {r["action"] for r in c.execute("SELECT action FROM audit_log")}

    # again: what is set is kept, only what is asked changes
    talk.asked.clear()
    assert talk("o", "2", "", "n", "n") is False
    out = capsys.readouterr().out
    assert talk.asked == [] and "Imprimantes suivies : " in out and "Aucune nouvelle imprimante" in out and "[x] mettre en pause" in out
    assert talk.store().policy["machine_control"] is False


def test_saying_no_changes_nothing(talk):
    assert talk("cloud.example", "K7QXP-2M9TR", "n") is False
    assert talk("", "") is False
    assert talk.store().link is None and [u.rsplit("/", 1)[1] for u, _ in talk.asked] == ["check"]        # the code was not used


def test_every_permission_is_explained():
    from printos.bridge.protocol import DEFAULT_POLICY
    from printos.bridge.setup import PERMISSIONS
    assert set(PERMISSIONS) == set(DEFAULT_POLICY)


# ------------------------------------------------------------------ with the computer

ODD = 'Mes "outils" 100% $HOME é'


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="systemd")
def test_a_service_of_the_user(talk, home, capsys, data_dir):
    from printos.bridge import autostart
    from printos.bridge.__main__ import main
    talk("cloud.example", "K7QXP-2M9TR", "o", "n", "", "o")
    f = home / ".config" / "systemd" / "user" / "printos-bridge.service"
    assert calls(home) == ["systemctl --user daemon-reload", "systemctl --user enable printos-bridge.service", "systemctl --user restart printos-bridge.service"]
    assert shlex.split(autostart.registered()) == [sys.executable, "-m", "printos.bridge", "--data-dir", str(data_dir.resolve()), "run", "--background"]
    assert "loginctl enable-linger" in capsys.readouterr().out
    assert talk("n", "") is False                                      # already: not asked again
    # a folder with every sign that systemd reads in its own way
    f.write_text(autostart.unit_text(home / ODD), "utf-8")
    if shutil.which("systemd-analyze"):
        r = subprocess.run(["systemd-analyze", "--user", "--recursive-errors=no", "verify", str(f)], capture_output=True, text=True, env=os.environ | {"XDG_RUNTIME_DIR": str(home)})
        assert "printos-bridge" not in r.stderr, r.stderr
    line = autostart.registered()
    assert line.endswith('100%% $$HOME é" "run" "--background"') and '\\"outils\\"' in line
    assert main(["--data-dir", str(data_dir), "autostart", "off"]) == 0 and not f.exists()
    assert calls(home)[0] == "systemctl --user disable --now printos-bridge.service"
    assert main(["--data-dir", str(data_dir), "autostart", "off"]) == 0 and calls(home) == []
    assert main(["--data-dir", str(data_dir), "autostart", "status"]) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="an agent of macOS, or a service of systemd")
@pytest.mark.parametrize("system", ["darwin", "linux"])
def test_refused_by_the_system(home, monkeypatch, tmp_path, system):
    from printos.bridge import autostart
    monkeypatch.setattr("printos.bridge.autostart.sys.platform", system)
    (home / "refuses").touch()
    with pytest.raises(ValueError, match="no session bus"):
        autostart.turn_on(tmp_path)
    assert autostart.registered() is None                              # not registered by halves
    (home / "refuses").unlink()
    autostart.turn_on(tmp_path)
    before = autostart._file().read_bytes()
    (home / "refuses").touch()
    with pytest.raises(ValueError):
        autostart.turn_on(tmp_path / "other")
    assert autostart._file().read_bytes() == before


@pytest.mark.skipif(sys.platform == "win32", reason="an agent of macOS")
def test_an_agent_of_macos(home, monkeypatch, tmp_path):
    from printos.bridge import autostart
    monkeypatch.setattr("printos.bridge.autostart.sys.platform", "darwin")
    autostart.turn_on(tmp_path / ODD)
    f = home / "Library" / "LaunchAgents" / "app.printos.bridge.plist"
    d = plistlib.loads(f.read_bytes())
    assert d["ProgramArguments"][-3:] == [str(tmp_path / ODD), "run", "--background"] and d["RunAtLoad"] and d["KeepAlive"] == {"SuccessfulExit": False}
    assert [c.split()[:2] for c in calls(home)] == [["launchctl", "bootout"], ["launchctl", "bootstrap"]]
    assert autostart.needs_a_session() is False
    autostart.turn_off()
    assert not f.exists() and calls(home) == [f"launchctl bootout gui/{os.getuid()}/app.printos.bridge"]


def test_the_packaged_program_calls_itself(monkeypatch, tmp_path):
    from printos.bridge import autostart
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/Bridge/printos-bridge")
    assert autostart.command(tmp_path)[:2] == ["/opt/Bridge/printos-bridge", "--data-dir"] and autostart.program() == "printos-bridge"
    assert "WorkingDirectory" not in autostart.unit_text(tmp_path)


def test_the_keyring_opens_after_the_bridge(data_dir, monkeypatch, client):
    """Started with the computer: the key of the association is in a keyring that opens a moment later."""
    import base64

    from printos.bridge import __main__ as bridge
    from printos.bridge.pairing import PairingError, private_key
    from printos.bridge.store import KEY_SECRET
    from printos.core import secrets
    key = base64.b64encode(b"k" * 32).decode()
    open_now = []
    monkeypatch.setattr(secrets, "_keyring_usable", lambda: bool(open_now))
    monkeypatch.setitem(sys.modules, "keyring", type("Keyring", (), {"get_password": staticmethod(lambda service, name: key if name == KEY_SECRET else None)}))
    secrets.secrets_store.look_again()
    waited = []
    monkeypatch.setattr(bridge, "time", type("Time", (), {"sleep": staticmethod(lambda s: (waited.append(s), len(waited) == 3 and open_now.append(1)))}))
    with pytest.raises(PairingError):
        private_key()
    bridge._await_keyring()
    assert len(waited) == 3 and private_key().private_bytes_raw() == b"k" * 32
    secrets.secrets_store.look_again()


# ------------------------------------------------------------------ in the background, a real process

@pytest.fixture()
def alone(tmp_path):
    folder = tmp_path / "Mon Bridge"
    env = os.environ | {"PRINTOS_LANG": "fr", "PRINTOS_DISABLE_KEYRING": "1", "HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / ".config")}

    def cli(*args, code=0):
        r = subprocess.run([*PROGRAM, "--data-dir", str(folder), *args], cwd=BACKEND, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
        out = r.stdout + r.stderr
        try:
            text = out.decode()
        except UnicodeDecodeError:
            text = out.decode("cp1252", "replace")                     # the packaged program, on Windows, in a pipe
        assert r.returncode == code, text
        return text
    cli.folder, cli.env = folder, env
    cli.log = lambda: (folder / "logs" / "bridge.log").read_text("utf-8") if (folder / "logs" / "bridge.log").exists() else ""
    yield cli
    cli("stop")


def running(alone):
    """What it says of itself once it runs: a moment after the first line of its file."""
    said = []
    eventually(lambda: said.append(alone("status", code=1)) or "Tourne en ce moment : oui" in said[-1], "it runs")
    return said[-1]


def test_in_the_background(alone):
    from tests.cloud.fake_moonraker import FakeMoonraker
    printer = FakeMoonraker(seconds=3600)
    assert "Non associé" in alone("status", code=1)
    assert "usage" in alone(code=2)                                    # no question without anyone to answer
    start = lambda: subprocess.Popen([*PROGRAM, "--data-dir", str(alone.folder), "run", "--background"], cwd=BACKEND, env=alone.env,  # noqa: E731
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p = start()
    eventually(lambda: "PRINT OS Bridge" in alone.log(), "it says in its file that it started")
    assert "Démarre avec cet ordinateur : non" in running(alone)
    # a printer added by another command is followed without starting it again
    alone("printers", "add", "--name", "Neptune 4", "--kind", "fdm", "--type", "moonraker", "--set", f"base_url={printer.url}")
    import sqlite3

    def seen():
        with sqlite3.connect(alone.folder / "printos.db") as c:
            return c.execute("SELECT count(*) FROM printers WHERE detected IS NOT NULL AND detected NOT IN ('', '{}')").fetchone()[0]
    eventually(seen, "printer followed")
    assert alone("run", code=3)                                        # one per folder
    assert "arrêté" in alone("stop") and p.wait(20) == 0
    assert "Tourne en ce moment : non" in alone("status", code=1)
    p = start()                                                        # what stopped the first one does not stop the next
    eventually(lambda: alone.log().count("PRINT OS Bridge") == 2, "started again")
    running(alone)
    time.sleep(2)
    assert p.poll() is None and "Tourne en ce moment : oui" in alone("status", code=1)
    alone("stop")
    assert p.wait(20) == 0
    printer.close()


def test_a_changed_printer_is_said_once(client):
    from printos.bridge.store import BridgeStore
    here, elsewhere = BridgeStore(), BridgeStore()
    elsewhere.printer_changed(3)
    elsewhere.printer_changed(12)
    elsewhere.printer_changed(3)
    assert sorted(here.changed_printers()) == [3, 12] and here.changed_printers() == []


@pytest.mark.skipif(sys.platform != "win32" or "PRINTOS_TEST_BRIDGE" not in os.environ, reason="the packaged program, on Windows")
def test_with_windows(alone):
    try:
        said = alone("autostart", "on")
        assert "démarrera avec cet ordinateur" in said
        assert "--background" in alone("autostart", "status")
        eventually(lambda: "PRINT OS Bridge" in alone.log(), "started at once, in the background")
        running(alone)
    finally:
        alone("autostart", "off")
    alone("autostart", "status", code=1)
    assert "Tourne en ce moment : non" in alone("status", code=1)
