"""Grow the candidate profile (profile_<lang>.yaml) from CVs or by hand.

The profile is the only source of facts for CVs and cover letters, so it is only
ever *added to*: imports propose new entries (and missing bullets of known ones),
the user picks what to keep, and the file is backed up before every write.
Comments and layout are preserved (ruamel round-trip).
"""

from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .llm import LLMClient
from .settings_io import _yaml

LANG_NAMES = {"fr": "French", "en": "English"}
SECTIONS = ("experiences", "projects", "education", "spoken_languages")

_EXTRACT_SYSTEM = """You turn one or more CVs into a structured candidate knowledge base.
Rules:
- Extract ONLY facts written in the CVs. Never invent, infer, embellish or add metrics.
- Keep every detail: every experience, project, degree, skill, tool, language, date
  and figure that appears.
- The same job / project / degree in several CVs is ONE entry: merge their bullets.
- Write ALL prose in {lang} — roles, bullets, degrees, levels and soft skills too —
  even when the CV is in another language. Keep company names, schools, tools and
  technologies as is.
- KNOWN NAMES, when given, are names from the candidate's current profile. They are
  NOT facts to extract: never copy them into bullets or add entries for them. Only
  when a CV mentions the same organisation, role, school, degree, project, skill or
  category, write it with that exact known name (so duplicates are recognised).
- Skills are plain names (e.g. "Analytical mindset", "Power BI"), not snake_case.
- bullets: one fact per bullet, concise, action-oriented, close to the CVs' wording.
- tags: 3 to 6 short keywords per experience or project (domain, tools) for matching.
- skills: group into short snake_case categories (e.g. languages, data_bi, tools, os,
  soft_skills).
Reply with ONLY a JSON object of this shape (omit empty fields):
{{"personal_info": {{"name": "", "email": "", "phone": "", "linkedin": "", "github": "",
  "location": ""}},
 "skills": {{"<category>": ["..."]}},
 "spoken_languages": [{{"language": "", "level": ""}}],
 "education": [{{"school": "", "location": "", "degree": "", "dates": ""}}],
 "experiences": [{{"organization": "", "location": "", "role": "", "dates": "",
   "tags": [], "bullets": []}}],
 "projects": [{{"name": "", "role": "", "tags": [], "bullets": []}}]}}"""

_TRANSLATE_SYSTEM = """Translate the values of these CV entries into {lang}.
Keep the JSON structure and keys exactly. Do not translate company names, schools,
product names, tools or technologies. Never add or remove facts.
Reply with ONLY {{"items": [...]}} in the same order."""


@dataclass
class Addition:
    """One proposed change: a new entry, missing bullets of a known entry, a skill,
    or a personal detail that is still empty."""

    section: str          # experiences | projects | education | spoken_languages | skills
    #                       | personal_info | bullets
    item: Any
    label: str
    target: tuple[str, dict] | None = None  # bullets: (section, entry to extend)


# ---- reading CV files -------------------------------------------------------
def read_cv_file(name: str, data: bytes) -> str:
    """Plain text of a CV: PDF, Word (.docx), LaTeX, Markdown or text."""
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    if suffix == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "", xml)).strip()
    return data.decode("utf-8", "ignore")


# ---- extraction & comparison ------------------------------------------------
def known_names(profile: dict) -> str:
    """Names (never bullets) of the current profile, to align the extraction's wording
    without handing it facts it could copy."""
    lines = [f"experience: {e.get('organization')} | {e.get('role')}"
             for e in profile.get("experiences") or []]
    lines += [f"project: {p.get('name')}" for p in profile.get("projects") or []]
    lines += [f"education: {e.get('school')} | {e.get('degree')}"
              for e in profile.get("education") or []]
    lines += [f"spoken language: {s.get('language')}" for s in profile.get("spoken_languages") or []]
    lines += [f"skills [{cat}]: {', '.join(map(str, items or []))}"
              for cat, items in (profile.get("skills") or {}).items()]
    return "\n".join(lines)


def extract_profile(texts: list[str], language: str, llm: LLMClient | None = None,
                    existing: dict | None = None) -> dict:
    """Structured facts from CV texts, written in ``language``. Only the *names* of
    the ``existing`` profile are shared, to reuse its wording for known items."""
    cvs = "\n\n".join(f"===== CV {i + 1} =====\n{t[:12000]}" for i, t in enumerate(texts))
    if existing:
        cvs = f"KNOWN NAMES (not facts — never copy):\n{known_names(existing)}\n\n{cvs}"
    system = _EXTRACT_SYSTEM.format(lang=LANG_NAMES.get(language, "English"))
    return (llm or LLMClient(max_tokens=8000)).complete_json(system, cvs)


def _n(value: Any) -> str:
    return re.sub(r"[\W_]+", " ", str(value or "").lower()).strip()


# Words that do not identify an organisation, school or project on their own.
_GENERIC = set("""the of and de du des la le les et en a an for at in to on with from into
une pour par avec sur dans aux ses son leur leurs qui que est sont été plus
association group groupe inc ltd llc sas sa gmbh co company corp corporation
lycee lycée school ecole école college collège university universite université
institute institut cpge classes classe preparatoire préparatoire project projet""".split())  # noqa: SIM905 (readable word list)
# Spoken language names across FR/EN -> one key.
_LANGS = {"francais": "french", "français": "french", "anglais": "english", "arabe": "arabic",
          "allemand": "german", "espagnol": "spanish", "italien": "italian",
          "portugais": "portuguese", "chinois": "chinese", "mandarin": "chinese",
          "japonais": "japanese", "coreen": "korean", "coréen": "korean", "russe": "russian"}


def _sig(value: Any) -> set[str]:
    """Significant words of a name: what identifies "CEVA Logistics -- Courbevoie"."""
    return {w for w in _n(value).split() if len(w) >= 3 and w not in _GENERIC} or set(
        _n(value).split())


def _same(section: str, a: dict, b: dict) -> bool:
    """Same experience / project / degree / language, whatever the wording or language."""
    if section == "experiences":
        return bool(_sig(a.get("organization")) & _sig(b.get("organization")))
    if section == "projects":
        return bool(_sig(a.get("name")) & _sig(b.get("name")))
    if section == "education":
        return bool(_sig(a.get("school")) & _sig(b.get("school")))
    first = _n(a.get("language")).split()[:1], _n(b.get("language")).split()[:1]
    la, lb = (_LANGS.get(x[0], x[0]) if x else "" for x in first)
    return bool(la) and la == lb


def _key(section: str, entry: dict) -> str:
    fields = {"experiences": ("organization", "role"), "projects": ("name",),
              "education": ("school", "degree"), "spoken_languages": ("language",)}[section]
    return "|".join(_n(entry.get(f)) for f in fields)


def _known_bullet(bullet: str, known: list[str], entry: list[str] | None = None) -> bool:
    """Known when it rephrases one existing bullet (half its significant words), or
    recombines the entry's bullets (80 % of its words already there). A genuinely new
    fact brings new words: a tool, a figure, another task."""
    words = _sig(bullet)
    if not words:
        return True
    if any(len(words & _sig(k)) >= 0.5 * len(words) for k in known):
        return True
    pool = set().union(*(_sig(b) for b in entry or []))
    return len(words & pool) >= 0.8 * len(words)


def _known_skill(skill: str, known: list[str]) -> bool:
    """"DAX" is known when the profile lists "Power BI (DAX, Power Query)"."""
    s = _n(skill)
    return any(s == k or re.search(rf"\b{re.escape(s)}\b", k) or
               re.search(rf"\b{re.escape(k)}\b", s) for k in known if k)


def _label(section: str, e: dict) -> str:
    return {
        "experiences": lambda: f"{e.get('role', '?')} — {e.get('organization', '?')} ({e.get('dates', '')})",
        "projects": lambda: f"{e.get('name', '?')}" + (f" — {e['role']}" if e.get("role") else ""),
        "education": lambda: f"{e.get('degree', '?')} — {e.get('school', '?')}",
        "spoken_languages": lambda: f"{e.get('language', '?')} ({e.get('level', '')})",
    }[section]()


def diff_additions(existing: dict, extracted: dict) -> list[Addition]:
    """What ``extracted`` brings that ``existing`` lacks (never removals)."""
    out: list[Addition] = []
    # Every bullet already in the profile, whatever entry holds it: a bullet found
    # anywhere is never proposed again (nor moved under another entry).
    all_bullets = [_n(b) for s in ("experiences", "projects")
                   for e in existing.get(s) or [] for b in e.get("bullets") or []]
    for section in SECTIONS:
        known: list[dict] = list(existing.get(section) or [])
        for entry in extracted.get(section) or []:
            if not isinstance(entry, dict) or not _key(section, entry).strip("|"):
                continue
            match = next((k for k in known if _same(section, k, entry)), None)
            if match is None:
                out.append(Addition(section, entry, _label(section, entry)))
                known.append(entry)
            elif section in ("experiences", "projects") and match in (existing.get(section) or []):
                mine = list(match.get("bullets") or [])
                new = [b for b in entry.get("bullets") or []
                       if not _known_bullet(b, all_bullets, mine)]
                if new:
                    out.append(Addition("bullets", new, f"+{len(new)} puce(s) — "
                                        f"{_label(section, match)}", target=(section, match)))
    known_skills = [_n(s) for items in (existing.get("skills") or {}).values() for s in items or []]
    for category, items in (extracted.get("skills") or {}).items():
        for skill in items or []:
            if _n(skill) and not _known_skill(str(skill), known_skills):
                out.append(Addition("skills", (str(category), str(skill)), f"{skill} ({category})"))
                known_skills.append(_n(skill))
    info = existing.get("personal_info") or {}
    for k, v in (extracted.get("personal_info") or {}).items():
        if v and not info.get(k):
            out.append(Addition("personal_info", (k, v), f"{k} : {v}"))
    return out


def translate_additions(additions: list[Addition], language: str,
                        llm: LLMClient | None = None) -> list[Addition]:
    """Same additions written in ``language`` (for the other profile)."""
    payload = [{"section": a.section, "item": a.item} for a in additions]
    system = _TRANSLATE_SYSTEM.format(lang=LANG_NAMES.get(language, "English"))
    items = (llm or LLMClient(max_tokens=8000)).complete_json(
        system, json.dumps({"items": payload}, ensure_ascii=False)).get("items", [])
    if len(items) != len(additions):
        raise ValueError("translation returned a different number of entries")
    return [Addition(a.section, (tuple(t["item"]) if isinstance(a.item, tuple) else t["item"]),
                     a.label, a.target) for a, t in zip(additions, items, strict=True)]


# ---- writing ----------------------------------------------------------------
def backup(path: str | Path, backup_dir: str | Path = "data/backups") -> Path:
    src = Path(path)
    dest = Path(backup_dir) / f"{src.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}.yaml"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return dest


def _ensure(node: CommentedMap, key: str, kind: type) -> Any:
    if not isinstance(node.get(key), kind):
        node[key] = CommentedMap() if kind is dict else CommentedSeq()
    return node[key]


def apply_additions(path: str | Path, additions: list[Addition],
                    backup_dir: str | Path = "data/backups") -> Path | None:
    """Append the additions to the profile file; returns the backup path."""
    if not additions:
        return None
    p = Path(path)
    saved = backup(p, backup_dir) if p.exists() else None
    data = _yaml().load(p.read_text(encoding="utf-8")) if p.exists() else None
    data = data if isinstance(data, dict) else CommentedMap()
    for a in additions:
        if a.section in SECTIONS:
            _ensure(data, a.section, list).append(a.item)
        elif a.section == "bullets" and a.target:
            # Matched by organisation / project name, which are never translated, so
            # the same addition also lands in the other language's profile.
            section, probe = a.target
            for entry in data.get(section) or []:
                if _same(section, entry, probe):
                    _ensure(entry, "bullets", list).extend(a.item)
                    break
        elif a.section == "skills":
            category, skill = a.item
            _ensure(_ensure(data, "skills", dict), category, list).append(skill)
        elif a.section == "personal_info":
            k, v = a.item
            _ensure(data, "personal_info", dict)[k] = v
    buf = io.StringIO()
    _yaml().dump(data, buf)
    if not isinstance(yaml.safe_load(buf.getvalue()), dict):  # never write a broken profile
        raise ValueError("resulting profile is not a YAML mapping")
    p.write_text(buf.getvalue(), encoding="utf-8")
    return saved


def save_raw(path: str | Path, text: str, backup_dir: str | Path = "data/backups") -> Path | None:
    """Replace the profile with hand-edited YAML after validating it (backup first)."""
    parsed = yaml.safe_load(text)
    if not isinstance(parsed, dict):
        raise ValueError("le profil doit être un document YAML de type clé: valeur")
    for section in SECTIONS:
        if section in parsed and not isinstance(parsed[section], list | None):
            raise ValueError(f"« {section} » doit être une liste")
    p = Path(path)
    saved = backup(p, backup_dir) if p.exists() else None
    p.write_text(text, encoding="utf-8")
    return saved
