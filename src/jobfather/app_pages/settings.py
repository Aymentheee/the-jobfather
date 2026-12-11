"""Paramètres — edit config.yaml from the UI (comments are preserved)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from jobfather.boards import ATS
from jobfather.geo import COUNTRIES, REGIONS
from jobfather.notify import channels, send
from jobfather.settings_io import load_raw, save, set_background, set_boards, set_path
from jobfather.ui_common import CONFIG_PATH, load_config, page_header, section

CONTRACTS = ["internship", "apprenticeship", "cdi", "cdd", "freelance"]

cfg = load_config()
s, loc, flt, src, n = cfg.search, cfg.location, cfg.filters, cfg.sources, cfg.notifications

page_header("Réglages", 'Paramètres de <span class="gold">recherche.</span>',
            f"Modifie {Path(CONFIG_PATH).name} sans ouvrir le fichier : tes commentaires sont "
            "conservés et la configuration est validée avant d'être enregistrée.")

with st.form("settings"):
    t_search, t_zones, t_sources, t_scoring, t_projects, t_alerts = st.tabs(
        ["Recherche", "Zones", "Sources", "Scoring", "Projets valorisés",
         "Alertes & candidature"])
    with t_search:
        keywords = st.multiselect("Mots-clés de recherche", s.keywords, default=s.keywords,
                                  accept_new_options=True, placeholder="Ajoute un mot-clé")
        domains = st.multiselect("Domaines cibles", s.target_domains, default=s.target_domains,
                                 accept_new_options=True,
                                 help="Élargis automatiquement aux métiers proches sur les "
                                      "career boards (Data → Data Scientist, BI…).")
        contracts = st.pills("Types de contrat", CONTRACTS, default=s.contract_types,
                             selection_mode="multi")
        c1, c2 = st.columns(2)
        dmin = c1.number_input("Durée min (semaines)", 0, 104, s.duration_weeks.min, 1)
        dmax = c2.number_input("Durée max (semaines)", 0, 104, s.duration_weeks.max, 1)
        availability = st.text_area("Disponibilités (une par ligne)", "\n".join(s.availability))
    with t_zones:
        regions = st.multiselect("Régions entières", list(REGIONS),
                                 default=[r for r in loc.regions if r in REGIONS],
                                 help="Chaque région ajoute tous ses pays à la recherche.")
        countries = st.multiselect("Pays à ajouter", sorted(set(COUNTRIES) | set(loc.countries)),
                                   default=loc.countries, accept_new_options=True,
                                   placeholder="Tape un pays (même hors liste)")
        excl_countries = st.multiselect(
            "Pays exclus", sorted(set(COUNTRIES) | set(loc.exclude_countries)),
            default=loc.exclude_countries, accept_new_options=True,
            help="Retirés des régions choisies et des offres multi-pays (ex. « APAC, Bangalore »).")
        excl_places = st.multiselect(
            "Villes ou lieux exclus", loc.exclude_locations, default=loc.exclude_locations,
            accept_new_options=True, placeholder="ex. Shenzhen, Remote - India")
        covered = loc.effective_countries()
        st.caption(f"Actuellement couverts ({len(covered)}) : " + (", ".join(covered) or "aucun"))
    with t_sources:
        jobspy_on = st.toggle("LinkedIn & Indeed (jobspy)", src.jobspy.enabled)
        c1, c2 = st.columns(2)
        results = c1.number_input("Résultats par recherche", 10, 500, src.jobspy.results_wanted, 10)
        hours = c2.number_input("Offres publiées depuis (heures)", 24, 2160, src.jobspy.hours_old, 24)
        wttj_on = st.toggle("Welcome to the Jungle", src.wttj.enabled)
        boards_on = st.toggle("Career boards des grands groupes", src.company_boards.enabled)
        max_per = st.number_input("Offres max par entreprise (0 = toutes)", 0, 500,
                                  src.company_boards.max_per_company, 5)
        boards = st.data_editor(
            pd.DataFrame([c.model_dump() for c in src.company_boards.companies],
                         columns=["name", "ats", "token"]),
            num_rows="dynamic", hide_index=True, key="boards_editor",
            column_config={
                "name": st.column_config.TextColumn("Entreprise", required=True),
                "ats": st.column_config.SelectboxColumn("ATS", options=list(ATS), required=True),
                "token": st.column_config.TextColumn("Token du board", required=True),
            },
            alt="Career boards configurés, modifiables",
        )
    with t_scoring:
        min_score = st.slider("Score minimum pour retenir une offre", 0, 100, flt.min_score, 5)
        triage = st.toggle("Tri rapide sur le titre avant le scoring détaillé", flt.triage,
                           help="Un appel IA trie 20 offres d'un coup : ~10× moins de requêtes.")
        c1, c2 = st.columns(2)
        triage_batch = c1.number_input("Offres par appel de tri", 1, 50, flt.triage_batch)
        score_batch = c2.number_input("Offres par appel de scoring", 1, 10, flt.score_batch)
        bl_kw = st.multiselect("Mots-clés exclus", flt.blacklist_keywords,
                               default=flt.blacklist_keywords, accept_new_options=True)
        bl_co = st.multiselect("Entreprises exclues", flt.blacklist_companies,
                               default=flt.blacklist_companies, accept_new_options=True)
    with t_projects:
        st.caption("Une offre retenue par l'IA qui contient l'un des mots-clés d'un projet "
                   "(entreprise, titre ou description ; mot entier, pluriel accepté) gagne son "
                   "bonus, affiché dans la raison du score. Un plus, jamais une exigence. "
                   "Les faits écrits sur tes CV restent dans ton Profil.")
        all_keywords = sorted({k for b in cfg.background for k in b.keywords}, key=str.lower)
        projects = st.data_editor(
            pd.DataFrame([b.model_dump() for b in cfg.background],
                         columns=["name", "role", "keywords", "bonus", "summary"]),
            num_rows="dynamic", hide_index=True, key="background_editor",
            column_config={
                "name": st.column_config.TextColumn("Projet", required=True),
                "role": st.column_config.TextColumn("Ton rôle"),
                "keywords": st.column_config.MultiselectColumn(
                    "Mots-clés", options=all_keywords, accept_new_options=True, width="large",
                    help="Tape un mot puis Entrée pour l'ajouter."),
                "bonus": st.column_config.NumberColumn("Bonus", min_value=0, max_value=50,
                                                       step=1, default=10, format="+%d"),
                "summary": st.column_config.TextColumn("Résumé (pour toi)", width="large"),
            },
            alt="Projets qui donnent un bonus aux offres, modifiables",
        )
    with t_alerts:
        alerts_on = st.toggle("Alertes (nouvelles offres, relances)", n.enabled)
        c1, c2 = st.columns(2)
        alert_min = c1.slider("Score minimum pour alerter", 0, 100, n.min_score, 5)
        follow = c2.number_input("Relancer après (jours)", 1, 60, n.follow_up_days)
        auto_submit = st.toggle("Envoyer les formulaires sans confirmation (auto_submit)",
                                cfg.application.auto_submit,
                                help="Déconseillé : par défaut tu valides chaque envoi.")
    saved = st.form_submit_button("Enregistrer", type="primary", icon=":material/save:",
                                  key="jf-btn-settings")

if saved:
    data = load_raw(CONFIG_PATH)
    updates = {
        ("search", "keywords"): keywords, ("search", "target_domains"): domains,
        ("search", "contract_types"): contracts or [],
        ("search", "duration_weeks", "min"): int(dmin) if dmin else None,
        ("search", "duration_weeks", "max"): int(dmax) if dmax else None,
        ("search", "availability"): [x.strip() for x in availability.splitlines() if x.strip()],
        ("location", "countries"): countries,
        ("location", "regions"): regions,
        ("location", "exclude_countries"): excl_countries,
        ("location", "exclude_locations"): excl_places,
        ("sources", "jobspy", "enabled"): jobspy_on,
        ("sources", "jobspy", "results_wanted"): int(results),
        ("sources", "jobspy", "hours_old"): int(hours),
        ("sources", "wttj", "enabled"): wttj_on,
        ("sources", "company_boards", "enabled"): boards_on,
        ("sources", "company_boards", "max_per_company"): int(max_per),
        ("filters", "min_score"): int(min_score), ("filters", "triage"): triage,
        ("filters", "triage_batch"): int(triage_batch),
        ("filters", "score_batch"): int(score_batch),
        ("filters", "blacklist_keywords"): bl_kw, ("filters", "blacklist_companies"): bl_co,
        ("notifications", "enabled"): alerts_on, ("notifications", "min_score"): int(alert_min),
        ("notifications", "follow_up_days"): int(follow),
        ("application", "auto_submit"): auto_submit,
    }
    for keys, value in updates.items():
        set_path(data, list(keys), value)
    # Lists edited as tables: rewritten only where changed, so their comments survive.
    set_boards(data, boards.dropna(subset=["name", "ats", "token"]).to_dict("records"))
    set_background(data, [
        {"name": str(r["name"]).strip(), "role": r.get("role") or "",
         "keywords": [str(k).strip() for k in (r.get("keywords") or []) if str(k).strip()],
         "bonus": 10 if pd.isna(r.get("bonus")) else int(r["bonus"]),
         "summary": r.get("summary") or ""}
        for r in projects.astype(object).where(projects.notna(), None).to_dict("records")
        if r.get("name") and str(r["name"]).strip()])
    try:
        save(CONFIG_PATH, data)
        st.success("Configuration enregistrée — elle s'applique au prochain scraping.",
                   icon=":material/check_circle:")
    except Exception as exc:
        st.error(str(exc), title="Configuration invalide : rien n'a été écrit",
                 icon=":material/error:")

section("Alertes", "Canaux de notification.", left=True)
active = channels()
if active:
    st.caption("Canaux configurés dans .env : " + ", ".join(active))
    if st.button("Envoyer une alerte de test", icon=":material/notifications_active:"):
        res = send("The Jobfather : alerte de test", "Les alertes fonctionnent ✓")
        for ch, outcome in res.items():
            (st.success if outcome == "ok" else st.error)(f"{ch} : {outcome}")
else:
    st.caption("Aucun canal configuré. Ajoute dans .env NTFY_TOPIC (notifications push "
               "gratuites sur téléphone via l'app ntfy), DISCORD_WEBHOOK_URL, ou "
               "TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID, puis redémarre l'interface.")
