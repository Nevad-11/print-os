"""Asks whoever installs the server for what only they know, and writes it in `.env` and `operator.toml`, on that server.

    docker compose -f deploy/cloud/setup.yaml run --rm ask

Only what is still blank is asked, and an empty answer leaves it for later: it can be run as often as needed. Passwords are typed
unseen and appear nowhere else. In French, like the site and its legal texts.
"""
from __future__ import annotations

import getpass
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Callable

from .site import BLANKS, PROFESSIONAL, read_operator

ENV = (  # name, question, hidden
    ("PRINTOS_CLOUD_SMTP_HOST", "Serveur d'envoi des e-mails (SMTP), par exemple smtp.tem.scaleway.com", False),
    ("PRINTOS_CLOUD_SMTP_USER", "Identifiant SMTP", False),
    ("PRINTOS_CLOUD_SMTP_PASSWORD", "Mot de passe SMTP", True),
    ("PRINTOS_CLOUD_MAIL_FROM", "Adresse qui envoie les e-mails, par exemple service@votre-domaine.fr", False),
    ("PRINTOS_CLOUD_OPERATOR_EMAIL", "Adresse à prévenir en cas de problème du serveur", False),
    ("RESTIC_REPOSITORY", "Emplacement des sauvegardes, par exemple s3:https://s3.fr-par.scw.cloud/nom-du-seau", False),
    ("BACKUP_ACCESS_KEY_ID", "Identifiant de la clé des sauvegardes", False),
    ("BACKUP_SECRET_ACCESS_KEY", "Secret de la clé des sauvegardes", True),
)
OPERATOR = {
    "nom": "Nom de la personne ou de l'entreprise qui répond du service (public)",
    "directeur": "Nom de la personne responsable de la publication (public)",
    "email": "Adresse de contact (publique)",
    "forme": "Forme de l'entreprise, par exemple « EURL au capital de 100 € »",
    "adresse": "Adresse de l'entreprise",
    "telephone": "Téléphone de l'entreprise",
    "siren": "SIREN",
    "tribunal": "Ville du tribunal compétent entre professionnels",
    "hebergeur": "Hébergeur du serveur",
    "hebergeur_adresse": "Adresse de l'hébergeur",
    "hebergeur_telephone": "Téléphone de l'hébergeur",
    "hebergeur_pays": "Pays du serveur",
    "sauvegardes": "Entreprise qui garde les sauvegardes",
    "sauvegardes_pays": "Pays des sauvegardes",
    "courrier": "Entreprise qui envoie les e-mails",
    "courrier_pays": "Pays de l'envoi des e-mails",
}


def quoted(value: str) -> str:
    """A value of `.env` as Docker Compose reads it: nothing in it is replaced, a password may hold anything."""
    if re.fullmatch(r"[\w@%+:,./=-]*", value, re.A):
        return value
    if "'" not in value:
        return f"'{value}'"
    return '"' + re.sub(r'(["\\$])', r"\\\1", value) + '"'


def _replace(path: Path, text: str) -> None:
    """Whole or not at all, still readable by the same people only."""
    was = path.stat()
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.chmod(new, was.st_mode & 0o777)
    if hasattr(os, "chown") and os.geteuid() == 0:
        os.chown(new, was.st_uid, was.st_gid)
    new.replace(path)


def blank(env: str) -> list[str]:
    """The settings of ENV with no value yet, their line commented out or not."""
    given = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", env, re.M))
    return [name for name, _, _ in ENV if not given.get(name, "").strip().strip("'\"")]


def set_env(env: str, name: str, value: str) -> str:
    line = f"{name}={quoted(value)}"
    env, n = re.subn(rf"^#?{name}=.*$", lambda _: line, env, count=1, flags=re.M)
    return env if n else env.rstrip("\n") + f"\n{line}\n"


def set_toml(text: str, part: str, name: str, value: str) -> str:
    """`value` is already in the notation of TOML. The comments of the file stay."""
    head, found, rest = text.partition(f"[{part}]\n")
    if not found:
        return text.rstrip("\n") + f"\n\n[{part}]\n{name} = {value}\n"
    body, sep, tail = rest.partition("\n[")
    body, n = re.subn(rf'^#?{name} *= *("(?:[^"\\]|\\.)*"|[^\s#]*)', lambda _: f"{name} = {value}", body, count=1, flags=re.M)
    return head + found + (body if n else f"{name} = {value}\n{body}") + sep + tail


def run(folder: Path, read: Callable[[str], str] = input, read_hidden: Callable[[str], str] = getpass.getpass, say: Callable[[str], None] = print) -> int:
    env_file, operator_file = folder / ".env", folder / "operator.toml"
    if not env_file.exists():
        say("deploy/cloud/.env n'existe pas encore : lancez d'abord install.sh.")
        return 2

    def ask(question: str, hidden: bool = False) -> str:
        while True:
            v = (read_hidden if hidden else read)(f"{question} : ").strip()
            if v.isprintable():
                return v
            say("Cette réponse contient un caractère invisible. Recommencez.")
    say("Une réponse vide laisse la question pour plus tard.\n")
    env = env_file.read_text(encoding="utf-8")
    left = 0
    for name, question, hidden in ENV:
        if name in blank(env):
            if v := ask(question, hidden):
                env = set_env(env, name, v)
                _replace(env_file, env)                                  # kept at once: the next answer may never come
            else:
                left += 1
    if operator_file.exists():
        say("\nPour le site public et ses textes légaux :\n")
        given = read_operator(operator_file)
        places = BLANKS | (PROFESSIONAL if given.get("editeur", {}).get("professionnel") else {})
        for key, (part, name) in places.items():
            if not given.get(part, {}).get(name):
                if v := ask(OPERATOR[key]):
                    _replace(operator_file, set_toml(operator_file.read_text(encoding="utf-8"), part, name, json.dumps(v, ensure_ascii=False)))
                else:
                    left += 1
        if not given.get("textes", {}).get("relus"):
            say("\nLes quatre textes légaux sont dans docs/legal. Ils engagent la personne nommée ci-dessus.")
            if ask("Cette personne les a-t-elle lus et acceptés ? (oui/non)").lower() in ("oui", "o"):
                text = set_toml(operator_file.read_text(encoding="utf-8"), "textes", "relus", "true")
                _replace(operator_file, set_toml(text, "textes", "date", date.today().isoformat()))
            else:
                left += 1
    say("\nTout est rempli." if not left else f"\nIl reste {left} réponse(s) à donner : relancez cette commande quand vous les aurez.")
    return 0
