"""Scraper — collect new offers from every enabled source and score them.

The work runs on a background thread (``scrape_runner``), so navigating to
another page does not interrupt it; this page only starts runs and polls them.
"""

from __future__ import annotations

import streamlit as st

from jobfather.ui_common import (
    CONFIG_PATH,
    feature_cards,
    get_scrape_manager,
    get_store,
    load_config,
    page_header,
    section,
)

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
manager = get_scrape_manager()
src = cfg.sources

page_header(
    "Collecte",
    'Scraper de <span class="gold">nouvelles offres.</span>',
    f"Mots-clés : {', '.join(cfg.search.keywords) or '—'} · domaines : "
    f"{', '.join(cfg.search.target_domains) or '—'}. Le scraping tourne en arrière-plan : "
    "tu peux changer de page.",
)

# ---- Source cards (Kapsys "features" grid) ---------------------------------
n_countries = len(cfg.location.effective_countries()) or 1
n_boards = len(src.company_boards.companies) if src.company_boards.enabled else 0
off = "Désactivé dans config.yaml."
feature_cards([
    ("globe", "LinkedIn & Indeed",
     f"Recherche par mot-clé dans {n_countries} pays via python-jobspy." if src.jobspy.enabled
     else off, src.jobspy.enabled),
    ("building", "Career boards",
     f"Toutes les offres de {n_boards} grands groupes (Greenhouse, Lever, SmartRecruiters, "
     "Ashby, Workable, Workday), filtrées par pays et par métier." if n_boards else off,
     bool(n_boards)),
    ("trees", "Welcome to the Jungle",
     "Scraper Playwright dédié aux offres francophones." if src.wttj.enabled else off,
     src.wttj.enabled),
])

with st.expander("Ajouter une grande entreprise", icon=":material/add_business:"):
    st.caption("Cherche son career board sur Greenhouse, Lever, SmartRecruiters, Ashby et "
               "Workable, puis ajoute-le à config.yaml (une ligne, tes commentaires sont gardés). "
               "Pour une entreprise sur Workday, colle l'adresse de son site carrières "
               "(…myworkdayjobs.com/…).")
    with (st.form("discover", border=False),
          st.container(horizontal=True, vertical_alignment="bottom")):
        company = st.text_input("Entreprise ou adresse Workday", placeholder="ex. Lalamove")
        searched = st.form_submit_button("Chercher", icon=":material/search:")
    if searched and company.strip():
        from jobfather.boards import discover

        with st.spinner(f"Recherche du board de « {company} »…"):
            st.session_state["discovered"] = (company.strip(), discover(company.strip(), cfg))
    if found := st.session_state.get("discovered"):
        name, boards = found
        if not boards:
            st.caption(f"Aucun board public trouvé pour « {name} ». S'il est sur Workday, colle "
                       "l'adresse de son site carrières ; sinon c'est un site maison.")
        for b in boards:
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown(f"**{b.ats}** · `{b.token}` — {b.total} offres, "
                            f"**{b.matches}** pertinentes (pays + métier)")
                if st.button("Ajouter", key=f"add-{b.ats}-{b.token}", icon=":material/add:"):
                    from jobfather.boards import add_board, company_name

                    label = company_name(name)
                    added = add_board(CONFIG_PATH, label, b.ats, b.token)
                    st.toast(f"{label} ajouté aux career boards." if added
                             else f"{label} est déjà configuré.", icon=":material/check:")
                    st.session_state.pop("discovered", None)
                    st.rerun()

# ---- Scrape form -----------------------------------------------------------
section("Lancer", "Nouvelle collecte.", left=True)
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
                                   icon=":material/travel_explore:", key="jf-btn-scrape")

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
        summary += (f" · {run.kept} retenues · {run.rejected} rejetées "
                    f"(dont {run.triaged} par le tri rapide) · {run.llm_calls} appels IA "
                    f"pour {run.new} offres")
        if run.reused:
            summary += f" · {run.reused} verdicts réutilisés"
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

# ---- History (UI runs and daily `jobfather watch`) --------------------------------
history = store.list_scrape_runs(limit=20)
if history:
    section("Historique", "Dernières collectes.", left=True)
    st.dataframe(
        history,
        hide_index=True,
        column_order=["finished_at", "origin", "state", "collected", "new", "kept",
                      "rejected", "triaged", "llm_calls", "errored", "errors"],
        column_config={
            "finished_at": st.column_config.TextColumn("Terminée"),
            "origin": st.column_config.TextColumn("Origine"),
            "state": st.column_config.TextColumn("État"),
            "collected": st.column_config.NumberColumn("Collectées"),
            "new": st.column_config.NumberColumn("Nouvelles"),
            "kept": st.column_config.NumberColumn("Retenues"),
            "rejected": st.column_config.NumberColumn("Rejetées"),
            "triaged": st.column_config.NumberColumn("Dont tri rapide"),
            "llm_calls": st.column_config.NumberColumn("Appels IA"),
            "errored": st.column_config.NumberColumn("Non scorées"),
            "errors": st.column_config.TextColumn("Sources en échec"),
        },
        alt="Historique des 20 dernières collectes avec leurs résultats",
    )
