"""Looks at a server as its visitors do, before it is opened to them: addresses, certificate, pages, e-mails, backup, settings.

    deploy/cloud/check.sh [--mail ADDRESS]

Reads only, except the message sent to the address given. Status 1 if something would stop people. In French, for the operator.
"""
from __future__ import annotations

import secrets
import shutil
import smtplib
import socket
import ssl
import struct
import time
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from printos.core.config import APP_VERSION

from .config import CloudSettings
from .mailer import Mailer

GOOD, LOOK, BAD = "bon", "à voir", "PROBLÈME"


def resolvers(file: Path = Path("/etc/resolv.conf")) -> list[str]:
    try:
        return [x.split()[1] for x in file.read_text().splitlines() if x.startswith("nameserver ") and ":" not in x]
    except OSError:
        return []


def _skip_name(data: bytes, at: int) -> int:
    while data[at]:
        if data[at] >= 0xC0:
            return at + 2
        at += 1 + data[at]
    return at + 1


def txt(name: str, server: str, port: int = 53) -> list[str]:
    """The TXT records of a name: what proves who may send e-mails for it. Few lines rather than one more dependency."""
    number = secrets.token_bytes(2)
    question = b"".join(bytes([len(x)]) + x for x in name.encode("idna").split(b".")) + b"\0" + struct.pack(">HH", 16, 1)
    room = b"\0" + struct.pack(">HHIH", 41, 4096, 0, 0)                   # EDNS: a longer answer may come in one piece
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.connect((server, port))
        s.send(number + struct.pack(">HHHHH", 0x0100, 1, 0, 0, 1) + question + room)
        data = s.recv(4096)
    if data[:2] != number:
        raise OSError("not the answer to this question")
    asked, answers = struct.unpack(">HH", data[4:8])
    at = 12
    for _ in range(asked):
        at = _skip_name(data, at) + 4
    out = []
    for _ in range(answers):
        at = _skip_name(data, at)
        kind, _, _, size = struct.unpack(">HHIH", data[at:at + 10])
        at += 10
        if kind == 16:
            part, text, end = at, b"", at + size
            while part < end:
                text += data[part + 1:part + 1 + data[part]]
                part += 1 + data[part]
            out.append(text.decode("utf-8", "replace"))
        at += size
    return out


class Check:
    def __init__(self, s: CloudSettings, site: str = "", verify: ssl.SSLContext | bool = True) -> None:
        self.s, self.site, self.verify = s, site.rstrip("/"), verify
        self.found: list[tuple[str, str]] = []

    def say(self, how: str, text: str) -> None:
        self.found.append((how, text))
        print(f"[{how:^8}] {text}", flush=True)

    def _get(self, url: str) -> httpx.Response | None:
        try:
            return httpx.get(url, timeout=15, verify=self.verify)
        except (httpx.HTTPError, ssl.SSLError, OSError) as e:
            self.say(BAD, f"{url} ne répond pas ({e or type(e).__name__})")
            return None

    def addresses(self) -> bool:
        good = True
        hosts = [urlsplit(self.s.public_url).hostname or ""] + ([h := urlsplit(self.site).hostname or "", f"www.{h}"] if self.site else [])
        for h in hosts:
            try:
                found = sorted({str(x[4][0]) for x in socket.getaddrinfo(h, 443, type=socket.SOCK_STREAM)})
                self.say(GOOD, f"{h} mène à {', '.join(found)}")
            except OSError:
                good = False
                self.say(BAD, f"{h} ne mène nulle part : ajoutez son enregistrement A chez le vendeur du domaine, puis attendez quelques minutes")
        return good

    def pages(self) -> None:
        r = self._get(f"{self.s.public_url}/api/health")
        if r is not None:
            self.say(GOOD if r.status_code == 200 else BAD, f"le service répond {'et va bien' if r.status_code == 200 else f'avec le code {r.status_code}'}, version installée {APP_VERSION}")
            if self.s.secure:
                self._certificate()
        if self.s.secure and (r := self._get(self.s.public_url.replace("https://", "http://", 1))) is not None:
            safe = r.is_redirect and r.headers.get("location", "").startswith("https://")
            self.say(GOOD if safe else BAD, "http mène à https" if safe else "http ne mène pas à https")
        if self.site and (r := self._get(f"{self.site}/mentions-legales")) is not None:
            if r.status_code != 200:
                self.say(BAD, "le site public n'est pas écrit : docker compose logs site dit ce qui manque dans operator.toml")
            else:
                self.say(BAD if "noindex" in r.text else GOOD, "le site public est encore un brouillon" if "noindex" in r.text else "le site public est en ligne, mentions légales comprises")
        for name, url in self.s.links.items():
            if url.startswith("https://") and (r := self._get(url)) is not None and r.status_code >= 400:
                self.say(BAD, f"le lien « {name} » mène à une page absente : {url}")
        missing = {"terms", "privacy", "contact", "download"} - set(self.s.links)
        if missing:
            self.say(LOOK, "liens absents de la page d'accueil : " + ", ".join(sorted(missing)))

    def _certificate(self) -> None:
        u = urlsplit(self.s.public_url)
        context = self.verify if isinstance(self.verify, ssl.SSLContext) else ssl.create_default_context()
        try:
            with socket.create_connection((u.hostname or "", u.port or 443), 10) as raw, context.wrap_socket(raw, server_hostname=u.hostname) as tls:
                days = (ssl.cert_time_to_seconds(str(tls.getpeercert()["notAfter"])) - time.time()) / 86400  # type: ignore[index]
            self.say(GOOD if days > 14 else BAD, f"certificat valable encore {days:.0f} jours" + ("" if days > 14 else " : il aurait dû être renouvelé, voir docker compose logs proxy"))
        except (OSError, ssl.SSLError) as e:
            self.say(BAD, f"certificat : {e}")

    def mail(self, to: str) -> None:
        domain = parseaddr(self.s.mail_from)[1].rpartition("@")[2]
        if self.s.mailer != "smtp":
            self.say(LOOK, "les e-mails sont écrits dans le journal, pas envoyés")
            return
        for name, start, what in ((domain, "v=spf1", "SPF"), (f"_dmarc.{domain}", "v=DMARC1", "DMARC")):
            records = None
            for server in resolvers():
                try:
                    records = txt(name, server)
                    break
                except (OSError, struct.error, IndexError, UnicodeError):
                    continue
            if records is None:
                self.say(LOOK, f"{what} de {domain} : pas de réponse à la question")
            else:
                there = any(x.lower().startswith(start.lower()) for x in records)
                self.say(GOOD if there else LOOK, f"{what} de {domain} " + ("présent" if there else "absent : sans lui, les e-mails finissent souvent dans les indésirables"))
        try:
            with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=20) as smtp:
                smtp.starttls(context=self.verify if isinstance(self.verify, ssl.SSLContext) else ssl.create_default_context())
                if self.s.smtp_user:
                    smtp.login(self.s.smtp_user, self.s.smtp_password)
            self.say(GOOD, "le serveur d'e-mails accepte l'identifiant")
        except (OSError, smtplib.SMTPException) as e:
            self.say(BAD, f"le serveur d'e-mails refuse : {type(e).__name__} {e}")
            return
        if not to:
            self.say(LOOK, "aucun message d'essai envoyé : ajoutez --mail votre@adresse")
            return
        try:
            Mailer(self.s).send(to, f"Essai de {self.s.brand}", "Ce message vérifie l'envoi des e-mails du service.\n\nS'il est arrivé dans les indésirables, regardez SPF, DKIM et DMARC chez votre fournisseur.\n")
            self.say(LOOK, f"message d'essai parti vers {to} : vérifiez qu'il arrive, et dans quel dossier")
        except (OSError, smtplib.SMTPException) as e:
            self.say(BAD, f"le message d'essai est refusé : {type(e).__name__} {e}")

    def keeping(self) -> None:
        saved = self.s.data_dir / "last-backup"
        if not saved.exists():
            self.say(LOOK, "aucune sauvegarde de nuit encore : la première a lieu à 3 h (UTC)")
        else:
            hours = (time.time() - saved.stat().st_mtime) / 3600
            self.say(GOOD if hours < 26 else BAD, f"dernière sauvegarde de nuit il y a {hours:.0f} h")
        disk = shutil.disk_usage(self.s.data_dir)
        free = disk.free / disk.total
        self.say(GOOD if free > 0.15 else BAD, f"disque libre : {disk.free / 2**30:.0f} Go, {free:.0%}")

    def settings(self) -> None:
        for value, good, bad in ((self.s.secret_key, "clé de chiffrement des secrets présente", "PRINTOS_CLOUD_SECRET_KEY absente : ni double authentification, ni assistant"),
                                 (self.s.push_key, "notifications des téléphones possibles", "PRINTOS_CLOUD_PUSH_KEY absente : pas de notification sur les téléphones"),
                                 (self.s.operator_email, "alertes envoyées à l'exploitant", "PRINTOS_CLOUD_OPERATOR_EMAIL absente : personne n'est prévenu d'un problème")):
            self.say(GOOD if value else LOOK, good if value else bad)
        self.say(GOOD if self.s.signup != "open" else LOOK, {"invite": "inscription sur invitation", "closed": "inscriptions fermées", "open": "inscription ouverte à tout le monde"}[self.s.signup])
        if not self.s.stripe_secret_key:
            self.say(GOOD, "rien n'est vendu")
        else:
            self.say(LOOK, "paiements RÉELS : des personnes sont débitées" if self.s.stripe_live_key else "paiements en mode test : personne n'est débité")

    def run(self, mail: str) -> int:
        if self.addresses():
            self.pages()
        else:
            self.say(LOOK, "pages et certificat non vérifiés : corrigez d'abord les adresses")
        self.mail(mail)
        self.keeping()
        self.settings()
        bad, look = (sum(1 for how, _ in self.found if how == x) for x in (BAD, LOOK))
        print(f"\n{bad} problème(s), {look} point(s) à voir, {len(self.found) - bad - look} bon(s).")
        return 1 if bad else 0
