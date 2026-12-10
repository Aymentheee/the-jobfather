"""Shared helpers for The Jobfather web UI pages.

Streamlit runs the entrypoint (``ui.py``) and every page in ``app_pages/`` as a
standalone script, so whatever they share lives here and is imported absolutely
(``from jobfather.ui_common import ...``).
"""

from __future__ import annotations

import math
import os
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

from jobfather.config import Config
from jobfather.dedup import JobStore
from jobfather.models import Job
from jobfather.scrape_runner import ScrapeManager

CONFIG_PATH = os.environ.get("JOBFATHER_CONFIG", "config.yaml")
ASSETS = Path(__file__).parent / "assets"

# DB status -> French label, in the order filters and badges list them.
STATUS_LABELS = {
    "new": "Nouvelle",
    "scored": "Retenue",
    "prepared": "Préparée",
    "applied": "Candidatée",
    "skipped": "Ignorée",
    "rejected": "Rejetée",
    "error": "Erreur",
}
STATUS_COLORS = ["#6b8fb5", "#b8963e", "#7a9a6b", "#2e8b57", "#9a9890", "#b0aca2", "#c0504d"]

# Only what the native theme (.streamlit/config.toml) can't express: the
# Kapsys-style hero, gold eyebrow/kicker labels, gold borderless stat numbers and
# soft card shadows. Colors inherit the theme so light AND dark modes both work.
_CSS = """
<style>
  header[data-testid="stHeader"] { background: transparent; }

  .jf-eyebrow, .jf-kicker {
    color: #b8963e; font-weight: 700; letter-spacing: .16em; text-transform: uppercase;
  }
  .jf-eyebrow { font-size: .8rem; margin-bottom: 14px; }
  .jf-kicker { font-size: .76rem; margin: 4px 0 -6px; }

  .jf-hero h1 {
    font-size: 2.8rem; font-weight: 800; line-height: 1.05; letter-spacing: -.025em;
    margin: 0; max-width: 20ch; color: inherit;
  }
  .jf-hero h1 .gold { color: #b8963e; }
  .jf-hero p {
    font-size: 1.08rem; line-height: 1.6; margin: 16px 0 4px; max-width: 62ch; opacity: .72;
  }

  div[data-testid="stMetric"] { background: transparent; border: none; box-shadow: none; padding: 2px 0; }
  div[data-testid="stMetricValue"] { color: #b8963e; }
  div[data-testid="stMetricLabel"] p {
    font-weight: 600; font-size: .8rem; text-transform: uppercase; letter-spacing: .06em; opacity: .72;
  }

  div[data-testid="stVerticalBlockBorderWrapper"] { box-shadow: 0 4px 18px rgba(0, 0, 0, .05); }
</style>
"""


def inject_css() -> None:
    st.html(_CSS)


@st.cache_resource
def get_store(db_path: str) -> JobStore:
    return JobStore(db_path)


@st.cache_resource
def get_scrape_manager() -> ScrapeManager:
    """One background scraper per server, so a run survives page changes."""
    return ScrapeManager()


def load_config() -> Config:
    """Load config.yaml, or stop the page with a visible error."""
    try:
        return Config.load(CONFIG_PATH)
    except FileNotFoundError as exc:
        st.error(str(exc), title="Configuration introuvable", icon=":material/error:")
        st.stop()


def hero(eyebrow: str, title_html: str, subtitle: str) -> None:
    """Kapsys-style hero: gold eyebrow, big tight heading, muted subtitle.

    ``title_html`` may wrap the accent words in ``<span class="gold">``.
    """
    st.html(
        '<div class="jf-hero">'
        f'<div class="jf-eyebrow">{escape(eyebrow)}</div>'
        f"<h1>{title_html}</h1>"
        f"<p>{escape(subtitle)}</p>"
        "</div>"
    )


def kicker(text: str) -> None:
    """Small gold uppercase label shown above a section heading."""
    st.html(f'<div class="jf-kicker">{escape(text)}</div>')


def page_header(kicker_text: str, title: str, caption: str | None = None) -> None:
    kicker(kicker_text)
    st.title(title)
    if caption:
        st.caption(caption)


def offers_dataframe(store: JobStore) -> pd.DataFrame:
    return pd.DataFrame(store.list_seen())


def clean(value):
    """pandas turns SQL NULLs into NaN; map them back to None."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return value


def job_from_row(row: dict, default_language: str) -> Job:
    """Rebuild a ``Job`` from a ``seen_jobs`` row (same dedup hash as the stored one)."""
    lang = clean(row.get("language"))
    ext = clean(row.get("external_id"))
    return Job(
        platform=str(clean(row.get("platform")) or "direct"),
        title=str(clean(row.get("title")) or ""),
        company=str(clean(row.get("company")) or ""),
        url=str(clean(row.get("url")) or ""),
        description=str(clean(row.get("description")) or ""),
        location=clean(row.get("location")),
        external_id=None if ext is None else str(ext),
        language=lang if lang in ("fr", "en") else default_language,
    )


def score_of(row: dict) -> int | None:
    s = clean(row.get("score"))
    return None if s is None else int(s)


def track(cfg: Config, job: Job, score: int | None, cv_path: str | None, status: str) -> None:
    """Log an outcome to SQLite (+ Google Sheets when enabled), like the CLI does."""
    from jobfather.cli import _track

    _track(cfg, job, score, cv_path, status)


def prepare_offer(cfg: Config, job: Job, score: int | None) -> None:
    """Tailor a CV + cover letter for one offer and offer both as downloads."""
    from jobfather.cover_letter import generate_cover_message
    from jobfather.cv import generate_cv
    from jobfather.cv.generate import friendly_llm_error

    if len(job.description) < 120:
        st.warning(
            "Description absente ou très courte : le CV sera moins ciblé. Re-scrape "
            "l'offre (option « Ignorer le cache ») pour récupérer son texte.",
            icon=":material/warning:",
        )
    with st.spinner("Génération du CV (tectonic)…"):
        res = generate_cv(job, cfg)
    if not res.ok or res.pdf_path is None:
        st.error(res.message, title="CV non généré", icon=":material/error:")
        track(cfg, job, score, None, "Erreur")
        return
    pdf = Path(res.pdf_path)
    st.success(f"CV prêt : {pdf} ({res.pages} page(s))", icon=":material/check_circle:")
    # on_click="ignore": downloading must not rerun and wipe the generated results.
    st.download_button(
        "Télécharger le CV (PDF)", pdf.read_bytes(), file_name=pdf.name,
        mime="application/pdf", icon=":material/download:", on_click="ignore",
    )

    with st.spinner("Rédaction de la lettre…"):
        try:
            cover = generate_cover_message(job, cfg)
        except Exception as exc:
            cover = None
            st.warning(f"Lettre non générée : {friendly_llm_error(exc)}", icon=":material/warning:")
    if cover:
        st.text_area("Lettre de motivation", cover, height=260)
        st.download_button(
            "Télécharger la lettre (.txt)", cover, file_name=f"cover_{job.company}.txt",
            icon=":material/download:", on_click="ignore",
        )
    track(cfg, job, score, str(pdf), "Préparée")
