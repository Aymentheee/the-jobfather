"""Application form filling (human-in-the-loop by default).

Greenhouse, Lever and Ashby forms are filled deterministically (``filler.py``, no
LLM). Any other form falls back to the browser-use agent below.

browser-use flow per offer:
  1. Agent opens the offer, fills every field from the candidate data, uploads the
     generated CV PDF and pastes the cover message — but STOPS before submitting.
  2. Unless ``application.auto_submit`` is true, we pause in the terminal
     ([Enter] = send, s = skip).
  3. On send, a second short agent step clicks the final Submit/Apply button.

browser-use 1.0 is Chromium/Chrome only. To reuse a logged-in session, prefer
``browser.cdp_url`` (a browser started with --remote-debugging-port) or a
``user_data_dir``. Firefox is not supported by browser-use 1.0.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..models import Job
from ..profiles import load_profile

# status strings mirror the Google Sheets log (Module 4)
SENT = "Envoyée"
SKIPPED = "Ignorée"
ERROR = "Erreur"


@dataclass
class ApplyResult:
    status: str          # Envoyée | Ignorée | Erreur
    message: str = ""


def _build_agent_llm():
    """browser-use LLM wrapper from LLM_MODEL/.env (Gemini by default)."""
    model = os.getenv("LLM_MODEL", "gemini/gemini-flash-lite-latest")
    provider, _, name = model.partition("/")
    if provider == "gemini" or not name:
        from browser_use.llm import ChatGoogle

        return ChatGoogle(
            model=name or "gemini-flash-lite-latest",
            api_key=os.getenv("GEMINI_API_KEY"),
        )
    # openai-compatible providers (openai / openrouter / deepseek)
    from browser_use.llm import ChatOpenAI

    return ChatOpenAI(
        model=name or model,
        api_key=(
            os.getenv("OPENAI_API_KEY")
            or os.getenv("OPENROUTER_API_KEY")
            or os.getenv("DEEPSEEK_API_KEY")
        ),
        base_url=os.getenv("OPENAI_BASE_URL"),
    )


def _build_browser(cfg: Config):
    """Construct a browser-use Browser reusing the user's logged-in session."""
    from browser_use import Browser

    b = cfg.browser
    if b.cdp_url:
        return Browser(cdp_url=b.cdp_url, keep_alive=True)
    if b.engine == "firefox":
        raise RuntimeError(
            "browser-use 1.0 does not support Firefox. Use engine: chrome / chromium, "
            "or start a Chromium-based browser with --remote-debugging-port and set "
            "browser.cdp_url in config.yaml."
        )
    kwargs: dict = {"kind": "chromium", "headless": b.headless, "keep_alive": True}
    if b.user_data_dir:
        udd = Path(b.user_data_dir).expanduser()
        if not udd.exists():
            raise RuntimeError(
                f"browser.user_data_dir '{b.user_data_dir}' does not exist "
                "(still the example placeholder?). Either set browser.cdp_url to "
                "'http://localhost:9222' to use a running browser (recommended), or "
                "point user_data_dir at a real Chrome profile directory."
            )
        kwargs["user_data_dir"] = str(udd)
    return Browser(**kwargs)


def _candidate_block(cfg: Config, language: str) -> str:
    p = load_profile(language)
    info = p.get("personal_info", {})
    prefs = p.get("search_preferences", {})
    lines = [f"{k}: {v}" for k, v in info.items() if v]
    if prefs.get("availability"):
        lines.append("availability: " + "; ".join(prefs["availability"]))
    if prefs.get("duration"):
        lines.append(f"duration: {prefs['duration']}")
    return "\n".join(lines)


async def _close(browser) -> None:
    for meth in ("kill", "stop", "close"):
        fn = getattr(browser, meth, None)
        if fn:
            try:
                res = fn()
                if asyncio.iscoroutine(res):
                    await res
                return
            except Exception:
                continue


def _fill_task(job: Job, cv_pdf: str, cover: str, candidate: str) -> str:
    return (
        f"Open this job application page: {job.url}\n\n"
        "Goal: fill in the whole application form on behalf of the candidate, but "
        "DO NOT submit it.\n\n"
        f"CANDIDATE DATA (use exactly these values):\n{candidate}\n\n"
        f"CV / RESUME FILE to upload when a file/CV/resume field is present:\n{cv_pdf}\n\n"
        "COVER MESSAGE to paste if there is a motivation letter / message / 'why you' "
        f"text area (do not alter it):\n\"\"\"\n{cover}\n\"\"\"\n\n"
        "INSTRUCTIONS:\n"
        "- Click 'Apply' if needed to reveal the form.\n"
        "- Fill every text field, dropdown and checkbox with the candidate data.\n"
        "- Upload the CV file in the resume/CV field.\n"
        "- Paste the cover message in the relevant text area if one exists.\n"
        "- If a required field has no matching candidate data, leave it and note it.\n"
        "- CRITICAL: do NOT click the final 'Submit', 'Send application' or 'Apply "
        "now' button. Stop once the form is completely filled and ready for review.\n"
        "- When done, briefly report which fields you filled and anything left blank."
    )


_SUBMIT_TASK = (
    "The application form is already filled and reviewed. Now click the final "
    "'Submit' / 'Send application' / 'Apply' button to submit it, then confirm it "
    "was submitted (look for a success/confirmation message)."
)


async def _apply_async(
    job: Job, cv_pdf: str, cover: str, cfg: Config
) -> ApplyResult:
    from browser_use import Agent

    language = job.language or cfg.default_language
    candidate = _candidate_block(cfg, language)
    llm = _build_agent_llm()
    browser = _build_browser(cfg)

    try:
        fill_agent = Agent(
            task=_fill_task(job, cv_pdf, cover, candidate),
            llm=llm,
            browser=browser,
        )
        await fill_agent.run(max_steps=40)

        if cfg.application.auto_submit:
            do_submit = True
        else:
            print(
                f"\n>>> Form filled for: {job.title} @ {job.company}\n"
                ">>> Review it in the browser, then press [Enter] to SUBMIT, "
                "or type 's' + [Enter] to SKIP."
            )
            answer = await asyncio.to_thread(input, ">>> ")
            do_submit = answer.strip().lower() != "s"

        if not do_submit:
            return ApplyResult(SKIPPED, "Skipped before submit by user.")

        submit_agent = Agent(task=_SUBMIT_TASK, llm=llm, browser=browser)
        await submit_agent.run(max_steps=10)
        return ApplyResult(SENT, "Submitted.")
    except Exception as exc:
        return ApplyResult(ERROR, f"{type(exc).__name__}: {exc}")
    finally:
        await _close(browser)


_CONFIRMATION = re.compile(r"thank you|thanks for applying|application (has been )?"
                           r"(received|submitted)|merci|candidature (a été )?(envoyée|reçue)",
                           re.I)


def form_for(job: Job, cfg: Config) -> tuple[str, str] | None:
    """(ats, form URL) when a deterministic filler supports this offer's form."""
    from .filler import application_url

    token = next((c.token for c in cfg.sources.company_boards.companies
                  if c.name == job.company and c.ats.lower() == job.platform), None)
    return application_url(job.url, job.platform, job.external_id, token)


def _apply_with_filler(job: Job, form: tuple[str, str], cv_pdf: str, cover: str,
                       cfg: Config) -> ApplyResult:
    """Greenhouse/Lever/Ashby: fill without an LLM, then confirm before submitting."""
    from .filler import Candidate, browser_page, fill_form, submit

    ats, url = form
    cand = Candidate.from_profile(load_profile(job.language or cfg.default_language))
    with browser_page(cfg, keep_open=True) as page:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        report = fill_form(page, ats, cand, cv_pdf, cover)
        print(f"\n>>> {ats} form filled: {', '.join(report.filled) or 'nothing'}")
        if report.missing_required:
            print(">>> Still required (fill them in the browser): "
                  + "; ".join(report.missing_required))
        if not cfg.application.auto_submit:
            print(">>> Review the form, then press [Enter] to SUBMIT, or 's' + [Enter] to SKIP.")
            if input(">>> ").strip().lower() == "s":
                return ApplyResult(SKIPPED, "Skipped before submit by user.")
        if not submit(page):
            return ApplyResult(ERROR, "Submit button not found — submit it in the browser.")
        try:
            page.get_by_text(_CONFIRMATION).first.wait_for(timeout=20000)
            return ApplyResult(SENT, "Submitted (confirmation shown).")
        except Exception:
            return ApplyResult(SENT, "Submit clicked; no confirmation detected (captcha or "
                                     "missing field?) — check the browser tab.")


def apply_to_job(job: Job, cv_pdf: str, cover: str, cfg: Config) -> ApplyResult:
    """Synchronous entry point used by the CLI: the deterministic filler for
    Greenhouse/Lever/Ashby forms (no LLM tokens), the browser-use agent otherwise."""
    cv_path = Path(cv_pdf).expanduser().resolve()
    if not cv_path.exists():
        return ApplyResult(ERROR, f"CV PDF not found: {cv_pdf}")
    form = form_for(job, cfg)
    if form:
        try:
            return _apply_with_filler(job, form, str(cv_path), cover, cfg)
        except Exception as exc:
            return ApplyResult(ERROR, f"{type(exc).__name__}: {exc}")
    # Pass an ABSOLUTE path: the browser-use agent runs from its own workspace dir,
    # so a relative "output/..." path would not resolve for the file upload.
    return asyncio.run(_apply_async(job, str(cv_path), cover, cfg))
