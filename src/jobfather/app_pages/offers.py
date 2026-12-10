"""Offres — browse, filter and inspect every collected offer."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from jobfather.config import Config
from jobfather.ui_common import (
    STATUS_COLORS,
    STATUS_LABELS,
    clean,
    get_store,
    hero,
    job_from_row,
    kicker,
    load_config,
    offers_dataframe,
    prepare_offer,
    score_of,
    track,
)

_SCORE_BINS = [0, 20, 40, 60, 80, 101]
_SCORE_LABELS = ["0–19", "20–39", "40–59", "60–79", "80–100"]


@st.dialog("Fiche de l'offre", position="right", width="large")
def offer_drawer(row: dict, cfg: Config) -> None:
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
        else:
            st.caption("Description non enregistrée (offre collectée avant cette version). "
                       "Re-scrape avec « Ignorer le cache » pour l'obtenir.")

    job = job_from_row(row, cfg.default_language)
    with st.container(horizontal=True):
        if job.url:
            st.link_button("Voir l'offre", job.url, icon=":material/open_in_new:")
        do_prepare = st.button("Préparer CV + lettre", type="primary",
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
        prepare_offer(cfg, job, score)


cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
df = offers_dataframe(store)

# ---- Hero ------------------------------------------------------------------
n_boards = len(cfg.sources.company_boards.companies) if cfg.sources.company_boards.enabled else 0
hero(
    "✦ Assistant de candidature intelligent",
    'Trouvez le bon stage et <span class="gold">automatisez</span> vos candidatures.',
    "Scrapez LinkedIn, Indeed et les career boards des plus grands groupes d'Asie, "
    "filtrez les offres par score, et préparez un CV + une lettre sur mesure pour "
    "chacune — proprement.",
)
with st.container(horizontal=True, vertical_alignment="center"):
    if st.button("Lancer un scraping", type="primary", icon=":material/arrow_forward:",
                 icon_position="right"):
        st.switch_page("app_pages/scrape.py")
    st.caption(f":material/verified: LinkedIn · Indeed · WTTJ · {n_boards} career boards"
               "  •  :material/lock: Données 100 % locales (SQLite)")

# ---- Stat band -------------------------------------------------------------
counts = store.status_counts()
kicker("En un coup d'œil")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Offres en base", sum(counts.values()))
c2.metric("Retenues", counts.get("scored", 0))
c3.metric("Préparées", counts.get("prepared", 0))
c4.metric("Candidatées", counts.get("applied", 0))

if df.empty:
    st.info("Aucune offre en base pour l'instant. Lance un premier scraping.",
            icon=":material/travel_explore:")
    st.stop()

scored = df.dropna(subset=["score"])
if not scored.empty:
    scored = scored.assign(
        tranche=pd.cut(scored["score"], bins=_SCORE_BINS, right=False, labels=_SCORE_LABELS)
    )
    wide = scored.pivot_table(index="tranche", columns="platform", values="job_hash",
                              aggfunc="count", fill_value=0, observed=False)
    top = wide.sum(axis=1).idxmax()
    wide = wide.reset_index()
    wide.columns = [str(c) for c in wide.columns]
    wide["tranche"] = wide["tranche"].astype(str)
    platforms = [c for c in wide.columns if c != "tranche"]
    with st.container(border=True):
        st.markdown("**Répartition des scores IA par plateforme**")
        st.echarts_chart(
            {
                "legend": {},
                "tooltip": {"trigger": "axis"},
                "dataset": {"source": wide},
                "xAxis": {"type": "category"},
                "yAxis": {"minInterval": 1},
                "series": [
                    {"type": "bar", "name": p, "stack": "offres", "encode": {"x": "tranche", "y": p}}
                    for p in platforms
                ],
            },
            height=280,
            alt=f"{len(scored)} offres scorées par tranche de score et plateforme, "
                f"la plupart entre {top}",
        )

# ---- Filters (synced to the URL, so a filtered view is shareable) ----------
kicker("Vos offres")
st.subheader("Parcourir et filtrer", icon=":material/filter_list:")
with st.container(horizontal=True, vertical_alignment="bottom"):
    search = st.text_input("Recherche", key="q", bind="query-params", type="search",
                           placeholder="Titre ou entreprise", icon=":material/search:")
    min_score = st.slider("Score minimum", 0, 100, 0, step=5, key="score_min",
                          bind="query-params")
    platforms_sel = st.multiselect("Plateforme", sorted(df["platform"].dropna().unique()),
                                   key="plateforme", bind="query-params", placeholder="Toutes")
present = set(df["status"].dropna())
statuses = st.pills("Statut", [s for s in STATUS_LABELS if s in present],
                    selection_mode="multi", format_func=lambda s: STATUS_LABELS.get(s, s),
                    key="statut", bind="query-params")

view = df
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

st.caption(f"{len(view)} offre(s) affichée(s) — clique sur « Fiche » pour le détail.")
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
    alt="Offres filtrées, meilleur score en premier",
)

click = st.session_state.get("offer_click")
if click is not None:
    offer_drawer(view.iloc[click["row"]].to_dict(), cfg)
