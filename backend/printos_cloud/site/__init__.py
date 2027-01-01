"""The public web site of a service: presentation, offer, help, legal texts. Plain files, in French, without a script nor a cookie,
made from the pages of this folder, from `docs/legal` and from what the operator says of itself (deploy/cloud/operator.example.toml).

    python -m printos_cloud site FOLDER --operator operator.toml --address https://example.org [--draft]

Nothing is written while the operator has left a blank or has not read the legal texts (textes.relus), except with --draft, which marks
every page and keeps search engines away.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import tomllib
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from ..config import CloudSettings
from ..entitlements import Plans

HERE = Path(__file__).parent
LEGAL = Path(__file__).resolve().parents[3] / "docs" / "legal"
NAV = (("fonctions", "Fonctions"), ("tarifs", "Tarifs"), ("securite", "Sécurité"), ("demarrer", "Démarrer"), ("questions", "Questions"))
TEXTS = (("mentions-legales", "Mentions légales"), ("conditions", "Conditions générales"), ("confidentialite", "Confidentialité"), ("sous-traitance", "Sous-traitance des données"))
SOURCE = "https://github.com/Nevad-11/print-os"
MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
# what each legal text may name: key of the text -> place in operator.toml, and how it is asked for
BLANKS = {
    "nom": ("editeur", "nom"), "email": ("editeur", "email"), "directeur": ("editeur", "directeur"),
    "hebergeur": ("hebergeur", "nom"), "hebergeur_adresse": ("hebergeur", "adresse"), "hebergeur_telephone": ("hebergeur", "telephone"), "hebergeur_pays": ("hebergeur", "pays"),
    "sauvegardes": ("sauvegardes", "nom"), "sauvegardes_pays": ("sauvegardes", "pays"), "courrier": ("courrier", "nom"), "courrier_pays": ("courrier", "pays"),
}
PROFESSIONAL = {"forme": ("editeur", "forme"), "adresse": ("editeur", "adresse"), "telephone": ("editeur", "telephone"), "siren": ("editeur", "siren"), "tribunal": ("editeur", "tribunal")}


class Blank(ValueError):
    """What the operator has not said yet."""

    def __init__(self, names: list[str]) -> None:
        super().__init__("operator.toml: " + ", ".join(names))
        self.names = names


def read_operator(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        return tomllib.load(f)


class Site:
    def __init__(self, s: CloudSettings, operator: Mapping[str, Any], address: str, draft: bool = False, today: date | None = None) -> None:
        self.s, self.o, self.draft = s, operator, draft
        self.address, self.app = address.rstrip("/"), s.public_url
        self.today = today or date.today()
        self.professional = bool(self._get("editeur", "professionnel"))
        self.sells = bool(self._get("vente", "ouverte"))
        self.consumers = bool(self._get("vente", "consommateurs"))
        if self.sells and not self.professional:
            raise ValueError("operator.toml: vente.ouverte takes editeur.professionnel = true (selling is a business)")
        self.missing: list[str] = []
        needed = BLANKS | (PROFESSIONAL if self.professional else {})
        self.words = {k: self._word(*where) for k, where in needed.items()}
        if self.sells:
            self._word("editeur", "tva")
            self.prices = {k: self._price(k) for k in ("pro", "business")}
        self.words |= {"date": self._date(), "jours_session": str(s.session_days), "jours_journal": str(s.security_log_days)}
        if not self._get("textes", "relus"):
            self.missing.append("textes.relus")
        if self.missing and not draft:
            raise Blank(self.missing)

    def _get(self, part: str, name: str) -> Any:
        found = self.o.get(part, {})
        return found.get(name) if isinstance(found, Mapping) else None

    def _word(self, part: str, name: str) -> str:
        v = str(self._get(part, name) or "").strip()
        if not v:
            self.missing.append(f"{part}.{name}")
        return v or f"[{part}.{name} à remplir]"

    def _price(self, plan: str) -> dict[str, float]:
        p = self.o.get("prix", {}).get(plan, {})
        for every in ("mois", "an"):
            if not isinstance(p.get(every), (int, float)) or p[every] <= 0:
                self.missing.append(f"prix.{plan}.{every}")
        return {k: p.get(k) or 0 for k in ("mois", "an")}

    def _date(self) -> str:
        d = self._get("textes", "date")
        if not d:
            self.missing.append("textes.date")
            d = self.today
        if not isinstance(d, date):
            raise ValueError("operator.toml: textes.date: expected a date, 2027-01-31")
        return f"{'1er' if d.day == 1 else d.day} {MONTHS[d.month - 1]} {d.year}"

    # ---------------------------------------------------------------- pages

    def write(self, out: Path) -> list[str]:
        """Writes the whole site; the pages that are not its own any more go away. Returns the addresses."""
        pages = {p.stem: self._page(p) for p in sorted((HERE / "pages").glob("*.html"))}
        pages |= {name: self._legal(name, title) for name, title in TEXTS}
        name = html.escape(self.s.brand)
        pages = {k: _typography(v).replace("PRINT OS", name) for k, v in pages.items()}
        out.mkdir(parents=True, exist_ok=True)
        static = {p.relative_to(HERE / "static") for p in (HERE / "static").rglob("*") if p.is_file()}
        made = {Path(f"{name}.html") for name in pages} | {Path("robots.txt"), Path("sitemap.xml"), Path(".well-known/security.txt")}
        for p in static:
            (out / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(HERE / "static" / p, out / p)
        for name, text in pages.items():
            self._put(out / f"{name}.html", text)
        public = [n for n in pages if n != "404"]
        self._put(out / "robots.txt", "User-agent: *\n" + ("Disallow: /\n" if self.draft else f"Allow: /\nSitemap: {self.address}/sitemap.xml\n"))
        self._put(out / "sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                  + "".join(f"<url><loc>{html.escape(self._url(n))}</loc></url>\n" for n in public) + "</urlset>\n")
        (out / ".well-known").mkdir(exist_ok=True)
        self._put(out / ".well-known/security.txt", f"Contact: mailto:{self.words['email']}\nExpires: {self.today.replace(day=1).replace(year=self.today.year + 1)}T00:00:00Z\n"
                  f"Preferred-Languages: fr, en\nCanonical: {self.address}/.well-known/security.txt\n")
        for p in [p for p in out.rglob("*") if p.is_file() and p.relative_to(out) not in made | static]:
            p.unlink()
        return [self._url(n) for n in public]

    @staticmethod
    def _put(path: Path, text: str) -> None:
        """At once: the server may be reading it."""
        new = path.with_name(path.name + ".new")
        new.write_text(text, encoding="utf-8", newline="\n")
        new.replace(path)

    def _url(self, name: str) -> str:
        return f"{self.address}/" + ("" if name == "index" else name)

    def _page(self, path: Path) -> str:
        head, body = path.read_text(encoding="utf-8").split("\n", 1)
        title, about = (x.strip() for x in head.removeprefix("<!--").removesuffix("-->").split("|"))
        return self._frame(path.stem, title, about, self._fill(self._choose(body)))

    def _legal(self, name: str, title: str) -> str:
        text = self._choose((LEGAL / f"{name}.md").read_text(encoding="utf-8"))
        text = re.sub(r"\]\((\w[\w-]*)\.md\)", r"](/\1)", text)

        def word(m: re.Match[str]) -> str:
            if m[1] not in self.words:
                raise ValueError(f"docs/legal/{name}.md: [[{m[1]}]] is not known")
            return self.words[m[1]]
        body = markdown(re.sub(r"\[\[(.*?)\]\]", word, text))
        return self._frame(name, title, f"{title} du service.", f'<article class="text wrap">{body}</article>')

    def _choose(self, text: str) -> str:
        """Keeps `<!-- if x -->…<!-- end -->` when x is true, `<!-- if not x -->` when it is not."""
        facts = {"sells": self.sells, "professional": self.professional, "consumers": self.sells and self.consumers, "professionals": self.sells and not self.consumers, "draft": self.draft,
                 "open": self.s.signup == "open", "download": bool(self.s.download_url), "leaks": bool(self.s.leaked_passwords)}
        return re.sub(r"<!-- if (not )?(\w+) -->\n?(.*?)<!-- end -->\n?", lambda m: m[3] if facts[m[2]] != bool(m[1]) else "", text, flags=re.S)

    def _fill(self, body: str) -> str:
        start = (f"{self.app}/#/signup", "Créer un compte") if self.s.signup == "open" else ("/contact", "Demander un accès")
        known = {"app": self.app, "start": start[0], "start_label": start[1], "download": self.s.download_url, "source": SOURCE, "offers": self._offers(),
                 "email": self.words["email"], "vase": (HERE / "vase.svg").read_text(encoding="utf-8")}
        raw = {"offers", "vase"}
        return re.sub(r"\{\{(\w+)\}\}", lambda m: known[m[1]] if m[1] in raw else html.escape(known[m[1]]), body)

    def _offers(self) -> str:
        plans = Plans(self.s.plans_file, self.s.default_plan).all
        size = lambda mb: f"{mb // 1024} Go" if mb >= 1024 else f"{mb} Mo"  # noqa: E731
        n = lambda v, one, many: f"{v:,}".replace(",", "\u202f") + "\u00a0" + (one if v == 1 else many)  # noqa: E731

        def offer(key: str) -> str:
            p, v = plans[key], plans[key].limits
            limits = [n(v["printers"], "imprimante", "imprimantes"), n(v["workspaces"], "atelier", "ateliers"), n(v["members"], "personne", "personnes"),
                      n(v["bridges"], "ordinateur relié", "ordinateurs reliés"), size(v["storage_mb"]) + " de fichiers par atelier"]
            if key == self.s.default_plan:
                price, small = "0\u00a0€", "sans limite de durée" if self.sells else "pendant l'essai, sans carte bancaire"
            else:
                euros = lambda x: f"{x:g}".replace(".", ",") + "\u00a0€"  # noqa: E731
                price, small = euros(self.prices[key]["mois"]), f"HT par mois, ou {euros(self.prices[key]['an'])} HT par an. {self._get('editeur', 'tva') or ''}"
            return (f'<li><h2>{html.escape(p.name)}</h2><p class="price">{price}</p><p class="dim">{html.escape(small, quote=False)}</p><ul>'
                    + "".join(f"<li>{x}</li>" for x in limits) + "</ul></li>")
        keys = [k for k in plans if k == self.s.default_plan or (self.sells and k in self.prices)]
        return f'<ul class="offers n{len(keys)}">' + "".join(offer(k) for k in keys) + "</ul>"

    def _frame(self, name: str, title: str, about: str, body: str) -> str:
        here = lambda n: ' aria-current="page"' if n == name else ""  # noqa: E731
        links = "".join(f'<a href="/{n}"{here(n)}>{t}</a>' for n, t in NAV)
        legal = "".join(f'<a href="/{n}"{here(n)}>{t}</a>' for n, t in TEXTS)
        contracts = (f'<a href="{self.app}/#/contract-end">Résilier votre contrat</a><a href="{self.app}/#/contract-withdrawal">Renoncer au contrat ici</a>' if self.sells else "")
        full = "PRINT OS Cloud : " + title if name == "index" else title + " · PRINT OS Cloud"
        e = html.escape
        return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(full)}</title>
<meta name="description" content="{e(about)}">
{'<meta name="robots" content="noindex">' if self.draft or name == "404" else f'<link rel="canonical" href="{e(self._url(name))}">'}
<meta property="og:title" content="{e(full)}"><meta property="og:description" content="{e(about)}"><meta property="og:type" content="website">
<meta property="og:locale" content="fr_FR"><meta property="og:url" content="{e(self._url(name))}"><meta property="og:image" content="{e(self.address)}/img/share.png">
<meta name="twitter:card" content="summary_large_image"><meta name="theme-color" content="#2f33e0">
<link rel="icon" href="/icon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="preload" href="/archivo.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/style.css">
</head>
<body class="p-{name}">
<a class="skip" href="#main">Aller au contenu</a>
{'<p class="draft">Brouillon : cette page n’est pas publiée.</p>' if self.draft else ""}
<header class="bar"><div class="wrap">
<a class="brand" href="/"><img src="/logo.svg" width="20" height="27" alt=""> PRINT OS</a>
<nav aria-label="Pages">{links}</nav>
<a class="sign" href="{self.app}/#/login">Se connecter</a>
</div></header>
<main id="main">
{body}
</main>
<footer><div class="wrap">
<div><a class="brand" href="/"><img src="/logo.svg" width="20" height="27" alt=""> PRINT OS</a><p>Aucun cookie et aucune mesure d'audience sur ce site.</p></div>
<nav aria-label="Le service">{links}</nav>
<nav aria-label="Informations">{legal}<a href="/contact"{here("contact")}>Contact</a>{contracts}<a href="{SOURCE}">Code source (GPL)</a></nav>
</div></footer>
</body>
</html>
"""


def _typography(page: str) -> str:
    """French spaces and apostrophes, in the text only: a line never begins with a colon."""
    def text(m: re.Match[str]) -> str:
        t = re.sub(r"(?<=\w)'(?=\w)", "\u2019", m[0])
        return re.sub(r"« ", "«\u00a0", re.sub(r" (?=[:;?!»%€])", "\u00a0", t))
    head, sep, body = page.partition("<body")
    return head + sep + re.sub(r"(?<=>)[^<]+", text, body)


# ------------------------------------------------------------------ the little of Markdown that the legal texts use

def _inline(t: str) -> str:
    t = html.escape(t, quote=False)
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{html.escape(m[2])}">{m[1]}</a>', t)
    t = re.sub(r"(?<![\"=/\w])(https://[^\s<)]+?)(?=[.,;]?(?:\s|$))", r'<a href="\1">\1</a>', t)
    t = re.sub(r"(?<![\w.:/])[\w.+-]+@[\w-]+(?:\.[\w-]+)+", lambda m: f'<a href="mailto:{m[0]}">{m[0]}</a>', t)
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)


def markdown(text: str) -> str:
    out: list[str] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        if not lines:
            continue
        if m := re.fullmatch(r"(#{1,4}) (.+)", lines[0]):
            out.append(f"<h{len(m[1])}>{_inline(m[2])}</h{len(m[1])}>")
            if lines[1:]:
                out.append(markdown("\n".join(lines[1:])))
        elif lines[0].startswith("|"):
            rows = [[_inline(c.strip()) for c in x.strip().strip("|").split("|")] for x in lines]
            head = "".join(f"<th>{c}</th>" for c in rows[0]) if any(rows[0]) else ""
            body = "".join("<tr>" + "".join(f'<td data-l="{re.sub("<[^>]+>", "", rows[0][i])}">{c}</td>' for i, c in enumerate(r)) + "</tr>" for r in rows[2:])
            out.append(f"<table>{f'<thead><tr>{head}</tr></thead>' if head else ''}<tbody>{body}</tbody></table>")
        elif lines[0].startswith("> "):
            out.append("<blockquote>" + _inline(" ".join(x.lstrip("> ") for x in lines)) + "</blockquote>")
        elif re.match(r"- |\d+\. ", lines[0]):
            tag = "ul" if lines[0].startswith("-") else "ol"
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(re.sub(r'^(- |[0-9]+[.] )', '', x))}</li>" for x in lines) + f"</{tag}>")
        else:
            out.append(f"<p>{_inline(' '.join(lines))}</p>")
    return "\n".join(out)


def run(s: CloudSettings, out: Path, operator: Path, address: str, draft: bool) -> int:
    import sys
    if not operator.exists():
        print(f"{operator} is missing: copy operator.example.toml and fill it in", file=sys.stderr)
        return 2
    try:
        pages = Site(s, read_operator(operator), address, draft).write(out)
    except Blank as e:
        print("the site was not written. Still to fill in operator.toml: " + ", ".join(e.names), file=sys.stderr)
        return 1
    except (tomllib.TOMLDecodeError, ValueError, json.JSONDecodeError) as e:
        print(e, file=sys.stderr)
        return 2
    print(f"{len(pages)} pages written" + (", as a draft" if draft else ""))
    return 0
