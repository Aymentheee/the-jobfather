"""Préparer — tailor a CV + cover letter for one offer (free, no browser)."""

from __future__ import annotations

import streamlit as st

from jobfather.ui_common import (
    STATUS_LABELS,
    clean,
    get_store,
    load_config,
    offers_dataframe,
    page_header,
    prepare_offer,
    render_prepared,
    score_of,
)

cfg = load_config()
store = get_store(cfg.tracking.sqlite.db_path)

page_header(
    "Gratuit · sans navigateur",
    'Préparer une <span class="gold">candidature.</span>',
    "Choisis une offre : The Jobfather adapte ton CV LaTeX (1 page, uniquement des faits "
    "de ton profil) et rédige la lettre dans la langue de l'offre. Tu l'envoies toi-même.",
)

df = offers_dataframe(store)
if df.empty:
    st.info("Aucune offre en base. Lance d'abord un scraping.", icon=":material/travel_explore:")
    st.page_link("app_pages/scrape.py", label="Aller au scraper", icon=":material/arrow_forward:")
    st.stop()

include_rejected = st.toggle("Inclure les offres rejetées par l'IA", value=False)
cands = df[df["status"] != "expired"]
if not include_rejected:
    cands = cands[cands["status"] != "rejected"]
cands = cands.reset_index(drop=True)
if cands.empty:
    st.caption("Aucune offre éligible — active « Inclure les offres rejetées ».")
    st.stop()


def _label(i: int) -> str:
    r = cands.iloc[i]
    s = score_of(r.to_dict())
    return f"{r['title']} — {r['company']}" + ("" if s is None else f" · {s}/100")


with st.container(border=True, key="jf-card-prepare"):
    idx = st.selectbox("Offre", range(len(cands)), format_func=_label)
    row = cands.iloc[idx].to_dict()
    status = clean(row.get("status")) or "new"
    st.caption(" · ".join(x for x in [
        clean(row.get("platform")), clean(row.get("location")),
        STATUS_LABELS.get(status, status),
    ] if x))
    go = st.button("Générer le CV + la lettre", type="primary", key="jf-btn-prepare",
                   icon=":material/auto_awesome:")

if go:
    prepare_offer(cfg, store, row)
render_prepared(cfg, row)
