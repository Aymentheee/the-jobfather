"""Offres — browse, filter and inspect every collected offer (Kapsys landing layout)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from jobfather.config import Config
from jobfather.ui_common import (
    SENT_STATUSES,
    STATUS_COLORS,
    STATUS_LABELS,
    clean,
    cta_copy,
    get_scrape_manager,
    get_store,
    hero_text,
    hero_visual,
    job_from_row,
    kicker,
    load_config,
    marquee,
    offers_dataframe,
    prepare_offer,
    process_band,
    refresh_row,
    render_prepared,
    score_of,
    section,
    stats_band,
    track,
    trust_row,
)

_SCORE_BINS = [0, 20, 40, 60, 80, 101]
_SCORE_LABELS = ["0–19", "20–39", "40–59", "60–79", "80–100"]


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
run = get_scrape_manager().current
df = offers_dataframe(store)
boards = cfg.sources.company_boards.companies if cfg.sources.company_boards.enabled else []
countries = cfg.location.effective_countries()

# ---- Hero: copy + CTAs on the left, floating "best offers" stack on the right ----
left, right = st.columns([1.15, 1], gap="large", vertical_alignment="center")
with left:
    hero_text(
        "✦ Assistant de candidature intelligent",
        'Trouvez le bon stage et <span class="gold">automatisez vos candidatures.</span>',
        "Scrapez LinkedIn, Indeed et les career boards des plus grands groupes d'Asie, "
        "filtrez les offres par score IA et préparez un CV + une lettre sur mesure pour "
        "chacune — en quelques minutes.",
        list(cfg.search.target_domains) + countries[:6]
        + ([f"+{len(countries) - 6} pays"] if len(countries) > 6 else []),
    )
    with st.container(horizontal=True, vertical_alignment="center"):
        if st.button("Lancer un scraping", type="primary", key="jf-btn-hero",
                     icon=":material/arrow_forward:", icon_position="right"):
            st.switch_page("app_pages/scrape.py")
        if st.button("Préparer une candidature", key="jf-btn2-hero"):
            st.switch_page("app_pages/prepare.py")
    trust_row([
        ("stars", f"<strong>{len(boards)} career boards</strong> lus en entier"),
        ("shield-check", "Données 100 % locales (SQLite)"),
    ])
with right:
    best = []
    if not df.empty:
        ranked = df[df["status"] != "rejected"].dropna(subset=["score"])
        best = ranked.sort_values("score", ascending=False).head(4).to_dict("records")
    if run is not None and run.running:
        badge = ("Scraping en cours", run.phase)
    else:
        badge = (f"{len(df)} offres suivies", f"dans {len(countries)} pays d'Asie")
    hero_visual(best, *badge, live=run is not None and run.running)

# ---- Company marquee + stats band ------------------------------------------
if boards:
    marquee(f"Les career boards de {len(boards)} grands groupes", [c.name for c in boards])
counts = store.status_counts()
if df.empty:
    relevant = new_week = 0
else:
    live = df[~df["status"].isin(["rejected", "expired"])]
    relevant = int((live["score"].fillna(-1) >= cfg.filters.min_score).sum())
    week_ago = (pd.Timestamp.now("UTC") - pd.Timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    new_week = int((df["first_seen"] >= week_ago).sum())
stats_band([
    (str(relevant), f"Offres pertinentes (score ≥ {cfg.filters.min_score})"),
    (str(new_week), "Nouvelles cette semaine"),
    (str(counts.get("prepared", 0)), "CV + lettres préparés"),
    (str(sum(counts.get(s, 0) for s in SENT_STATUSES)), "Candidatures envoyées"),
])

if df.empty:
    st.info("Aucune offre en base pour l'instant. Lance un premier scraping.",
            icon=":material/travel_explore:")
    st.stop()

# ---- Score distribution ------------------------------------------------------
scored = df.dropna(subset=["score"])
if not scored.empty:
    section("Analyse", "Tes offres en chiffres.",
            "Le score IA (0-100) mesure l'adéquation de chaque offre à tes critères ; "
            "l'activité montre ce que chaque collecte rapporte.")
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

    # Activity: offers collected vs kept per day over the last 30 days.
    since = pd.Timestamp.now("UTC").normalize() - pd.Timedelta(days=29)
    days = pd.DataFrame({"jour": pd.date_range(since, periods=30, freq="D").strftime("%Y-%m-%d")})
    seen_day = pd.to_datetime(df["first_seen"], errors="coerce", utc=True).dt.strftime("%Y-%m-%d")
    kept_mask = ~df["status"].isin(["rejected", "expired", "new"])
    daily = days.merge(seen_day.value_counts().rename("Collectées"), left_on="jour",
                       right_index=True, how="left")
    daily = daily.merge(seen_day[kept_mask].value_counts().rename("Retenues"),
                        left_on="jour", right_index=True, how="left").fillna(0)

    chart_left, chart_right = st.columns(2, gap="medium")
    with chart_left.container(border=True, key="jf-card-chart", height="stretch"):
        st.markdown("**Par tranche de score**")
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
            height=300,
            alt=f"{len(scored)} offres scorées par tranche de score et plateforme, "
                f"la plupart entre {top}",
        )
    with chart_right.container(border=True, key="jf-card-activity", height="stretch"):
        st.markdown("**Activité sur 30 jours**")
        st.echarts_chart(
            {
                "legend": {},
                "tooltip": {"trigger": "axis"},
                "dataset": {"source": daily},
                "xAxis": {"type": "category"},
                "yAxis": {"minInterval": 1},
                "series": [
                    {"type": "bar", "name": "Collectées", "encode": {"x": "jour", "y": "Collectées"}},
                    {"type": "line", "name": "Retenues", "smooth": True, "showSymbol": False,
                     "encode": {"x": "jour", "y": "Retenues"}},
                ],
            },
            height=300,
            alt=f"{int(daily['Collectées'].sum())} offres collectées et "
                f"{int(daily['Retenues'].sum())} retenues sur les 30 derniers jours",
        )

# ---- Filters (synced to the URL, so a filtered view is shareable) ----------
section("Vos offres", "Parcourir et filtrer.",
        "Les filtres sont enregistrés dans l'URL : copie-la pour retrouver ou partager "
        "cette vue. Clique sur « Fiche » pour le détail d'une offre.")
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

with st.container(horizontal=True, vertical_alignment="center"):
    st.caption(f"{len(view)} offre(s) affichée(s)"
               + (f" · {int(df['status'].isin(hidden).sum())} masquée(s)" if hidden else ""))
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
    alt="Offres filtrées, meilleur score en premier",
)

click = st.session_state.get("offer_click")
if click is not None:
    offer_drawer(view.iloc[click["row"]].to_dict(), cfg)

# ---- How it works + CTA (Kapsys dark bands) ---------------------------------
process_band(
    "Process", "Comment ça marche.",
    "Une méthode claire en 3 étapes, du scraping à la candidature.",
    [
        ("search", "Scraper", "LinkedIn, Indeed, WTTJ et les career boards des grands groupes, "
                              "en arrière-plan."),
        ("sparkles", "Scorer", "L'IA note chaque offre sur 100 selon tes critères et écarte "
                               "les faux positifs."),
        ("send", "Candidater", "Un CV LaTeX d'une page et une lettre sur mesure, prêts à "
                               "envoyer."),
    ],
)
with st.container(key="jf-cta", horizontal_alignment="center"):
    cta_copy("Prêt ?", "Décroche ton stage en Asie.",
             "Lance une collecte maintenant : les nouvelles offres arrivent scorées et "
             "classées dans ce tableau.")
    if st.button("Lancer un scraping", type="primary", key="jf-btn-cta",
                 icon=":material/arrow_forward:", icon_position="right"):
        st.switch_page("app_pages/scrape.py")
