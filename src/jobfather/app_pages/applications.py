"""Candidatures — track prepared, sent and skipped applications."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from jobfather.ui_common import get_store, load_config, page_header, section, stats_band

# Outcome labels written by the CLI/UI tracker, in badge order.
_OUTCOMES = ["Préparée", "Envoyée", "Ignorée", "Erreur"]
_OUTCOME_COLORS = ["#7a9a6b", "#b8963e", "#9a9890", "#c0504d"]

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)

page_header(
    "Suivi",
    'Tes <span class="gold">candidatures.</span>',
    "Chaque CV préparé, candidature envoyée ou offre ignorée — depuis la CLI ou l'interface.",
)

apps = pd.DataFrame(store.list_applications())
if apps.empty:
    st.info("Aucune candidature pour l'instant. Prépare un CV depuis une fiche d'offre "
            "ou la page Préparer.", icon=":material/edit_document:")
    st.page_link("app_pages/prepare.py", label="Préparer une candidature",
                 icon=":material/arrow_forward:")
    st.stop()

by_status = apps["status"].value_counts()
stats_band([
    (str(len(apps)), "Au total"),
    (str(int(by_status.get("Envoyée", 0))), "Candidatures envoyées"),
    (str(int(by_status.get("Préparée", 0))), "CV + lettres préparés"),
    (str(apps["company"].nunique()), "Entreprises"),
])

section("Historique", "Toutes tes candidatures.", "La plus récente en premier.", left=True)
table = apps.assign(statut=apps["status"].map(lambda s: [s]))[
    ["applied_at", "company", "position", "platform", "ai_score", "statut", "url", "cv_pdf_path"]
]
st.dataframe(
    table,
    hide_index=True,
    column_config={
        "applied_at": st.column_config.TextColumn("Date"),
        "company": st.column_config.TextColumn("Entreprise"),
        "position": st.column_config.TextColumn("Poste"),
        "platform": st.column_config.TextColumn("Source"),
        "ai_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                    format="%d"),
        "statut": st.column_config.MultiselectColumn("Statut", options=_OUTCOMES,
                                                     color=_OUTCOME_COLORS),
        "url": st.column_config.LinkColumn("Lien", display_text="ouvrir ↗"),
        "cv_pdf_path": st.column_config.TextColumn("CV utilisé"),
    },
    alt="Historique des candidatures, la plus récente en premier",
)
