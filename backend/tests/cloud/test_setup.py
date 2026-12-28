"""First settings of a server (setup.py): complete, different each time, and never over those of a server already there."""
import os
import re
import stat
from pathlib import Path

import pytest

from printos_cloud.__main__ import main
from printos_cloud.config import PREFIX, CloudSettings
from printos_cloud.setup import TO_FILL, fill
from printos_cloud.vault import read_keys

DEPLOY = Path(__file__).parents[3] / "deploy" / "cloud"
DRAWN = ("POSTGRES_PASSWORD", "OWNER_PASSWORD", "SERVICE_PASSWORD", "RESTIC_PASSWORD", "PRINTOS_CLOUD_SECRET_KEY", "PRINTOS_CLOUD_PUSH_KEY")


@pytest.fixture
def folder(tmp_path):
    (tmp_path / ".env.example").write_bytes((DEPLOY / ".env.example").read_bytes())
    return tmp_path


def read(folder: Path) -> dict[str, str]:
    lines = [x.split("=", 1) for x in (folder / ".env").read_text(encoding="utf-8").splitlines() if x and not x.startswith("#")]
    assert len({k for k, _ in lines}) == len(lines)           # each one once
    return {k: v for k, v in lines}


def accepted(env: dict[str, str]) -> CloudSettings:
    known = {k[len(PREFIX):].lower(): v for k, v in env.items() if k.startswith(PREFIX) and v}
    return CloudSettings(**(known | {"database_url": "postgresql://x@db/x"}))


def test_for_this_computer(folder, capsys):
    assert main(["setup", str(folder)]) == 0
    env = read(folder)
    assert all(len(env[k]) >= 40 and env[k] not in capsys.readouterr().out for k in DRAWN)
    s = accepted(env)
    assert s.env == "development" and s.public_url == "http://127.0.0.1:8790" and read_keys(s.secret_key) and "COMPOSE_FILE" not in env
    if os.name != "nt":
        assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600


def test_never_over_an_existing_one(folder, capsys):
    (folder / ".env").write_text("OWNER_PASSWORD=of a database in use\n")
    assert main(["setup", str(folder)]) == 1 and "nothing was changed" in capsys.readouterr().out
    assert (folder / ".env").read_text() == "OWNER_PASSWORD=of a database in use\n"


def test_two_servers_share_nothing(folder, tmp_path_factory):
    other = tmp_path_factory.mktemp("other")
    (other / ".env.example").write_bytes((folder / ".env.example").read_bytes())
    assert main(["setup", str(folder)]) == main(["setup", str(other)]) == 0
    a, b = read(folder), read(other)
    assert not any(a[k] == b[k] for k in DRAWN) and len({a[k] for k in DRAWN}) == len(DRAWN)


def test_for_a_server(folder, capsys):
    assert main(["setup", str(folder), "--domain", " App.Example.org "]) == 0
    said, env = capsys.readouterr().out, read(folder)
    assert all(k in said and env[k] == "" for k in TO_FILL)
    assert env["COMPOSE_FILE"] == "compose.yaml:production.yaml" and env["DOMAIN"] == "app.example.org" and all((DEPLOY / f).is_file() for f in env["COMPOSE_FILE"].split(":"))
    with pytest.raises(ValueError, match="MAILER"):           # it does not start before the e-mail is filled in
        accepted(env)
    s = accepted(env | dict(zip(TO_FILL, ("smtp.example.org", "u", "p", "printos@example.org"))))
    assert s.env == "production" and s.public_url == "https://app.example.org" and s.signup == "invite" and s.secure


@pytest.mark.parametrize("name", ["", "localhost", "https://app.example.org", "app.example.org/x", "app.example.org\nPOSTGRES_PASSWORD=x", "a b.org", "-a.org", "10.0.0.1"])
def test_not_a_name(folder, name):
    assert main(["setup", str(folder), f"--domain={name}"]) == 2 and not (folder / ".env").exists()


def test_what_the_template_does_not_know_is_kept():
    assert fill("A=\n#B=1\n# B=2 is text\nC=3\n", {"A": "x", "B": "y", "D": "z"}) == "A=x\nB=y\n# B=2 is text\nC=3\n\nD=z\n"


def test_every_setting_reaches_the_service():
    """A setting of the template that compose.yaml does not hand over would be filled in for nothing."""
    template = (DEPLOY / ".env.example").read_text(encoding="utf-8").split("# --- without docker compose")[0]
    given = (DEPLOY / "compose.yaml").read_text(encoding="utf-8")
    assert not [k for k in re.findall(r"^#? ?([A-Z][A-Z0-9_]+)=", template, re.M) if k not in given]
