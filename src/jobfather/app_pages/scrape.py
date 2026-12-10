"""Scraper — collect new offers from every enabled source and score them."""

from __future__ import annotations

import streamlit as st

from jobfather.pipeline import collect_offers, dedup_new, score_and_store
from jobfather.scoring import detect_language
from jobfather.ui_common import get_store, kicker, load_config, page_header

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
src = cfg.sources

page_header(
    "Collecte",
    "Scraper de nouvelles offres",
    f"Mots-clés : {', '.join(cfg.search.keywords) or '—'} · domaines : "
    f"{', '.join(cfg.search.target_domains) or '—'}",
)

# ---- Source cards (Kapsys "features" grid) ---------------------------------
kicker("Sources activées")
n_countries = len(cfg.location.countries) or 1
n_boards = len(src.company_boards.companies) if src.company_boards.enabled else 0
cards = [
    (":material/public:", "LinkedIn & Indeed",
     f"Recherche par mot-clé dans {n_countries} pays via python-jobspy." if src.jobspy.enabled
     else "Désactivé dans config.yaml."),
    (":material/apartment:", "Career boards",
     f"API publiques Greenhouse, Lever et SmartRecruiters de {n_boards} grands groupes."
     if n_boards else "Désactivé dans config.yaml."),
    (":material/forest:", "Welcome to the Jungle",
     "Scraper Playwright dédié." if src.wttj.enabled else "Désactivé dans config.yaml."),
]
cols = st.columns(len(cards))
for col, (icon, title, text) in zip(cols, cards):
    with col.container(border=True, height="stretch"):
        st.markdown(f"### :primary[{icon}] {title}")
        st.caption(text)

# ---- Scrape form -----------------------------------------------------------
kicker("Lancer")
with st.form("scrape"):
    c1, c2 = st.columns(2)
    with c1:
        use_llm = st.toggle("Scorer avec l'IA (0-100)", value=True)
        fresh = st.checkbox("Ignorer le cache (re-scraper tout)", value=False)
    with c2:
        delay = st.number_input("Délai entre appels IA (s)", 0.0, 10.0, 4.0, 0.5,
                                help="Espace les appels pour rester sous le quota gratuit (429).")
    extra_url = st.text_input("URL carrière directe (optionnel)",
                              placeholder="https://job-boards.greenhouse.io/...")
    launch = st.form_submit_button("Lancer le scraping", type="primary",
                                   icon=":material/travel_explore:")

if launch:
    extra = [extra_url.strip()] if extra_url.strip() else []
    with st.spinner("Collecte des offres (jobspy / career boards / WTTJ / URL)…"):
        jobs, errors = collect_offers(cfg, extra)
    for e in errors:
        st.warning(e, title="Source en échec", icon=":material/warning:")
    new_jobs = dedup_new(jobs, store, fresh=fresh)
    st.caption(f"{len(jobs)} collectées · {len(new_jobs)} nouvelles après déduplication.")

    if new_jobs and not use_llm:
        for job in new_jobs:
            job.language = detect_language(job, cfg.default_language)
            store.upsert_job(job, status="new")
        st.success(f"{len(new_jobs)} offres enregistrées (sans scoring IA).",
                   icon=":material/check_circle:")
    elif new_jobs:
        bar = st.progress(0.0, text="Scoring IA…")

        def _progress(i: int, n: int) -> None:
            bar.progress(i / n, text=f"Scoring IA… {i}/{n}")

        result = score_and_store(cfg, new_jobs, store, delay=delay, on_progress=_progress)
        bar.empty()
        msg = f"{len(result['kept'])} retenues · {result['rejected']} rejetées"
        if result["errored"]:
            msg += (f" · {result['errored']} non scorées (réseau/quota) — elles seront "
                    "re-tentées au prochain scraping ; augmente le délai.")
        st.success(msg, title="Scraping terminé", icon=":material/check_circle:")
    st.page_link("app_pages/offers.py", label="Voir les offres", icon=":material/arrow_forward:")
