"""Load the candidate knowledge base (profile_<lang>.yaml) at the repo root.

The raw YAML text is what gets handed to the LLM as the ONLY allowed source of
facts (anti-hallucination), so we expose both the parsed dict and the raw text.
"""

from __future__ import annotations

from pathlib import Path

import yaml


def profile_path(language: str, root: str | Path = ".") -> Path:
    lang = language if language in ("fr", "en") else "fr"
    return Path(root) / f"profile_{lang}.yaml"


def load_profile_text(language: str, root: str | Path = ".") -> str:
    """Return the raw YAML text (fed verbatim to the LLM)."""
    p = profile_path(language, root)
    if not p.exists():
        raise FileNotFoundError(
            f"{p} not found. Copy profile.example.yaml to profile_fr.yaml and "
            f"profile_en.yaml and fill them in."
        )
    return p.read_text(encoding="utf-8")


def load_profile(language: str, root: str | Path = ".") -> dict:
    """Return the parsed profile."""
    return yaml.safe_load(load_profile_text(language, root)) or {}
