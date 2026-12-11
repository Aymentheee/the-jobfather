"""Accueil — landing page: best offers, key figures, activity, how it works (Kapsys layout).

The offers table itself lives on its own page (``offers.py``).
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from jobfather.ui_common import (
    SENT_STATUSES,
    cta_copy,
    get_scrape_manager,
    get_store,
    hero_text,
    hero_visual,
    load_config,
    marquee,
    offers_dataframe,
    process_band,
    section,
    stats_band,
    trust_row,
)

_SCORE_BINS = [0, 20, 40, 60, 80, 101]
_SCORE_LABELS = ["0–19", "20–39", "40–59", "60–79", "80–100"]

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
        if st.button("Voir les offres", type="primary", key="jf-btn-hero",
                     icon=":material/arrow_forward:", icon_position="right"):
            st.switch_page("app_pages/offers.py")
        if st.button("Lancer un scraping", key="jf-btn2-hero"):
            st.switch_page("app_pages/scrape.py")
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

# ---- Score distribution + activity -----------------------------------------
scored = df.dropna(subset=["score"]) if not df.empty else df
if df.empty:
    st.info("Aucune offre en base pour l'instant. Lance un premier scraping.",
            icon=":material/travel_explore:")
elif not scored.empty:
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
             "classées dans l'onglet Offres.")
    if st.button("Lancer un scraping", type="primary", key="jf-btn-cta",
                 icon=":material/arrow_forward:", icon_position="right"):
        st.switch_page("app_pages/scrape.py")
