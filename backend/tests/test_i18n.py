"""Translations: every engine text has an English and a Spanish version, and the language switch works."""
import ast
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "printos"
CLOUD = ROOT.parent / "printos_cloud"


def _keys(root: Path) -> dict[str, str]:
    keys = {}
    for f in root.rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("tr", "N_") and n.args
                    and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
                keys.setdefault(n.args[0].value, f"{f.relative_to(root)}:{n.lineno}")
    return keys


def _placeholders(s: str) -> list[str]:
    return sorted(re.findall(r"\{[^{}]*\}", s.replace("{{", "").replace("}}", "")))


@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("root", [ROOT, CLOUD], ids=["engine", "cloud"])
def test_every_engine_text_is_translated(root, lang):
    d = json.loads((root / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
    keys = _keys(root)
    if root == CLOUD:   # it also uses texts of the engine, which has their translation
        engine = json.loads((ROOT / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        keys = {k: v for k, v in keys.items() if k in d or k not in engine}
    missing = {k: v for k, v in keys.items() if not d.get(k)}
    assert not missing, f"{len(missing)} missing, e.g. {list(missing.items())[:5]}"
    unused = [k for k in d if k not in keys]
    assert not unused, f"unused entries: {unused[:5]}"
    wrong = [k for k in keys if _placeholders(k) != _placeholders(d[k])]
    assert not wrong, f"placeholders differ: {wrong[:5]}"


def test_language_switch(client):
    from printos.core import i18n
    from printos.core.i18n import get_lang, tr
    assert client.get("/api/settings/language").json() == {"language": "fr", "available": ["fr", "en", "es"]}
    assert client.put("/api/settings/language", json={"language": "de"}).status_code == 422
    r = client.post("/api/queue", json={"name": "x"})
    assert "Choisissez une imprimante" in r.json()["detail"]
    for lang, text, step in (("en", "Choose a printer", "Wash"), ("es", "Elija una impresora", "Lavado")):
        assert client.put("/api/settings/language", json={"language": lang}).status_code == 200
        assert get_lang() == lang
        # engine errors, labels and catalog texts follow the chosen language
        assert text in client.post("/api/queue", json={"name": "x"}).json()["detail"]
        assert tr("Lavage") == step
        tpl = client.get("/api/maintenance/templates").json()
        assert tpl["metrics"]["layers"]["label"] == {"en": "Printed layers", "es": "Capas impresas"}[lang]
        events = client.get("/api/automations").json()["event_types"]
        assert events["print.finished"] == {"en": "Print finished (success)", "es": "Impresión terminada (éxito)"}[lang]
        cat = {c["id"]: c for c in client.get("/api/printers/catalog").json()}
        assert "SDCP v3" in cat["elegoo-saturn-4-ultra-12k"]["integration_notes"]
        assert cat["generic-resin"]["model"] == {"en": "Resin printer (generic)",
                                                 "es": "Impresora de resina (genérica)"}[lang]
    # the setting is stored in the database: read back after the cache is cleared
    i18n.reset_cache()
    assert get_lang() == "es"


def test_format_specs_survive_translation(client):
    from printos.core.i18n import tr
    client.put("/api/settings/language", json={"language": "en"})
    assert tr("Électricité ({0:.3f} kWh)", 1.23456) == "Electricity (1.235 kWh)"
    assert tr("Le volume a changé de {0:+.1f} % : comparez les deux modèles avant d'imprimer.",
              -2.345).startswith("The volume changed by -2.3 %")
    # unknown text: returned as is, still formatted
    assert tr("Pas de traduction {0}", 5) == "Pas de traduction 5"
