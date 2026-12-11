"""Profil — grow the candidate profile from CVs or by hand (additions only, backed up)."""

from __future__ import annotations

import streamlit as st
import yaml

from jobfather.profile_builder import (
    Addition,
    apply_additions,
    diff_additions,
    extract_profile,
    read_cv_file,
    save_raw,
    translate_additions,
)
from jobfather.profiles import profile_path
from jobfather.ui_common import load_config, page_header, stats_band

SECTION_TITLES = {
    "experiences": "Nouvelles expériences", "bullets": "Puces à ajouter à une entrée existante",
    "projects": "Nouveaux projets", "education": "Nouvelles formations",
    "skills": "Nouvelles compétences", "spoken_languages": "Langues parlées",
    "personal_info": "Coordonnées manquantes",
}
LANG_LABELS = {"fr": "Profil français", "en": "Profil anglais"}

cfg = load_config()


def load(lang: str) -> dict:
    p = profile_path(lang)
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    return data if isinstance(data, dict) else {}


def add(lang: str, additions: list[Addition], also_other: bool) -> None:
    """Write additions to this profile (and, translated, to the other one)."""
    from jobfather.cv.generate import friendly_llm_error

    apply_additions(profile_path(lang), additions)
    if also_other:
        other = "en" if lang == "fr" else "fr"
        try:
            with st.spinner(f"Traduction pour le {LANG_LABELS[other].lower()}…"):
                apply_additions(profile_path(other), translate_additions(additions, other))
        except Exception as exc:
            st.warning(f"Ajouté au {LANG_LABELS[lang].lower()}, mais pas au "
                       f"{LANG_LABELS[other].lower()} : {friendly_llm_error(exc)}",
                       icon=":material/warning:")
            return
    st.toast(f"{len(additions)} élément(s) ajouté(s) — sauvegarde dans data/backups/.",
             icon=":material/check:")


page_header("Profil", 'Ton profil <span class="gold">détaillé.</span>',
            "C'est la seule source de faits de tes CV et lettres : l'IA n'utilise rien "
            "d'autre. Plus il est complet, plus chaque CV est ciblé.")

lang = st.segmented_control("Profil", list(LANG_LABELS), format_func=lambda k: LANG_LABELS[k],
                            default=cfg.default_language if cfg.default_language in LANG_LABELS
                            else "fr", key="profile_lang", required=True,
                            label_visibility="collapsed")
other = "en" if lang == "fr" else "fr"
path = profile_path(lang)
profile = load(lang)

stats_band([
    (str(len(profile.get("experiences") or [])), "Expériences"),
    (str(len(profile.get("projects") or [])), "Projets"),
    (str(sum(len(v or []) for v in (profile.get("skills") or {}).values())), "Compétences"),
    (str(len(profile.get("education") or [])), "Formations"),
])
if not path.exists():
    st.info(f"Pas encore de {LANG_LABELS[lang].lower()} ({path.name}) : importe un CV ou "
            "ajoute une entrée pour le créer.", icon=":material/person_add:")

t_import, t_manual, t_view, t_raw = st.tabs(
    ["Importer des CV", "Ajouter à la main", "Mon profil", "Éditer le YAML"])

# ---- Import from CVs -----------------------------------------------------------
with t_import:
    st.caption("Dépose un ou plusieurs CV (anciens, en anglais, par type de poste…). L'IA en "
               "extrait chaque fait et seules les nouveautés te sont proposées : rien n'est "
               "ajouté sans ta validation, rien n'est modifié ni supprimé, et une sauvegarde "
               "est faite avant chaque ajout.")
    files = st.file_uploader("CV (PDF, Word, LaTeX, Markdown ou texte)",
                             type=["pdf", "docx", "tex", "txt", "md"],
                             accept_multiple_files=True, key="cv_files")
    if st.button("Analyser les CV", type="primary", disabled=not files,
                 key="jf-btn-analyze", icon=":material/auto_awesome:"):
        from jobfather.cv.generate import friendly_llm_error

        texts, unreadable = [], []
        for f in files or []:
            text = read_cv_file(f.name, f.getvalue())
            (texts if len(text.strip()) >= 50 else unreadable).append(text or f.name)
        if unreadable:
            st.warning(f"{len(unreadable)} fichier(s) sans texte lisible (PDF scanné ?) ignoré(s).",
                       icon=":material/warning:")
        if texts:
            with st.spinner(f"Lecture de {len(texts)} CV et comparaison avec ton profil…"):
                try:
                    extracted = extract_profile(texts, lang, existing=profile)
                    st.session_state["profile_import"] = {
                        "lang": lang, "additions": diff_additions(profile, extracted)}
                except Exception as exc:
                    st.error(friendly_llm_error(exc), title="Analyse impossible",
                             icon=":material/error:")

    pending = st.session_state.get("profile_import")
    if pending and pending["lang"] == lang:
        adds: list[Addition] = pending["additions"]
        if not adds:
            st.success("Rien de nouveau : ton profil contient déjà tout ce qu'il y a dans ces CV.",
                       icon=":material/check_circle:")
        else:
            st.markdown(f"**{len(adds)} nouveauté(s)** — décoche ce que tu ne veux pas garder :")
            for section, title in SECTION_TITLES.items():
                items = [(i, a) for i, a in enumerate(adds) if a.section == section]
                if not items:
                    continue
                with st.container(border=True, key=f"jf-card-import-{section}"):
                    st.markdown(f"**{title}**")
                    for i, a in items:
                        st.checkbox(a.label, value=True, key=f"keep_{i}")
                        details = (a.item if a.section == "bullets"
                                   else a.item.get("bullets", []) if isinstance(a.item, dict)
                                   else [])
                        for b in details:
                            st.caption(f"• {b}")
            with st.container(horizontal=True, vertical_alignment="center"):
                also = st.toggle(f"Ajouter aussi au {LANG_LABELS[other].lower()} (traduit par l'IA)",
                                 value=profile_path(other).exists(), key="import_also")
                if st.button("Ajouter au profil", type="primary", key="jf-btn-apply-import",
                             icon=":material/playlist_add:"):
                    chosen = [a for i, a in enumerate(adds) if st.session_state.get(f"keep_{i}")]
                    if chosen:
                        add(lang, chosen, also)
                    st.session_state.pop("profile_import", None)
                    st.rerun()

# ---- Manual entry ----------------------------------------------------------------
with t_manual:
    kind = st.segmented_control("Type d'ajout", ["Expérience", "Projet", "Formation",
                                                 "Compétences", "Langue"],
                                default="Expérience", key="manual_kind", required=True)
    known_tags = sorted({t for s in ("experiences", "projects")
                         for e in profile.get(s) or [] for t in e.get("tags") or []})
    with st.form(f"manual_{kind}", clear_on_submit=True):
        item: dict = {}
        if kind in ("Expérience", "Projet"):
            c1, c2 = st.columns(2)
            if kind == "Expérience":
                item["organization"] = c1.text_input("Entreprise / organisation")
                item["role"] = c2.text_input("Poste")
                item["location"] = c1.text_input("Lieu")
                item["dates"] = c2.text_input("Dates", placeholder="Juin 2026 – Août 2026")
            else:
                item["name"] = c1.text_input("Nom du projet")
                item["role"] = c2.text_input("Ton rôle")
            item["tags"] = st.multiselect("Mots-clés (pour cibler les offres)", known_tags,
                                          accept_new_options=True)
            item["bullets"] = st.text_area("Réalisations (une par ligne)", height=140)
        elif kind == "Formation":
            c1, c2 = st.columns(2)
            item["school"] = c1.text_input("École / université")
            item["degree"] = c2.text_input("Diplôme / spécialité")
            item["location"] = c1.text_input("Lieu")
            item["dates"] = c2.text_input("Dates")
        elif kind == "Compétences":
            cats = list((profile.get("skills") or {}).keys())
            category = st.selectbox("Catégorie", cats or ["tools"], accept_new_options=True)
            skills = st.multiselect("Compétences", [], accept_new_options=True,
                                    placeholder="Tape une compétence puis Entrée")
        else:
            c1, c2 = st.columns(2)
            item["language"] = c1.text_input("Langue")
            item["level"] = c2.text_input("Niveau", placeholder="C1, natif, TOEIC 945…")
        also = st.checkbox(f"Ajouter aussi au {LANG_LABELS[other].lower()} (traduit par l'IA)")
        submitted = st.form_submit_button("Ajouter", type="primary", key="jf-btn-manual",
                                          icon=":material/add:")
    if submitted:
        section = {"Expérience": "experiences", "Projet": "projects", "Formation": "education",
                   "Langue": "spoken_languages"}.get(kind, "skills")
        if section == "skills":
            additions = [Addition("skills", (str(category), s), s) for s in skills]
        else:
            if "bullets" in item:
                item["bullets"] = [b.strip(" -•\t") for b in item["bullets"].splitlines()
                                   if b.strip(" -•\t")]
            item = {k: v for k, v in item.items() if v}
            required = {"experiences": ("organization", "role"), "projects": ("name",),
                        "education": ("school",), "spoken_languages": ("language",)}[section]
            additions = ([Addition(section, item, kind)]
                         if all(item.get(k) for k in required) else [])
        if additions:
            add(lang, additions, also)
            st.rerun()
        else:
            st.warning("Complète au moins les champs principaux.", icon=":material/edit:")

# ---- Overview ----------------------------------------------------------------------
with t_view:
    for section, title, head in (
        ("experiences", "Expériences", lambda e: f"**{e.get('role', '')}** — {e.get('organization', '')}"),
        ("projects", "Projets", lambda e: f"**{e.get('name', '')}**" + (f" — {e['role']}" if e.get("role") else "")),
        ("education", "Formations", lambda e: f"**{e.get('degree', '')}** — {e.get('school', '')}"),
    ):
        entries = profile.get(section) or []
        if not entries:
            continue
        st.subheader(title)
        for e in entries:
            with st.container(border=True):
                st.markdown(head(e))
                meta = " · ".join(str(e[k]) for k in ("location", "dates") if e.get(k))
                if meta:
                    st.caption(meta)
                for b in e.get("bullets") or []:
                    st.markdown(f"- {b}")
    if profile.get("skills"):
        st.subheader("Compétences")
        for category, items in profile["skills"].items():
            st.markdown(f"**{category.replace('_', ' ').capitalize()}** : "
                        + ", ".join(map(str, items or [])))
    if profile.get("spoken_languages"):
        st.subheader("Langues")
        st.markdown(" · ".join(f"{s.get('language')} ({s.get('level')})"
                               for s in profile["spoken_languages"]))
    if not profile:
        st.caption("Profil vide pour l'instant.")

# ---- Raw YAML editor ---------------------------------------------------------------
with t_raw:
    st.caption("Pour corriger ou supprimer une entrée. Le YAML est vérifié avant "
               "l'enregistrement et l'ancienne version est sauvegardée dans data/backups/.")
    with st.form(f"raw_{lang}"):
        text = st.text_area(path.name, path.read_text(encoding="utf-8") if path.exists() else "",
                            height=480, key=f"raw_text_{lang}")
        saved = st.form_submit_button("Enregistrer", type="primary", key="jf-btn-raw",
                                      icon=":material/save:")
    if saved:
        try:
            backup_path = save_raw(path, text)
            st.success("Profil enregistré." + (f" Ancienne version : {backup_path}"
                                                if backup_path else ""),
                       icon=":material/check_circle:")
        except Exception as exc:
            st.error(str(exc), title="YAML invalide : rien n'a été enregistré",
                     icon=":material/error:")
