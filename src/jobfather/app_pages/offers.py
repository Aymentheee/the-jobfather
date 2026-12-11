"""Offres — browse, filter and inspect every collected offer.

The landing page (hero, key figures, charts) is ``home.py``; this page goes
straight to the filters and the table.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from jobfather.config import Config
from jobfather.ui_common import (
    STATUS_COLORS,
    STATUS_LABELS,
    clean,
    get_store,
    job_from_row,
    kicker,
    load_config,
    offers_dataframe,
    page_header,
    prepare_offer,
    refresh_row,
    render_prepared,
    score_of,
    track,
)


@st.dialog("Fiche de l'offre", position="right", width="large")
def offer_drawer(row: dict, cfg: Config) -> None:
    row = store.get_job(row["job_hash"]) or row  # pick up refreshes made in this drawer
    score = score_of(row)
    status = clean(row.get("status")) or "new"
    kicker(" · ".join(x for x in [clean(row.get("platform")), clean(row.get("location"))] if x))
    st.subheader(str(row.get("title") or "Sans titre"))
    st.caption(str(row.get("company") or ""))

    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(STATUS_LABELS.get(status, status), icon=":material/label:", color="primary")
        if clean(row.get("language")):
            st.badge(str(row["language"]).upper(), icon=":material/translate:", color="gray")
    if score is None:
        st.caption("Pas encore scorée par l'IA.")
    else:
        st.progress(score / 100, text=f"Score IA : {score}/100")

    reasons = clean(row.get("reasons"))
    if reasons:
        st.markdown("**Pourquoi ce score**")
        st.caption(str(reasons))

    description = clean(row.get("description"))
    st.markdown("**Description**")
    with st.container(height=280, border=True):
        if description:
            st.markdown(str(description))
        elif row.get("platform") == "workday":
            st.caption("Workday ne transmet la description qu'au navigateur : ouvre l'offre "
                       "avec « Voir l'offre ».")
        else:
            st.caption("Description pas encore récupérée.")
            if st.button("Récupérer la description", icon=":material/download:"):
                with st.spinner("Récupération…"):
                    _, is_open = refresh_row(cfg, store, row)
                st.toast("Offre close : marquée « Expirée »." if is_open is False
                         else "Description mise à jour.", icon=":material/check:")
                st.rerun(scope="fragment")

    job = job_from_row(row, cfg.default_language)
    with st.container(horizontal=True):
        if job.url:
            st.link_button("Voir l'offre", job.url, icon=":material/open_in_new:")
        do_prepare = st.button("Préparer CV + lettre", type="primary", key="jf-btn-drawer",
                               icon=":material/auto_awesome:")
        if st.button("Marquer candidatée", icon=":material/send:"):
            track(cfg, job, score, None, "Envoyée")
            st.toast("Offre marquée comme candidatée.", icon=":material/check:")
            st.rerun()
        if st.button("Ignorer", icon=":material/do_not_disturb_on:"):
            track(cfg, job, score, None, "Ignorée")
            st.toast("Offre ignorée.", icon=":material/check:")
            st.rerun()
    if do_prepare:
        prepare_offer(cfg, store, row)
    render_prepared(cfg, row)


cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
df = offers_dataframe(store)

if df.empty:
    page_header("Offres", 'Toutes tes <span class="gold">offres.</span>')
    st.info("Aucune offre en base pour l'instant. Lance un premier scraping.",
            icon=":material/travel_explore:")
    st.page_link("app_pages/scrape.py", label="Aller au scraper", icon=":material/arrow_forward:")
    st.stop()

live = df[~df["status"].isin(["rejected", "expired"])]
relevant = int((live["score"].fillna(-1) >= cfg.filters.min_score).sum())
page_header(
    "Offres",
    'Toutes tes <span class="gold">offres.</span>',
    f"{len(live)} offres actives, dont {relevant} pertinentes (score ≥ "
    f"{cfg.filters.min_score}). Les filtres sont enregistrés dans l'URL : copie-la pour "
    "retrouver ou partager cette vue. Clique sur « Fiche » pour le détail d'une offre.",
)

# ---- Filters (synced to the URL, so a filtered view is shareable) ----------
with st.container(horizontal=True, vertical_alignment="bottom"):
    search = st.text_input("Recherche", key="q", bind="query-params", type="search",
                           placeholder="Titre ou entreprise", icon=":material/search:")
    min_score = st.slider("Score minimum", 0, 100, 0, step=5, key="score_min",
                          bind="query-params")
    platforms_sel = st.multiselect("Plateforme", sorted(df["platform"].dropna().unique()),
                                   key="plateforme", bind="query-params", placeholder="Toutes")
present = set(df["status"].dropna())
with st.container(horizontal=True, vertical_alignment="bottom"):
    statuses = st.pills("Statut", [s for s in STATUS_LABELS if s in present],
                        selection_mode="multi", format_func=lambda s: STATUS_LABELS.get(s, s),
                        key="statut", bind="query-params")
    show_rejected = st.toggle("Afficher les offres rejetées", key="rejetees",
                              bind="query-params")
    show_expired = st.toggle("Afficher les offres expirées", key="expirees",
                             bind="query-params")

# Rejected (most of what is collected) and expired offers are hidden unless asked for.
hidden = {s for s, shown in (("rejected", show_rejected), ("expired", show_expired))
          if not shown and s not in (statuses or [])}
view = df[~df["status"].isin(hidden)]
if min_score:
    view = view[view["score"].fillna(-1) >= min_score]
if platforms_sel:
    view = view[view["platform"].isin(platforms_sel)]
if statuses:
    view = view[view["status"].isin(statuses)]
if search:
    s = search.lower()
    view = view[view["title"].fillna("").str.lower().str.contains(s, regex=False)
                | view["company"].fillna("").str.lower().str.contains(s, regex=False)]
view = view.reset_index(drop=True)

# Left-aligned: the table's own hover toolbar sits at its top-right corner.
with st.container(horizontal=True, vertical_alignment="center"):
    st.caption(f"{len(view)} offre(s) affichée(s)"
               + (f" · {int(df['status'].isin(hidden).sum())} masquée(s)" if hidden else ""),
               width="content")
    st.download_button(
        "Exporter en CSV", on_click="ignore", icon=":material/download:",
        data=view[["score", "title", "company", "location", "platform", "status", "language",
                   "url", "first_seen", "reasons"]].to_csv(index=False),
        file_name=f"offres_{pd.Timestamp.now():%Y-%m-%d}.csv", mime="text/csv",
    )
table = view.assign(
    fiche=":material/visibility: Fiche",
    statut=view["status"].map(lambda s: [STATUS_LABELS.get(s, s)]),
)[["fiche", "score", "title", "company", "location", "platform", "statut",
   "language", "url", "first_seen"]]
st.dataframe(
    table,
    hide_index=True,
    column_config={
        "fiche": st.column_config.ButtonColumn("Fiche", key="offer_click", pinned=True),
        "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                 format="%d"),
        "title": st.column_config.TextColumn("Poste"),
        "company": st.column_config.TextColumn("Entreprise"),
        "location": st.column_config.TextColumn("Lieu"),
        "platform": st.column_config.TextColumn("Source"),
        "statut": st.column_config.MultiselectColumn(
            "Statut", options=list(STATUS_LABELS.values()), color=STATUS_COLORS),
        "language": st.column_config.TextColumn("Lang", width="small"),
        "url": st.column_config.LinkColumn("Lien", display_text="ouvrir ↗"),
        "first_seen": st.column_config.TextColumn("Vu le"),
    },
    height=640,
    alt="Offres filtrées, meilleur score en premier",
)

click = st.session_state.get("offer_click")
if click is not None:
    offer_drawer(view.iloc[click["row"]].to_dict(), cfg)
