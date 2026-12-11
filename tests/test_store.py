"""JobStore: migrations, verdict index, application pipeline and follow-ups."""

from __future__ import annotations

import sqlite3

from conftest import make_job

from jobfather.dedup import JobStore


def test_migrates_an_old_database(tmp_path):
    db = tmp_path / "old.sqlite"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE seen_jobs (job_hash TEXT PRIMARY KEY, platform TEXT, external_id TEXT,
            url TEXT, title TEXT, company TEXT, location TEXT, language TEXT, score INTEGER,
            status TEXT DEFAULT 'new', first_seen TEXT, last_seen TEXT);
        CREATE TABLE applications (id INTEGER PRIMARY KEY AUTOINCREMENT, job_hash TEXT,
            applied_at TEXT DEFAULT (datetime('now')), company TEXT, position TEXT,
            platform TEXT, url TEXT, ai_score INTEGER, cv_pdf_path TEXT, status TEXT);
        INSERT INTO seen_jobs (job_hash, title, company, score) VALUES ('h1', 'T', 'C', 80);
    """)
    con.commit()
    con.close()
    store = JobStore(db)  # must add the new columns without losing data
    store.set_description("h1", "full text")
    assert store.get_job("h1")["description"] == "full text"
    store.record_application(make_job("Intern"), 80, None, "Envoyée")
    assert store.pipeline()[0]["follow_up_at"]


def test_upsert_keeps_description_and_reasons(store):
    job = make_job("Data Intern")
    store.upsert_job(job, score=70, status="scored", reasons="good fit")
    job.description = ""                       # a later sighting without text
    store.upsert_job(job, status="prepared")
    row = store.get_job(job.dedup_hash())
    assert (row["description"], row["reasons"], row["score"]) == ("desc", "good fit", 70)


def test_scored_index_is_source_independent(store):
    store.upsert_job(make_job("Data Analyst Intern", company="Grab"), score=88, status="scored")
    assert store.scored_index()["grab|data analyst intern"][0] == 88


def test_followups(store):
    job = make_job("Data Intern")
    store.upsert_job(job, score=80, status="scored")
    store.record_application(job, 80, "cv.pdf", "Préparée")
    app = store.pipeline()[0]
    assert app["follow_up_at"] is None                 # nothing to chase yet

    store.update_application(app["id"], status="Envoyée", follow_up_days=7)
    app = store.pipeline()[0]
    assert app["follow_up_at"] and store.due_followups() == []
    assert store.get_job(job.dedup_hash())["status"] == "applied"   # offer mirrors it

    store.update_application(app["id"], follow_up_at="2000-01-01")
    assert [a["id"] for a in store.due_followups()] == [app["id"]]

    store.update_application(app["id"], status="Entretien")
    assert store.due_followups() == []
    assert store.get_job(job.dedup_hash())["status"] == "interview"


def test_pipeline_keeps_latest_step_per_offer(store):
    job = make_job("Data Intern")
    store.record_application(job, 80, None, "Préparée")
    store.record_application(job, 80, None, "Envoyée")
    other = make_job("Security Intern")
    store.record_application(other, 70, None, "Préparée")
    statuses = {a["position"]: a["status"] for a in store.pipeline()}
    assert statuses == {"Data Intern": "Envoyée", "Security Intern": "Préparée"}
    assert len(store.list_applications()) == 3
