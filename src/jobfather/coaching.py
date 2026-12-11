"""After applying: follow-up messages and interview preparation.

Same anti-hallucination contract as the CV and cover letter: only facts from
profile_<lang>.yaml (and the offer text) may be used.
"""

from __future__ import annotations

from pathlib import Path

from .config import Config
from .llm import LLMClient
from .models import Job
from .profiles import load_profile_text

_FOLLOWUP_SYSTEM = """You write a short, polite follow-up message about a job application
the candidate already sent and has not heard back about.
Rules:
- Use ONLY facts from the candidate knowledge base and the offer. Never invent.
- Write in the OFFER'S LANGUAGE. 60-110 words, plain text, ready to send by email or
  LinkedIn. No placeholders: use the real company and role names.
- Reaffirm interest, recall ONE relevant real strength, ask about the next steps."""

_INTERVIEW_SYSTEM = """You prepare a candidate for a job interview.
Use ONLY facts from the candidate knowledge base: never invent experiences, skills or
metrics. When the offer asks for something the candidate lacks, say so honestly.
Write in the OFFER'S LANGUAGE, in Markdown, with exactly these sections:
## Questions probables
8 to 10 likely questions (technical and behavioural) for THIS offer, each followed by
a short answer plan that cites the candidate's real experiences or projects.
## Points forts à mettre en avant
3 to 5 bullets linking the candidate's real profile to the offer.
## Points de vigilance
Gaps between the offer and the profile, and how to address each honestly.
## Questions à poser au recruteur
4 to 5 relevant questions.
(Translate the section titles if the offer is not in French.)"""


def _context(cfg: Config, job: Job, root: str | Path) -> str:
    language = job.language or cfg.default_language
    return (f"OFFER (language: {language}):\nTitle: {job.title}\nCompany: {job.company}\n"
            f"Location: {job.location or 'N/A'}\nDescription:\n{job.description[:4000]}\n\n"
            f"CANDIDATE KNOWLEDGE BASE (only allowed facts):\n"
            f"{load_profile_text(language, root)}")


def followup_message(cfg: Config, job: Job, applied_at: str,
                     llm: LLMClient | None = None, root: str | Path = ".") -> str:
    user = (f"{_context(cfg, job, root)}\n\nThe application was sent on {applied_at[:10]}. "
            "Write the follow-up message now.")
    return (llm or LLMClient()).complete(_FOLLOWUP_SYSTEM, user).strip()


def interview_prep(cfg: Config, job: Job, llm: LLMClient | None = None,
                   root: str | Path = ".") -> str:
    user = f"{_context(cfg, job, root)}\n\nWrite the interview preparation now."
    return (llm or LLMClient(max_tokens=6000)).complete(_INTERVIEW_SYSTEM, user).strip()
