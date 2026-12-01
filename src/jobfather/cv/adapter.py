"""LLM adaptation of master_cv.tex for one offer (strict anti-hallucination)."""

from __future__ import annotations

import re

from ..llm import LLMClient
from ..models import Job

_SYSTEM = r"""You are an expert LaTeX resume editor.

You are given: (1) a MASTER LaTeX CV template, (2) the candidate's full knowledge
base as YAML, (3) a job offer. You output a SINGLE adapted LaTeX document tailored
to the offer.

ABSOLUTE RULES — violating any of these is a critical failure:
1. ANTI-HALLUCINATION: use ONLY facts present in the YAML knowledge base. Never
   invent or embellish skills, degrees, employers, dates, metrics or experiences.
   You may rephrase, translate, reorder and SELECT the most relevant items, and
   drop irrelevant ones, but you must not add anything that is not in the YAML.
2. XeTeX/Tectonic ONLY: never introduce pdfLaTeX-only primitives such as
   \input{glyphtounicode} or \pdfgentounicode=1, nor the `px` length unit.
3. Keep the template's preamble, custom commands, packages, colors and overall
   visual structure intact. Change CONTENT (which experiences/projects/skills are
   shown, their wording, the summary, the headline/subtitle), not the design.
4. Tailor to the offer: pick the experiences, projects and skills from the YAML
   that best match the offer; rewrite the summary and the headline line to target
   this exact role. Write everything in the OFFER'S LANGUAGE.
5. Keep it to ONE page. Prefer fewer, highly relevant bullets.
6. Output ONLY the LaTeX source — no explanations, no Markdown fences."""


class CVAdapter:
    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    def adapt(
        self,
        job: Job,
        profile_yaml: str,
        master_tex: str,
        feedback: str | None = None,
    ) -> str:
        """Return adapted LaTeX. ``feedback`` steers a correction retry."""
        user = (
            f"=== JOB OFFER (language: {job.language or 'unknown'}) ===\n"
            f"Title: {job.title}\nCompany: {job.company}\n"
            f"Location: {job.location or 'N/A'}\n"
            f"Description:\n{job.description[:5000]}\n\n"
            "=== CANDIDATE KNOWLEDGE BASE (YAML — the ONLY allowed source of facts) ===\n"
            f"{profile_yaml}\n\n"
            "=== MASTER LaTeX TEMPLATE (adapt this) ===\n"
            f"{master_tex}\n"
        )
        if feedback:
            user += (
                "\n=== CORRECTION REQUIRED ===\n"
                f"{feedback}\n"
                "Return the full corrected LaTeX document, still obeying every rule."
            )
        raw = self.llm.complete(_SYSTEM, user)
        return _strip_fences(raw)


def _strip_fences(text: str) -> str:
    """Remove ```latex / ``` fences the model may wrap the source in."""
    text = text.strip()
    m = re.search(r"```(?:latex|tex)?\s*(.*?)\s*```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return text
