"""Orchestrate CV generation: adapt → compile → auto-correct until it fits."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..config import Config
from ..llm import LLMClient
from ..models import Job
from ..profiles import load_profile_text
from .adapter import CVAdapter
from .compiler import CompileResult, compile_tex


@dataclass
class CVResult:
    ok: bool
    pdf_path: Path | None
    tex_path: Path | None
    pages: int
    attempts: int
    message: str


def _slug(value: str) -> str:
    """Filesystem-safe ASCII slug for the company name."""
    norm = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    norm = re.sub(r"[^A-Za-z0-9]+", "_", norm).strip("_").lower()
    return norm or "company"


def restore_bold(master: str, tex: str) -> str:
    """Put back the bold the master template uses, should the LLM drop it.

    - Item labels: when the master writes ``\\item[\\textbf{Label}]``, any bare
      ``\\item[Label]`` in the adapted CV gets its ``\\textbf`` back.
    - Headings: an entry the master shows as ``\\headingBf{Title}{...}`` stays bold
      even if the adapted CV turned it into ``\\heading`` / ``\\headingIt``.
    """
    if re.search(r"\\item\[\\textbf\{", master):
        tex = re.sub(r"\\item\[(?!\\textbf\{)([^\]\n]+)\]", r"\\item[\\textbf{\1}]", tex)
    bold_titles = set(re.findall(r"\\headingBf\{([^{}#]*)\}", master))
    if bold_titles:
        tex = re.sub(r"\\heading(?:It)?\{([^{}#]*)\}",
                     lambda m: (f"\\headingBf{{{m.group(1)}}}" if m.group(1) in bold_titles
                                else m.group(0)), tex)
    return tex


def friendly_llm_error(exc: Exception) -> str:
    """Turn a raw LLM/network exception into a short, actionable message."""
    s = str(exc)
    markers = ("name resolution", "APIConnectionError", "ConnectError",
               "timed out", "Timeout", "Connection", "Max retries")
    if any(m in s for m in markers):
        return "LLM/network unavailable (check your internet connection), then retry."
    if "RateLimit" in s or "429" in s:
        return "LLM rate limit reached — wait a moment or switch model in .env."
    return f"LLM call failed: {type(exc).__name__}: {s[:160]}"


def generate_cv(
    job: Job,
    cfg: Config,
    llm: LLMClient | None = None,
    root: str | Path = ".",
) -> CVResult:
    """Produce ``output/cv_<company>_<date>.pdf`` tailored to ``job``.

    Loads the profile matching the offer language, asks the LLM to adapt the
    master template, compiles with tectonic, and loops (feeding the compile log
    or the page overflow back to the LLM) up to ``cv.max_fix_attempts`` times.
    """
    adapter = CVAdapter(llm)
    language = job.language or cfg.default_language
    profile_yaml = load_profile_text(language, root)
    master_tex = Path(root, cfg.cv.master_template).read_text(encoding="utf-8")

    stem = f"cv_{_slug(job.company)}_{date.today().isoformat()}"
    feedback: str | None = None
    last: CompileResult | None = None

    for attempt in range(1, cfg.cv.max_fix_attempts + 2):  # first try + N fixes
        try:
            tex = adapter.adapt(job, profile_yaml, master_tex, feedback)
        except Exception as exc:  # network / API / provider error
            return CVResult(
                ok=False, pdf_path=None, tex_path=None, pages=0,
                attempts=attempt, message=friendly_llm_error(exc),
            )
        result = compile_tex(restore_bold(master_tex, tex), stem, cfg.cv.output_dir)
        last = result

        if not result.ok:
            feedback = (
                "The LaTeX failed to compile with tectonic (XeTeX). Fix the error "
                "below without changing the design or inventing content:\n"
                f"{result.log[-1500:]}"
            )
            continue

        if result.pages > cfg.cv.max_pages:
            feedback = (
                f"The PDF is {result.pages} pages but must be at most "
                f"{cfg.cv.max_pages}. Shorten it: drop the least relevant bullets, "
                "projects or sections, and tighten wording. Do not shrink fonts or "
                "change the design."
            )
            continue

        return CVResult(
            ok=True,
            pdf_path=result.pdf_path,
            tex_path=result.tex_path,
            pages=result.pages,
            attempts=attempt,
            message=f"OK ({result.pages} page(s), {attempt} attempt(s))",
        )

    return CVResult(
        ok=False,
        pdf_path=last.pdf_path if last else None,
        tex_path=last.tex_path if last else None,
        pages=last.pages if last else 0,
        attempts=cfg.cv.max_fix_attempts + 1,
        message=(
            "Could not produce a compliant CV within the attempt budget. "
            f"Last log:\n{last.log[-800:] if last else 'n/a'}"
        ),
    )
