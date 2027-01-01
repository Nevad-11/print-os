"""Translation of the messages the engine shows to the user (errors, notifications, plan texts,
reports). Same convention as the interface: the French text in the code is the key.

    tr("Imprimante introuvable")
    tr("Fin vers {0}", when)            # positional placeholders, str.format syntax ({0:.1f} allowed)

The language is the "language" setting (fr, en, es), set by the interface; until then the
PRINTOS_LANG environment variable, else the operating system's language, is used. Texts meant
only for the AI model (tool descriptions, prompts) stay in French: the model is told to answer in
the user's language.

Module-level constants use N_() (no-op marker) and are translated where they are displayed.
"""
from __future__ import annotations

import json
import locale
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger("printos.i18n")
LANGS = ("fr", "en", "es")
LANG_NAMES = {"fr": "français", "en": "English", "es": "español"}
_DIRS = [Path(__file__).resolve().parent.parent / "i18n"]
_current: str | None = None
brand = "PRINT OS"          # name of the product in the texts; the service may give its own (PRINTOS_CLOUD_BRAND)


@lru_cache(maxsize=4)
def _dict(lang: str) -> dict[str, str]:
    if lang == "fr":
        return {}
    out: dict[str, str] = {}
    for d in _DIRS:
        try:
            out |= json.loads((d / f"{lang}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("no translations for %s in %s", lang, d)
    return out


def add_translations(directory: Path) -> None:
    """Dictionaries of an application built on the engine (printos_cloud)."""
    if directory not in _DIRS:
        _DIRS.append(directory)
        _dict.cache_clear()


def translations(lang: str) -> dict[str, str]:
    """French text -> text in `lang` (empty for French)."""
    return dict(_dict(lang)) if lang in LANGS and lang != "fr" else {}


def _system_lang() -> str:
    try:
        loc = (locale.getlocale()[0] or "").lower()
    except ValueError:
        loc = ""
    for code in LANGS:
        if loc.startswith(code):
            return code
    return "en"


def get_lang() -> str:
    global _current
    from .tenancy import language
    if (served := language()) is not None:
        return served if served in LANGS else "en"
    if _current is None:
        try:
            from .db import get_setting
            v = get_setting("language")
        except Exception:  # noqa: BLE001 - database not ready yet
            v = None
        env = os.environ.get("PRINTOS_LANG")
        _current = v if v in LANGS else env if env in LANGS else _system_lang()
    return _current


def set_lang(lang: str) -> str:
    global _current
    if lang not in LANGS:
        raise ValueError(f"Unknown language: {lang}")
    from .db import set_setting
    set_setting("language", lang)
    _current = lang
    return lang


def reset_cache() -> None:
    """Forget the cached language (tests, restore of a backup)."""
    global _current
    _current = None


def tr(text: str, *args: Any, **kwargs: Any) -> str:
    s = _dict(get_lang()).get(text) or text
    if brand != "PRINT OS":
        text, s = text.replace("PRINT OS", brand), s.replace("PRINT OS", brand)
    if args or kwargs:
        try:
            return s.format(*args, **kwargs)
        except (IndexError, KeyError, ValueError):
            return text.format(*args, **kwargs)
    return s


def N_(text: str) -> str:
    """Marks a module-level text for translation; translate it with tr() where it is shown."""
    return text
