"""The public web site (printos_cloud/site): every link leads somewhere, nothing is fetched elsewhere, and it is not written with blanks."""
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import pytest

from printos_cloud.__main__ import main
from printos_cloud.config import CloudSettings
from printos_cloud.site import LEGAL, TEXTS, Blank, Site, markdown, read_operator

EXAMPLE = Path(__file__).parents[3] / "deploy" / "cloud" / "operator.example.toml"
SITE = "https://example.org"
VOID = {"meta", "link", "img", "br", "path"}


def settings(**kw):
    return CloudSettings(**({"env": "development", "database_url": "postgresql://x@db/x", "public_url": "https://app.example.org"} | kw))


def operator(**kw):
    o = {"editeur": {"nom": "Camille <Exemple>", "directeur": "Camille Exemple", "email": "contact@example.org"},
         "hebergeur": {"nom": "Hôte SAS", "adresse": "1 rue du Test", "telephone": "01 00 00 00 00", "pays": "France"},
         "sauvegardes": {"nom": "Coffre GmbH", "pays": "Allemagne"}, "courrier": {"nom": "Poste SAS", "pays": "France"}, "textes": {"relus": True, "date": date(2027, 1, 1)}}
    return {k: o.get(k, {}) | kw.get(k, {}) for k in o | kw}


SELLS = {"editeur": {"professionnel": True, "forme": "EURL", "adresse": "2 rue du Test", "telephone": "02", "siren": "000 000 000", "tribunal": "Lyon", "tva": "TVA non applicable."},
         "vente": {"ouverte": True}, "prix": {"pro": {"mois": 9.5, "an": 95}, "business": {"mois": 29, "an": 290}}}


class Page(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.links, self.loads, self.words, self.open, self.ids = [], [], "", [], set()
        self.feed(text)
        assert not self.open, self.open

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        assert not any(k.startswith("on") or k == "style" for k in a) and tag not in ("script", "iframe", "form", "input")
        if tag not in VOID and not (self.rawdata and self.get_starttag_text().endswith("/>")):
            self.open.append(tag)
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "a":
            self.links.append(a["href"])
        if "src" in a or (tag == "link" and a["rel"] != "canonical"):
            self.loads.append(a.get("src") or a["href"])
        if tag == "img":
            assert "alt" in a and "width" in a

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        assert self.open and self.open.pop() == tag, tag

    def handle_data(self, data):
        self.words += data


def written(out: Path, **kw):
    s = kw.pop("settings", settings())
    Site(s, operator(**kw), SITE).write(out)
    return {p.stem: Page(p.read_text(encoding="utf-8")) for p in out.glob("*.html")}


@pytest.mark.parametrize("kind", ["trial", "sells", "consumers"])
def test_every_page_is_whole(tmp_path, kind):
    kw = {"trial": {}, "sells": SELLS, "consumers": SELLS | {"vente": {"ouverte": True, "consommateurs": True}}}[kind]
    pages = written(tmp_path, settings=settings(signup="open", leaked_passwords="true") if kind != "trial" else settings(), **kw)
    assert set(pages) == {"index", "fonctions", "tarifs", "securite", "demarrer", "questions", "contact", "404"} | {n for n, _ in TEXTS}
    for name, p in pages.items():
        assert "main" in p.ids and not re.search(r"\[\[|\{\{|à remplir|PROJET|<!--", p.words), name
        for link in p.links:
            if link.startswith("/"):
                assert link == "/" or (tmp_path / f"{link[1:]}.html").is_file(), (name, link)
            else:
                assert re.match(r"#main|mailto:contact@example\.org$|https://", link), (name, link)
        for x in p.loads:                                       # nothing comes from elsewhere: no third party sees who reads
            assert x.startswith("/") and (tmp_path / x[1:]).is_file(), (name, x)
    words = {k: " ".join(p.words.split()) for k, p in pages.items()}
    assert "Camille <Exemple>" in words["mentions-legales"] and "version" in words["conditions"].lower()
    sells = kind != "trial"
    assert ("9,5\u00a0€" in pages["tarifs"].words) == sells and ("Gratuit pendant l’essai" in words["index"]) != sells
    assert ("SIREN" in words["mentions-legales"]) == sells and ("Stripe" in words["confidentialite"]) == sells
    assert ("Rétractation" in words["conditions"]) == (kind == "consumers") and ("Pwned" in words["confidentialite"]) == sells
    assert ("https://app.example.org/#/contract-end" in pages["index"].links) == sells
    assert ("https://app.example.org/#/signup" in pages["index"].links) == sells


def test_numbers_are_those_of_the_service(tmp_path):
    pages = written(tmp_path, settings=settings(session_days=12, security_log_days=45))
    assert "12 jours" in pages["confidentialite"].words and "45 jours" in pages["confidentialite"].words
    import json
    free = json.loads((Path(__file__).parents[2] / "printos_cloud" / "plans.json").read_text())["free"]["limits"]
    assert f"{free['printers']}\u00a0imprimantes" in pages["tarifs"].words


def test_not_written_with_blanks(tmp_path, capsys, monkeypatch):
    for part, name in [("editeur", "nom"), ("hebergeur", "pays"), ("textes", "relus"), ("textes", "date")]:
        with pytest.raises(Blank) as e:
            Site(settings(), operator(**{part: {name: ""}}), SITE)
        assert e.value.names == [f"{part}.{name}"]
    with pytest.raises(Blank) as e:
        Site(settings(), operator(**(SELLS | {"prix": {"pro": {"mois": 0, "an": 95}}})), SITE)
    assert e.value.names == ["prix.pro.mois", "prix.business.mois", "prix.business.an"]
    with pytest.raises(ValueError, match="professionnel"):
        Site(settings(), operator(vente={"ouverte": True}), SITE)
    # the example, as it is
    for k, v in {"ENV": "development", "DATABASE_URL": "postgresql://x@db/x"}.items():
        monkeypatch.setenv("PRINTOS_CLOUD_" + k, v)
    (tmp_path / "operator.toml").write_bytes(EXAMPLE.read_bytes())
    command = ["site", str(tmp_path / "out"), "--operator", str(tmp_path / "operator.toml"), "--address", SITE]
    assert main(command) == 1 and "editeur.nom" in capsys.readouterr().err and not (tmp_path / "out").exists()
    assert main([*command, "--draft"]) == 0
    assert all("noindex" in p.read_text() and "Brouillon" in p.read_text() for p in (tmp_path / "out").glob("*.html"))
    assert "Disallow: /" in (tmp_path / "out" / "robots.txt").read_text()
    assert main([*command[:-1], "example.org"]) == 2 and main([*command[:3], str(tmp_path / "none.toml"), *command[4:]]) == 2


def test_the_example_asks_for_everything():
    given = read_operator(EXAMPLE)
    from printos_cloud.site import BLANKS, PROFESSIONAL
    for part, name in [*BLANKS.values(), *PROFESSIONAL.values(), ("editeur", "tva"), ("vente", "ouverte"), ("vente", "consommateurs"), ("textes", "relus")]:
        assert not given[part][name], (part, name)
    known = set(BLANKS) | set(PROFESSIONAL) | {"date", "jours_session", "jours_journal"}
    for p in LEGAL.glob("*.md"):
        if p.stem != "README":
            assert set(re.findall(r"\[\[(.*?)\]\]", p.read_text(encoding="utf-8"))) <= known, p.name


def test_written_again(tmp_path):
    written(tmp_path)
    (tmp_path / "old.html").write_text("a page of before")
    written(tmp_path)
    assert not (tmp_path / "old.html").exists() and not list(tmp_path.rglob("*.new"))
    assert f"{SITE}/fonctions" in (tmp_path / "sitemap.xml").read_text() and "404" not in (tmp_path / "sitemap.xml").read_text()
    told = (tmp_path / ".well-known" / "security.txt").read_text()
    assert "mailto:contact@example.org" in told and re.search(r"Expires: \d{4}-\d\d-01T00:00:00Z\n", told)


def test_another_name(tmp_path):
    pages = written(tmp_path, settings=settings(brand="Couche & Co"))
    assert not any("PRINT OS" in p.words for p in pages.values()) and "Couche & Co Cloud" in pages["conditions"].words
    with pytest.raises(ValueError):
        settings(brand="<script>")


def test_the_little_of_markdown():
    assert markdown("# A\n\nun *b* **c** <i>\nsuite") == "<h1>A</h1>\n<p>un *b* <strong>c</strong> &lt;i&gt; suite</p>"
    assert markdown("- a\n- b") == "<ul><li>a</li><li>b</li></ul>" and markdown("1. a\n2. b") == "<ol><li>a</li><li>b</li></ol>"
    assert markdown("| A | B |\n|---|---|\n| 1 | **2** |") == '<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td data-l="A">1</td><td data-l="B"><strong>2</strong></td></tr></tbody></table>'
    assert markdown("voir https://example.org/a. Ou a@b.fr, [là](x)") == '<p>voir <a href="https://example.org/a">https://example.org/a</a>. Ou <a href="mailto:a@b.fr">a@b.fr</a>, <a href="x">là</a></p>'
