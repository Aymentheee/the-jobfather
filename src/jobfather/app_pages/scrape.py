"""Scraper — collect new offers from every enabled source and score them.

The work runs on a background thread (``scrape_runner``), so navigating to
another page does not interrupt it; this page only starts runs and polls them.
"""

from __future__ import annotations

import streamlit as st

from jobfather.ui_common import get_scrape_manager, get_store, kicker, load_config, page_header

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
manager = get_scrape_manager()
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
     f"Toutes les offres de {n_boards} grands groupes (Greenhouse, Lever, SmartRecruiters, "
     "Ashby, Workable), filtrées par pays et par métier." if n_boards
     else "Désactivé dans config.yaml."),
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
busy = manager.current is not None and manager.current.running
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
    launch = st.form_submit_button("Lancer le scraping", type="primary", disabled=busy,
                                   icon=":material/travel_explore:")

if launch and not busy:
    manager.start(cfg, store, use_llm=use_llm, fresh=fresh, delay=delay,
                  extra_urls=[extra_url.strip()] if extra_url.strip() else [])
    st.rerun()  # rerun so the status panel below starts polling


# ---- Live status (polls the background run) ---------------------------------
@st.fragment(run_every="1.5s" if busy else None)
def run_panel() -> None:
    run = manager.current
    if run is None:
        return
    if run.running:
        st.session_state["scrape_polling"] = True
        with st.status(run.phase, state="running", expanded=True):
            if run.to_score:
                st.progress(run.scored / run.to_score,
                            text=f"Scoring IA : {run.scored}/{run.to_score}")
            if run.collected:
                st.caption(f"{run.collected} collectées · {run.new} nouvelles après déduplication")
            st.caption(f"Démarré à {run.started_at:%H:%M:%S}. Tu peux changer de page : "
                       "le scraping continue en arrière-plan.")
            st.button("Arrêter", icon=":material/stop_circle:", on_click=run.request_stop,
                      disabled=run.stop_requested())
        return
    if st.session_state.pop("scrape_polling", False):
        st.rerun()  # just finished: full rerun re-enables the form and stops polling

    if run.finished_at is None:  # worker is between "state" and "finished_at" writes
        return
    took =int((run.finished_at - run.started_at).total_seconds())
    summary = f"{run.collected} collectées · {run.new} nouvelles"
    if run.use_llm:
        summary += f" · {run.kept} retenues · {run.rejected} rejetées"
    when = f"{run.finished_at:%H:%M} ({took // 60} min {took % 60:02d} s)"
    if run.state == "error":
        st.error(run.error or "Erreur inconnue", title=f"Scraping en erreur — {when}",
                 icon=":material/error:")
        return
    title = "Scraping arrêté" if run.state == "stopped" else "Scraping terminé"
    st.success(summary, title=f"{title} — {when}", icon=":material/check_circle:")
    if run.errored:
        st.warning(f"{run.errored} offres non scorées (réseau/quota). Elles seront re-tentées "
                   "au prochain scraping ; augmente le délai si ça se répète.",
                   icon=":material/warning:")
    for e in run.source_errors:
        st.warning(e, title="Source en échec", icon=":material/warning:")
    st.page_link("app_pages/offers.py", label="Voir les offres", icon=":material/arrow_forward:")


run_panel()
