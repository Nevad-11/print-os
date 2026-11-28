"""Specialised skills: markdown files with keyword front-matter.

Built-in skills ship with the app; the user can override or add skills in
<data>/skills/*.md (same format). The model can also load any other skill on
demand with the load_skill tool.

Front matter (one ``key: value`` per line)
  name        identifier (required) — a user file with the same name replaces the built-in
  title       label shown in the catalogue and in the interface
  description one line: when to use the skill (shown in the catalogue the model reads)
  keywords    comma separated; a phrase ("first layer") scores 3, a word 2, a stem
              ending with ``*`` ("décoll*") matches any word that starts with it (2)
  related     skills that often go with this one (a small bonus when this one wins)

Selection is automatic: the current message counts fully, the previous user
messages of the conversation count less, skills active on the previous turn
(selected or loaded with load_skill) stay unless stronger ones take their place
(a follow-up "et en PETG ?" keeps its context), attached
images favour ``vision`` and 3D files ``geometrie``.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import get_settings

BUILTIN_DIR = Path(__file__).parent / "skills"
MIN_SCORE = 2          # one plain keyword in the current message is enough
MAX_ACTIVE_CHARS = 26000  # bodies injected in the prompt; beyond, the model is told to load_skill


@dataclass
class Skill:
    name: str
    title: str
    keywords: list[str]
    body: str
    source: str  # builtin | user
    description: str = ""
    related: list[str] = field(default_factory=list)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower()).replace("’", "'")
    return "".join(c for c in s if not unicodedata.combining(c))


def _words(t: str) -> set[str]:
    return set(re.findall(r"[\w\-]+", t))


def parse(text: str, source: str) -> Skill | None:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text.replace("\r\n", "\n"), re.S)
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
    related = [r.strip() for r in meta.get("related", "").split(",") if r.strip()]
    return Skill(meta["name"], meta.get("title", meta["name"]), kws, m.group(2).strip(), source,
                 meta.get("description", ""), related)


def load_all() -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for d, src in ((BUILTIN_DIR, "builtin"), (get_settings().skills_dir, "user")):
        if not d.exists():
            continue
        for f in sorted(d.glob("*.md")):
            try:
                sk = parse(f.read_text(encoding="utf-8"), src)
            except (OSError, UnicodeDecodeError):
                continue
            if sk:
                skills[sk.name] = sk  # user files override built-ins with the same name
    return skills


def score_text(sk: Skill, text: str) -> int:
    """Keyword score of one text for one skill (each keyword counts once)."""
    t = _norm(text)
    if not t.strip():
        return 0
    words = _words(t)
    score = 0
    for kw in sk.keywords:
        if kw.endswith("*"):
            stem = kw[:-1]
            if stem and any(w.startswith(stem) for w in words):
                score += 2
        elif " " in kw or "'" in kw:
            if re.search(r"(?<![\w])" + re.escape(kw) + r"(?![\w])", t):
                score += 3
        elif kw in words:
            score += 2
        elif not kw.isalnum() and kw in t:  # symbols such as "€"
            score += 2
    return score


def select(text: str, has_image: bool = False, has_3d: bool = False, limit: int = 3,
           history: list[str] | None = None, previous: list[str] | None = None) -> list[Skill]:
    """Skills for this turn. ``history``: earlier user messages (oldest first); ``previous``: skills
    active on the previous turn."""
    skills = load_all()
    recent = (history or [])[-4:]
    scores: dict[str, float] = {}
    for sk in skills.values():
        s = float(score_text(sk, text))
        for i, h in enumerate(reversed(recent)):  # the closer, the heavier (0.5, 0.35, 0.25, 0.15)
            s += score_text(sk, h) * (0.5, 0.35, 0.25, 0.15)[i]
        if previous and sk.name in previous:
            s += MIN_SCORE  # still active unless stronger skills take its place
        if has_image and sk.name == "vision":
            s += 6
        if has_3d and sk.name == "geometrie":
            s += 6
        scores[sk.name] = s
    best = max(scores.values(), default=0)
    if best >= MIN_SCORE:
        # skills declared as related to a clear winner get a small push
        for name in [n for n, v in scores.items() if v == best]:
            for r in skills[name].related:
                if r in scores and scores[r] > 0:
                    scores[r] += 1
    ranked = sorted(((v, n) for n, v in scores.items() if v >= MIN_SCORE), key=lambda x: (-x[0], x[1]))
    out = [skills[n] for _, n in ranked[:limit]]
    # keep the prompt bounded: drop the weakest skills when the bodies get too long
    while len(out) > 1 and sum(len(s.body) for s in out) > MAX_ACTIVE_CHARS:
        out.pop()
    return out
