"""The Jobfather — local web UI (multipage Streamlit app).

Launch with:  jobfather ui       (or: streamlit run src/jobfather/ui.py)
Reads the config path from the JOBFATHER_CONFIG env var (default: config.yaml).
Pages live in ``app_pages/``; shared helpers in ``ui_common.py``.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

# Absolute imports: Streamlit runs this file as a standalone script (__main__),
# so relative imports would fail. The `jobfather` package is installed in the env.
from jobfather.ui_common import (
    ASSETS,
    CONFIG_PATH,
    get_scrape_manager,
    get_store,
    inject_css,
    load_config,
)

st.set_page_config(page_icon="🎬", layout="wide")
inject_css()

logo = "logo_dark.svg" if st.context.theme.type == "dark" else "logo_light.svg"
# Full wordmark in the open sidebar; a compact monogram once it is collapsed (the
# collapsed sidebar becomes an icon rail, see ui_common._CSS). Page tooltips start
# with the page name, which the rail otherwise only shows as an icon.
st.logo(str(ASSETS / logo), size="large", icon_image=str(ASSETS / "logo_mark.png"),
        icon_size=44)

page = st.navigation(
    [
        st.Page(
            "app_pages/home.py",
            title="Accueil",
            icon=":material/home:",
            default=True,
            help="**Accueil** — vue d'ensemble : meilleures offres, chiffres clés, répartition "
                 "des scores et activité des 30 derniers jours.",
        ),
        st.Page(
            "app_pages/offers.py",
            title="Offres",
            icon=":material/work:",
            url_path="offres",
            help="**Offres** — toutes les offres collectées : filtres partageables par URL, "
                 "export CSV et fiche détaillée de chaque offre.",
        ),
        st.Page(
            "app_pages/scrape.py",
            title="Scraper",
            icon=":material/travel_explore:",
            help="**Scraper** — lance une collecte LinkedIn, Indeed, WTTJ et career boards, puis le "
                 "scoring IA des nouvelles offres.",
        ),
        st.Page(
            "app_pages/prepare.py",
            title="Préparer",
            icon=":material/edit_document:",
            help="**Préparer** — génère gratuitement un CV LaTeX adapté et une lettre pour une offre, "
                 "à envoyer toi-même. Aucun navigateur automatisé.",
        ),
        st.Page(
            "app_pages/applications.py",
            title="Candidatures",
            icon=":material/assignment_turned_in:",
            help="**Candidatures** — relances, avancement de chaque candidature (envoyée, entretien, offre) et "
                 "préparation des entretiens.",
        ),
        st.Page(
            "app_pages/profile.py",
            title="Profil",
            icon=":material/person:",
            help="**Profil** — enrichis ton profil (seule source de faits des CV) en important plusieurs "
                 "CV ou en ajoutant expériences et projets à la main.",
        ),
        st.Page(
            "app_pages/settings.py",
            title="Paramètres",
            icon=":material/tune:",
            help="**Paramètres** — mots-clés, pays, sources, career boards, scoring et alertes : modifie "
                 "config.yaml sans quitter l'interface.",
        ),
    ],
    position="sidebar",
)

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
manager = get_scrape_manager()


@st.fragment(run_every="3s" if manager.current and manager.current.running else None)
def scrape_badge() -> None:
    """Background-scrape indicator, visible from every page."""
    run = manager.current
    if run is not None and run.running:
        st.caption(f":material/autorenew: **Scraping en cours** — {run.phase}")
    elif run is not None and run.finished_at is not None:
        st.caption(f":material/check_circle: Dernier scraping : {run.phase.lower()} "
                   f"à {run.finished_at:%H:%M}")


with st.sidebar:
    scrape_badge()
    total = sum(store.status_counts().values())
    st.caption(f":material/database: {total} offres en base · `{Path(CONFIG_PATH).name}`")

page.run()
