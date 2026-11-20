"""Specialised skills: markdown files with keyword front-matter.

Built-in skills ship with the app; the user can override or add skills in
<data>/skills/*.md (same format). Selection is automatic (keywords + context:
attached images → vision, 3D files → géométrie); the model can also load any
other skill on demand with the load_skill tool.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from ..core.config import get_settings

BUILTIN_DIR = Path(__file__).parent / "skills"


@dataclass
class Skill:
    name: str
    title: str
    keywords: list[str]
    body: str
    source: str  # builtin | user


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def parse(text: str, source: str) -> Skill | None:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        return None
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    if not meta.get("name"):
        return None
    kws = [_norm(k.strip()) for k in meta.get("keywords", "").split(",") if k.strip()]
    return Skill(meta["name"], meta.get("title", meta["name"]), kws, m.group(2).strip(), source)


def load_all() -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for d, src in ((BUILTIN_DIR, "builtin"), (get_settings().skills_dir, "user")):
        if not d.exists():
            continue
        for f in sorted(d.glob("*.md")):
            sk = parse(f.read_text(encoding="utf-8"), src)
            if sk:
                skills[sk.name] = sk  # user files override built-ins with the same name
    return skills


def select(text: str, has_image: bool = False, has_3d: bool = False, limit: int = 3) -> list[Skill]:
    skills = load_all()
    t = _norm(text)
    words = set(re.findall(r"[\w\-']+", t))
    scored: list[tuple[int, Skill]] = []
    for sk in skills.values():
        score = 0
        for kw in sk.keywords:
            if " " in kw or "-" in kw:
                if kw in t:
                    score += 2
            elif kw in words:
                score += 1
        if has_image and sk.name == "vision":
            score += 5
        if has_3d and sk.name == "geometrie":
            score += 5
        if score:
            scored.append((score, sk))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:limit]]
