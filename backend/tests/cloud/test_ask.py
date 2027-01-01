"""What is asked on the server (ask.py), and what it does of the answers."""
import os
import stat
import tomllib
from pathlib import Path

import pytest

from printos_cloud import setup
from printos_cloud.ask import ENV, OPERATOR, quoted, run, set_toml
from printos_cloud.site import BLANKS, PROFESSIONAL, Site

from .test_setup import DEPLOY, accepted
from .test_site import settings

DRAWN = ("OWNER_PASSWORD", "PRINTOS_CLOUD_SECRET_KEY")


@pytest.fixture
def folder(tmp_path):
    for name in (".env.example", "operator.example.toml"):
        (tmp_path / name).write_bytes((DEPLOY / name).read_bytes())
    setup.write(tmp_path, "app.example.org", "example.org")
    return tmp_path


def read(folder: Path) -> dict[str, str]:
    return dict(x.split("=", 1) for x in (folder / ".env").read_text(encoding="utf-8").splitlines() if x and not x.startswith("#"))


def answers(given: dict[str, str]):
    asked: list[str] = []
    questions = {q: name for name, q, _ in ENV} | {q: k for k, q in OPERATOR.items()}

    def reply(q: str) -> str:
        name = questions.get(q.removesuffix(" : "), "relus")
        asked.append(name)
        return given.get(name, "")
    return asked, reply


def test_all_is_asked_once(folder):
    before = read(folder)
    given = {name: f"{name.lower()}@example.org" for name, _, _ in ENV} | {k: f'« {k} » "x" \\ é' for k in OPERATOR} | {"relus": "Oui", "email": "contact@example.org"}
    asked, reply = answers(given)
    said: list[str] = []
    assert run(folder, reply, reply, said.append) == 0 and "Tout est rempli" in said[-1]
    assert asked == [n for n, _, _ in ENV] + list(BLANKS) + ["relus"]                     # not those of a company: there is none
    env = read(folder)
    assert all(env[k] == before[k] for k in DRAWN) and {k: env[k] for k, _, _ in ENV} == {k: given[k] for k, _, _ in ENV}
    assert accepted(env).smtp_password == given["PRINTOS_CLOUD_SMTP_PASSWORD"]
    o = tomllib.loads((folder / "operator.toml").read_text(encoding="utf-8"))
    assert o["editeur"]["nom"] == given["nom"] and o["textes"]["relus"] is True and "# adresse de contact" in (folder / "operator.toml").read_text(encoding="utf-8")
    Site(settings(), o, "https://example.org")                                            # nothing missing
    if os.name != "nt":
        assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600 and not list(folder.glob("*.new"))
    asked.clear()
    assert run(folder, reply, reply, said.append) == 0 and not asked


def test_an_answer_can_wait(folder):
    asked, reply = answers({"PRINTOS_CLOUD_SMTP_HOST": "smtp.example.org", "relus": "non"})
    said: list[str] = []
    run(folder, reply, reply, said.append)
    assert "Il reste" in said[-1] and read(folder)["PRINTOS_CLOUD_SMTP_HOST"] == "smtp.example.org"
    assert tomllib.loads((folder / "operator.toml").read_text(encoding="utf-8"))["textes"]["relus"] is False
    asked.clear()
    run(folder, reply, reply, said.append)
    assert "PRINTOS_CLOUD_SMTP_HOST" not in asked and "nom" in asked


def test_those_of_a_company(folder):
    o = folder / "operator.toml"
    o.write_text(o.read_text(encoding="utf-8").replace("professionnel = false", "professionnel = true"), encoding="utf-8")
    asked, reply = answers({})
    run(folder, reply, reply, lambda _: None)
    assert set(PROFESSIONAL) <= set(asked) and set(OPERATOR) == set(BLANKS) | set(PROFESSIONAL)


def test_nothing_without_settings(tmp_path):
    assert run(tmp_path, input, input, lambda _: None) == 2


def test_the_site_has_a_name_of_its_own(tmp_path):
    (tmp_path / ".env.example").write_bytes((DEPLOY / ".env.example").read_bytes())
    for domain, site in (("example.org", "example.org"), (None, "example.org"), ("app.example.org", "not a name")):
        with pytest.raises(ValueError):
            setup.write(tmp_path, domain, site)
    assert not (tmp_path / ".env").exists()


def test_its_addresses_are_given_to_the_service(folder):
    env = read(folder)
    assert env["SITE_DOMAIN"] == "example.org" and all((DEPLOY / f).is_file() for f in env["COMPOSE_FILE"].split(":"))
    from printos_cloud.site import TEXTS
    assert {"conditions", "confidentialite"} <= {n for n, _ in TEXTS} and env["PRINTOS_CLOUD_TERMS_URL"] == "https://example.org/conditions"


def test_notations():
    assert quoted("smtp.example.org:587") == "smtp.example.org:587" and quoted("a b$c") == "'a b$c'" and quoted("it's $x \"\\") == '"it\'s \\$x \\"\\\\"'
    assert set_toml("[a]\nx = \"\"  # why\n\n[b]\nx = 1\n", "b", "x", "2") == "[a]\nx = \"\"  # why\n\n[b]\nx = 2\n"
    assert set_toml("[a]\nx = 1\n", "a", "y", "2") == "[a]\ny = 2\nx = 1\n" and set_toml("[a]\n", "c", "y", "2") == "[a]\n\n[c]\ny = 2\n"
