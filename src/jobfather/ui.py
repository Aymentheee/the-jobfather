"""The Jobfather — local web UI for scraping and browsing job offers.

Launch with:  jobfather ui       (or: streamlit run src/jobfather/ui.py)
Reads the config path from the JOBFATHER_CONFIG env var (default: config.yaml).
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import streamlit as st

# Absolute imports: Streamlit runs this file as a standalone script (__main__),
# so relative imports would fail. The `jobfather` package is installed in the env.
from jobfather.config import Config
from jobfather.dedup import JobStore
from jobfather.models import Job
from jobfather.pipeline import collect_offers, dedup_new, score_and_store
from jobfather.scoring import detect_language

st.set_page_config(page_title="The Jobfather", page_icon="🎬", layout="wide")

CONFIG_PATH = os.environ.get("JOBFATHER_CONFIG", "config.yaml")


@st.cache_resource
def _store(db_path: str) -> JobStore:
    return JobStore(db_path)


def _load_config() -> Config | None:
    try:
        return Config.load(CONFIG_PATH)
    except FileNotFoundError as exc:
        st.error(str(exc))
        return None


def _run_scrape(cfg: Config, store: JobStore, use_llm: bool, fresh: bool,
                delay: float, extra_url: str) -> None:
    extra = [extra_url.strip()] if extra_url.strip() else []
    with st.spinner("Collecte des offres (jobspy / WTTJ / URL)…"):
        jobs, errors = collect_offers(cfg, extra)
    for e in errors:
        st.warning(f"Source: {e}")
    new_jobs = dedup_new(jobs, store, fresh=fresh)
    st.info(f"{len(jobs)} collectées · {len(new_jobs)} nouvelles après déduplication.")

    if not new_jobs:
        return

    if not use_llm:
        for job in new_jobs:
            job.language = detect_language(job, cfg.default_language)
            store.upsert_job(job, status="new")
        st.success(f"{len(new_jobs)} offres enregistrées (sans scoring IA).")
        return

    bar = st.progress(0.0, text="Scoring IA…")
    result = score_and_store(
        cfg, new_jobs, store, delay=delay,
        on_progress=lambda i, n: bar.progress(i / n, text=f"Scoring IA… {i}/{n}"),
    )
    bar.empty()
    msg = f"✅ {len(result['kept'])} retenues · {result['rejected']} rejetées"
    if result["errored"]:
        msg += f" · ⚠️ {result['errored']} non scorées (réseau/quota — réessaie avec un délai)"
    st.success(msg)


def _offers_dataframe(store: JobStore) -> pd.DataFrame:
    rows = store.list_seen()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    keep = ["score", "language", "title", "company", "platform", "status",
            "location", "url", "first_seen"]
    df = df[[c for c in keep if c in df.columns]]
    return df


_CSS = """
<style>
  /* ---- palette ---- */
  :root { --jf-blue:#2563EB; --jf-blue-soft:#60A5FA; --jf-line:#DBEAFE; }

  /* clean up Streamlit chrome */
  #MainMenu, footer {visibility: hidden;}
  header[data-testid="stHeader"] {background: transparent;}
  .block-container {padding-top: 1.6rem; max-width: 1200px;}

  /* soft light-blue page background */
  .stApp {
    background: linear-gradient(180deg, #EFF6FF 0%, #F7FAFF 38%, #FFFFFF 100%);
  }

  /* hero banner */
  .jf-hero {
    background: linear-gradient(120deg, #60A5FA 0%, #2563EB 100%);
    color: #fff; padding: 22px 28px; border-radius: 18px; margin-bottom: 20px;
    box-shadow: 0 10px 28px rgba(37,99,235,.22);
  }
  .jf-hero h1 {margin: 0; font-size: 1.7rem; font-weight: 700; letter-spacing:-.01em;}
  .jf-hero p  {margin: 6px 0 0; opacity: .92; font-size: .97rem;}

  /* KPI metric cards */
  div[data-testid="stMetric"] {
    background: #fff; border: 1px solid var(--jf-line); border-radius: 16px;
    padding: 16px 18px; box-shadow: 0 2px 10px rgba(37,99,235,.06);
  }
  div[data-testid="stMetricValue"] {color: var(--jf-blue); font-weight: 700;}

  /* buttons */
  .stButton > button, .stDownloadButton > button {
    border-radius: 11px; border: 1px solid var(--jf-line); font-weight: 600;
  }

  /* sidebar */
  section[data-testid="stSidebar"] {
    background: #EAF2FF; border-right: 1px solid var(--jf-line);
  }

  /* table card */
  div[data-testid="stDataFrame"] {
    border: 1px solid var(--jf-line); border-radius: 14px; overflow: hidden;
    box-shadow: 0 2px 10px rgba(37,99,235,.05);
  }

  /* inputs rounder */
  div[data-baseweb="select"] > div, .stTextInput input, .stNumberInput input {
    border-radius: 10px !important;
  }
</style>
"""


def _inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def _hero() -> None:
    st.markdown(
        '<div class="jf-hero">'
        "<h1>🎬 The Jobfather</h1>"
        "<p>Trouvez, filtrez et préparez vos candidatures — proprement.</p>"
        "</div>",
        unsafe_allow_html=True,
    )


def _metrics(store: JobStore) -> None:
    counts = store.status_counts()
    total = sum(counts.values())
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Offres en base", total)
    c2.metric("Retenues", counts.get("scored", 0))
    c3.metric("Préparées", counts.get("prepared", 0))
    c4.metric("Candidatées", counts.get("applied", 0))


def main() -> None:
    _inject_css()
    _hero()

    cfg = _load_config()
    if cfg is None:
        st.stop()
    store = _store(cfg.tracking.sqlite.db_path)
    _metrics(store)

    # ---- Sidebar: scraping controls ----
    with st.sidebar:
        st.header("🔄 Scraper")
        st.caption(f"Config : `{CONFIG_PATH}` · mots-clés : "
                   f"{', '.join(cfg.search.keywords) or '—'}")
        use_llm = st.toggle("Scorer avec l'IA (0-100)", value=True)
        delay = st.number_input("Délai entre appels IA (s)", 0.0, 10.0, 0.0, 0.5,
                                help="Augmente si tu touches les quotas (429).")
        fresh = st.checkbox("Ignorer le cache (re-scraper tout)", value=False)
        extra_url = st.text_input("URL carrière directe (optionnel)",
                                  placeholder="https://job-boards.greenhouse.io/...")
        if st.button("Lancer le scraping", type="primary", width="stretch"):
            _run_scrape(cfg, store, use_llm, fresh, delay, extra_url)

        st.divider()
        counts = store.status_counts()
        st.caption("En base : " + " · ".join(f"{k}: {v}" for k, v in counts.items())
                   if counts else "Base vide.")

    # ---- Main: filters + table ----
    df = _offers_dataframe(store)
    if df.empty:
        st.info("Aucune offre en base. Lance un scraping depuis la barre latérale.")
        return

    c1, c2, c3, c4 = st.columns([1, 1, 1, 2])
    with c1:
        min_score = st.slider("Score min", 0, 100, 0)
    with c2:
        platforms = st.multiselect("Plateforme", sorted(df["platform"].dropna().unique()))
    with c3:
        statuses = st.multiselect("Statut", sorted(df["status"].dropna().unique()))
    with c4:
        search = st.text_input("Recherche (titre / entreprise)")

    view = df.copy()
    if "score" in view:
        view = view[(view["score"].fillna(-1) >= min_score) | (min_score == 0)]
    if platforms:
        view = view[view["platform"].isin(platforms)]
    if statuses:
        view = view[view["status"].isin(statuses)]
    if search:
        s = search.lower()
        mask = (view["title"].fillna("").str.lower().str.contains(s)
                | view["company"].fillna("").str.lower().str.contains(s))
        view = view[mask]

    st.markdown(f"**{len(view)}** offre(s) affichée(s)")
    st.dataframe(
        view,
        width="stretch",
        hide_index=True,
        column_config={
            "url": st.column_config.LinkColumn("Lien", display_text="ouvrir ↗"),
            "score": st.column_config.NumberColumn("Score", format="%d"),
            "language": st.column_config.TextColumn("Lang", width="small"),
            "first_seen": st.column_config.TextColumn("Vu le"),
        },
    )

    _prepare_section(cfg, view)


def _prepare_section(cfg: Config, view: pd.DataFrame) -> None:
    """Optional: tailor a CV + cover letter for one listed offer (free, no browser)."""
    st.divider()
    st.subheader("✍️ Préparer une candidature (CV + lettre, sans navigateur)")
    if view.empty:
        return
    labels = {f"{r.title} @ {r.company}": r for r in view.itertuples()}
    choice = st.selectbox("Offre", list(labels.keys()))
    if st.button("Générer le CV + la lettre"):
        row = labels[choice]
        job = Job(
            platform=str(row.platform), title=str(row.title), company=str(row.company),
            url=str(row.url), description="",
            language=(str(row.language) if str(row.language) in ("fr", "en") else None),
        )
        job.language = job.language or cfg.default_language
        from jobfather.cover_letter import generate_cover_message
        from jobfather.cv import generate_cv

        with st.spinner("Génération du CV (tectonic)…"):
            res = generate_cv(job, cfg)
        if not res.ok:
            st.error(f"CV: {res.message}")
            return
        st.success(f"CV prêt : {res.pdf_path} ({res.pages} page(s))")
        with open(res.pdf_path, "rb") as f:
            st.download_button("⬇️ Télécharger le CV (PDF)", f.read(),
                               file_name=Path(res.pdf_path).name, mime="application/pdf")
        with st.spinner("Rédaction de la lettre…"):
            try:
                cover = generate_cover_message(job, cfg)
                st.text_area("Lettre de motivation", cover, height=260)
                st.download_button("⬇️ Télécharger la lettre (.txt)", cover,
                                   file_name=f"cover_{row.company}.txt")
            except Exception as exc:
                st.warning(f"Lettre non générée : {exc}")


main()
