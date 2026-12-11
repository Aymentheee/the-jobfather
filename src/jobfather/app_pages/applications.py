"""Candidatures — follow every application: reminders, pipeline board, interview prep."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from jobfather.dedup import APPLICATION_TO_OFFER_STATUS
from jobfather.models import Job
from jobfather.ui_common import (
    get_store,
    job_from_row,
    load_config,
    page_header,
    section,
    stats_band,
)

BOARD = ["Préparée", "Envoyée", "Entretien", "Offre reçue", "Refusée"]
OUTCOMES = list(APPLICATION_TO_OFFER_STATUS)  # board + Ignorée / Erreur
_COLORS = ["#7a9a6b", "#b8963e", "#8a7fb0", "#1f9d55", "#a5655a", "#9a9890", "#c0504d"]

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)
days = cfg.notifications.follow_up_days


def job_of(app: dict) -> Job:
    row = store.get_job(app["job_hash"])
    if row:
        return job_from_row(row, cfg.default_language)
    return Job(platform=app["platform"] or "direct", title=app["position"] or "",
               company=app["company"] or "", url=app["url"] or "",
               language=cfg.default_language)


def move(app_id: int) -> None:
    store.update_application(app_id, follow_up_days=days,
                             status=st.session_state[f"move-{app_id}"])


def save_edits(table: pd.DataFrame) -> None:
    for idx, changes in st.session_state["apps_editor"]["edited_rows"].items():
        fields = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in changes.items()}
        store.update_application(int(table.iloc[int(idx)]["id"]), follow_up_days=days, **fields)


@st.dialog("Préparation d'entretien", position="right", width="large")
def interview_drawer(app: dict) -> None:
    from jobfather.coaching import interview_prep
    from jobfather.cv.generate import _slug, friendly_llm_error

    st.caption(f"{app['position']} — {app['company']}")
    key = f"prep_{app['id']}"
    if key not in st.session_state:
        with st.spinner("Préparation de l'entretien à partir de l'offre et de ton profil…"):
            try:
                st.session_state[key] = interview_prep(cfg, job_of(app))
            except Exception as exc:
                st.error(friendly_llm_error(exc), title="Préparation impossible",
                         icon=":material/error:")
                return
    text = st.session_state[key]
    path = Path(cfg.cv.output_dir) / f"interview_{_slug(app['company'])}_{date.today()}.md"
    path.write_text(text, encoding="utf-8")
    st.download_button("Télécharger (.md)", text, file_name=path.name, on_click="ignore",
                       icon=":material/download:")
    st.markdown(text)


page_header(
    "Suivi",
    'Tes <span class="gold">candidatures.</span>',
    "Relances, avancement de chaque candidature et préparation des entretiens — depuis la "
    "CLI ou l'interface.",
)

apps = store.pipeline()
if not apps:
    st.info("Aucune candidature pour l'instant. Prépare un CV depuis une fiche d'offre "
            "ou la page Préparer.", icon=":material/edit_document:")
    st.page_link("app_pages/prepare.py", label="Préparer une candidature",
                 icon=":material/arrow_forward:")
    st.stop()

due = store.due_followups()
counts = pd.Series([a["status"] for a in apps]).value_counts()
stats_band([
    (str(len(apps)), "Offres suivies"),
    (str(int(sum(counts.get(s, 0) for s in BOARD[1:]))), "Candidatures envoyées"),
    (str(int(counts.get("Entretien", 0) + counts.get("Offre reçue", 0))), "Entretiens & offres"),
    (str(len(due)), "À relancer aujourd'hui"),
])

# ---- Due follow-ups -----------------------------------------------------------
if due:
    section("Relances", "À relancer aujourd'hui.",
            f"Pas de réponse {days} jours après l'envoi : un message court relance "
            "efficacement.", left=True)
    for app in due:
        with st.container(border=True, key=f"jf-card-due-{app['id']}"):
            st.markdown(f"**{app['company']}** — {app['position']}")
            st.caption(f"Envoyée le {str(app['applied_at'])[:10]} · relance prévue le "
                       f"{app['follow_up_at']}")
            with st.container(horizontal=True):
                if st.button("Rédiger une relance", key=f"draft-{app['id']}",
                             icon=":material/edit:"):
                    from jobfather.coaching import followup_message
                    from jobfather.cv.generate import friendly_llm_error

                    with st.spinner("Rédaction…"):
                        try:
                            st.session_state[f"followup_{app['id']}"] = followup_message(
                                cfg, job_of(app), str(app["applied_at"]))
                        except Exception as exc:
                            st.error(friendly_llm_error(exc), icon=":material/error:")
                if st.button("Marquer relancée", key=f"done-{app['id']}", icon=":material/done:"):
                    note = f"Relancée le {date.today():%d/%m/%Y}"
                    store.update_application(
                        app["id"], follow_up_at=(date.today() + timedelta(days=days)).isoformat(),
                        notes=f"{app['notes']}\n{note}" if app.get("notes") else note)
                    st.toast(f"Prochaine relance dans {days} jours.", icon=":material/check:")
                    st.rerun()
            if msg := st.session_state.get(f"followup_{app['id']}"):
                st.text_area("Message de relance (modifiable)", msg, height=180,
                             key=f"followup_text_{app['id']}")

# ---- Pipeline -------------------------------------------------------------------
section("Pipeline", "Où en est chaque candidature.",
        "Change le statut d'une carte pour la déplacer ; passe-la en « Entretien » pour "
        "préparer l'entretien.", left=True)
view = st.segmented_control("Vue", ["Tableau de bord", "Tableau"], default="Tableau de bord",
                            key="apps_view", label_visibility="collapsed")

if view == "Tableau":
    table = pd.DataFrame(apps)[["id", "applied_at", "company", "position", "status",
                                "follow_up_at", "notes", "url"]]
    table["follow_up_at"] = pd.to_datetime(table["follow_up_at"], errors="coerce").dt.date
    st.data_editor(
        table, key="apps_editor", hide_index=True, on_change=save_edits, args=(table,),
        disabled=["applied_at", "company", "position", "url"],
        column_config={
            "id": None,
            "applied_at": st.column_config.TextColumn("Date"),
            "company": st.column_config.TextColumn("Entreprise"),
            "position": st.column_config.TextColumn("Poste"),
            "status": st.column_config.SelectboxColumn("Statut", options=OUTCOMES, required=True),
            "follow_up_at": st.column_config.DateColumn("Relance", format="YYYY-MM-DD"),
            "notes": st.column_config.TextColumn("Notes", width="large"),
            "url": st.column_config.LinkColumn("Lien", display_text="ouvrir ↗"),
        },
        alt="Candidatures modifiables : statut, date de relance et notes",
    )
else:
    for col, status in zip(st.columns(len(BOARD)), BOARD, strict=True):
        items = [a for a in apps if a["status"] == status]
        with col:
            st.markdown(f"**{status}** · {len(items)}")
            for a in items:
                with st.container(border=True, key=f"jf-card-app-{a['id']}"):
                    st.markdown(f"**{a['company']}**")
                    st.caption(f"{a['position']} · {str(a['applied_at'])[:10]}")
                    st.selectbox("Statut", OUTCOMES, index=OUTCOMES.index(status),
                                 key=f"move-{a['id']}", label_visibility="collapsed",
                                 on_change=move, args=(a["id"],))
                    if status in ("Envoyée", "Entretien") and st.button(
                            "Préparer l'entretien", key=f"prep-{a['id']}",
                            icon=":material/record_voice_over:", width="stretch"):
                        interview_drawer(a)

with st.expander("Historique complet", icon=":material/history:"):
    history = pd.DataFrame(store.list_applications())
    history = history.assign(statut=history["status"].map(lambda s: [s]))
    st.dataframe(
        history[["applied_at", "company", "position", "platform", "ai_score", "statut",
                 "url", "cv_pdf_path"]],
        hide_index=True,
        column_config={
            "applied_at": st.column_config.TextColumn("Date"),
            "company": st.column_config.TextColumn("Entreprise"),
            "position": st.column_config.TextColumn("Poste"),
            "platform": st.column_config.TextColumn("Source"),
            "ai_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                        format="%d"),
            "statut": st.column_config.MultiselectColumn("Statut", options=OUTCOMES,
                                                         color=_COLORS),
            "url": st.column_config.LinkColumn("Lien", display_text="ouvrir ↗"),
            "cv_pdf_path": st.column_config.TextColumn("CV utilisé"),
        },
        alt="Historique de toutes les étapes de candidature",
    )
