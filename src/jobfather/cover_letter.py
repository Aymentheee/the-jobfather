"""Generate a short cover message / motivation letter in the offer's language.

Same anti-hallucination contract as the CV: only facts from profile_<lang>.yaml.
"""

from __future__ import annotations

from pathlib import Path

from .config import Config
from .llm import LLMClient
from .models import Job
from .profiles import load_profile_text

_SYSTEM = """You write concise, sincere job-application messages.
Rules:
- Use ONLY facts from the candidate YAML knowledge base. Never invent skills,
  experiences, diplomas or metrics.
- Write in the OFFER'S LANGUAGE.
- Keep it short (about 120-170 words): a greeting, 2-3 sentences connecting the
  candidate's real experience/skills to this specific role, a closing line.
- Plain text only, ready to paste into a form. No placeholders like [Company]:
  use the real company name. No markdown."""


def generate_cover_message(
    job: Job,
    cfg: Config,
    llm: LLMClient | None = None,
    root: str | Path = ".",
) -> str:
    llm = llm or LLMClient()
    language = job.language or cfg.default_language
    profile_yaml = load_profile_text(language, root)
    user = (
        f"OFFER (language: {language}):\n"
        f"Title: {job.title}\nCompany: {job.company}\n"
        f"Location: {job.location or 'N/A'}\n"
        f"Description:\n{job.description[:3500]}\n\n"
        f"CANDIDATE KNOWLEDGE BASE (only allowed facts):\n{profile_yaml}\n\n"
        "Write the application message now."
    )
    return llm.complete(_SYSTEM, user).strip()
