"""SQLite-backed dedup cache and application log.

Self-initialises the schema so a fresh clone works without a manual migration.
Also used later by the Google Sheets connector (Module 4) to mirror applications.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .models import Job, offer_key

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_jobs (
    job_hash    TEXT PRIMARY KEY,
    platform    TEXT,
    external_id TEXT,
    url         TEXT,
    title       TEXT,
    company     TEXT,
    location    TEXT,
    language    TEXT,
    score       INTEGER,
    status      TEXT DEFAULT 'new',
    first_seen  TEXT DEFAULT (datetime('now')),
    last_seen   TEXT DEFAULT (datetime('now')),
    description TEXT,
    reasons     TEXT
);
CREATE TABLE IF NOT EXISTS applications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_hash    TEXT REFERENCES seen_jobs(job_hash),
    applied_at  TEXT DEFAULT (datetime('now')),
    company     TEXT,
    position    TEXT,
    platform    TEXT,
    url         TEXT,
    ai_score    INTEGER,
    cv_pdf_path TEXT,
    status      TEXT,
    notes       TEXT,
    follow_up_at TEXT,
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS scrape_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT,
    finished_at TEXT,
    origin      TEXT,
    state       TEXT,
    collected   INTEGER,
    new         INTEGER,
    kept        INTEGER,
    rejected    INTEGER,
    triaged     INTEGER,
    errored     INTEGER,
    llm_calls   INTEGER,
    errors      TEXT
);
CREATE INDEX IF NOT EXISTS idx_seen_status ON seen_jobs(status);
CREATE INDEX IF NOT EXISTS idx_app_company ON applications(company);
"""


# Application pipeline (as logged in Sheets / the applications table), in board order,
# and the matching offer status in seen_jobs.
APPLICATION_TO_OFFER_STATUS = {
    "Préparée": "prepared", "Envoyée": "applied", "Entretien": "interview",
    "Offre reçue": "offer", "Refusée": "declined", "Ignorée": "skipped", "Erreur": "error",
}


def _today() -> str:
    """UTC date, matching SQLite's date('now')."""
    return datetime.now(UTC).strftime("%Y-%m-%d")


class JobStore:
    """Thin wrapper over the local SQLite database."""

    def __init__(self, db_path: str | Path = "data/seen_jobs.sqlite") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)
            # Databases created by older versions lack these columns.
            for table, new_cols in (("seen_jobs", ("description", "reasons")),
                                    ("applications", ("notes", "follow_up_at", "updated_at"))):
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
                for col in new_cols:
                    if col not in cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def is_seen(self, job_hash: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM seen_jobs WHERE job_hash = ?", (job_hash,)
            ).fetchone()
            return row is not None

    def upsert_job(
        self,
        job: Job,
        score: int | None = None,
        status: str = "new",
        reasons: str | None = None,
    ) -> None:
        h = job.dedup_hash()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO seen_jobs
                    (job_hash, platform, external_id, url, title, company,
                     location, language, score, status, description, reasons)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_hash) DO UPDATE SET
                    score       = COALESCE(excluded.score, seen_jobs.score),
                    status      = excluded.status,
                    language    = COALESCE(excluded.language, seen_jobs.language),
                    description = COALESCE(excluded.description, seen_jobs.description),
                    reasons     = COALESCE(excluded.reasons, seen_jobs.reasons),
                    last_seen   = datetime('now')
                """,
                (h, job.platform, job.external_id, job.url, job.title, job.company,
                 job.location, job.language, score, status,
                 job.description or None, reasons or None),
            )

    def list_seen(self, limit: int = 2000) -> list[dict]:
        """Return cached offers, best score first (used by the UI table)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM seen_jobs "
                "ORDER BY (score IS NULL), score DESC, last_seen DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    _RUN_FIELDS = ("started_at", "finished_at", "origin", "state", "collected", "new", "kept",
                   "rejected", "triaged", "errored", "llm_calls", "errors")

    def record_scrape_run(self, **fields) -> None:
        """Log one collection run (UI background scraper or `jobfather watch`)."""
        values = [fields.get(k) for k in self._RUN_FIELDS]
        with self._conn() as conn:
            conn.execute(f"INSERT INTO scrape_runs ({', '.join(self._RUN_FIELDS)}) "
                         f"VALUES ({', '.join('?' * len(self._RUN_FIELDS))})", values)

    def list_scrape_runs(self, limit: int = 20) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM scrape_runs ORDER BY id DESC LIMIT ?",
                                (limit,)).fetchall()
            return [dict(r) for r in rows]

    def scored_index(self) -> dict[str, tuple[int, str, str | None]]:
        """offer_key -> (score, status, reasons) of every offer already scored, so
        the same role found again (other source, later run) costs no LLM call."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT company, title, score, status, reasons FROM seen_jobs "
                "WHERE score IS NOT NULL ORDER BY last_seen"
            ).fetchall()
        return {offer_key(r["company"], r["title"]): (r["score"], r["status"], r["reasons"])
                for r in rows}

    def list_applications(self, limit: int = 2000) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM applications ORDER BY applied_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def status_counts(self) -> dict[str, int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM seen_jobs GROUP BY status"
            ).fetchall()
            return {r["status"]: r["n"] for r in rows}

    def set_description(self, job_hash: str, description: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE seen_jobs SET description = ? WHERE job_hash = ?",
                         (description[:8000], job_hash))

    def get_job(self, job_hash: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM seen_jobs WHERE job_hash = ?",
                               (job_hash,)).fetchone()
            return dict(row) if row else None

    def update_status(self, job_hash: str, status: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE seen_jobs SET status = ?, last_seen = datetime('now') "
                "WHERE job_hash = ?",
                (status, job_hash),
            )

    def record_application(
        self,
        job: Job,
        ai_score: int | None,
        cv_pdf_path: str | None,
        status: str,
        follow_up_days: int = 7,
    ) -> None:
        """Mirror a Google Sheets application row locally (used from Module 4).
        A sent application gets a follow-up reminder ``follow_up_days`` later."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO applications
                    (job_hash, company, position, platform, url, ai_score,
                     cv_pdf_path, status, follow_up_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?,
                        CASE WHEN ? = 'Envoyée' THEN date('now', ?) END, datetime('now'))
                """,
                (job.dedup_hash(), job.company, job.title, job.platform, job.url,
                 ai_score, cv_pdf_path, status, status, f"+{follow_up_days} days"),
            )

    def pipeline(self) -> list[dict]:
        """Latest application row per offer (the follow-up board), newest first."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT a.* FROM applications a
                JOIN (SELECT job_hash, MAX(id) AS id FROM applications GROUP BY job_hash) l
                  ON a.id = l.id
                ORDER BY a.applied_at DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def update_application(self, app_id: int, follow_up_days: int = 7, **fields) -> None:
        """Update status / notes / follow_up_at of one application row. A status
        change is mirrored on the offer; moving to "Envoyée" schedules a follow-up."""
        allowed = {k: v for k, v in fields.items() if k in ("status", "notes", "follow_up_at")}
        if not allowed:
            return
        sets = ", ".join(f"{k} = ?" for k in allowed)
        with self._conn() as conn:
            conn.execute(f"UPDATE applications SET {sets}, updated_at = datetime('now') "
                         "WHERE id = ?", (*allowed.values(), app_id))
            status = allowed.get("status")
            if status == "Envoyée" and "follow_up_at" not in allowed:
                conn.execute("UPDATE applications SET follow_up_at = date('now', ?) "
                             "WHERE id = ? AND follow_up_at IS NULL",
                             (f"+{follow_up_days} days", app_id))
            if status in APPLICATION_TO_OFFER_STATUS:
                conn.execute(
                    "UPDATE seen_jobs SET status = ?, last_seen = datetime('now') WHERE job_hash = "
                    "(SELECT job_hash FROM applications WHERE id = ?)",
                    (APPLICATION_TO_OFFER_STATUS[status], app_id))

    def due_followups(self) -> list[dict]:
        """Sent applications whose follow-up date has come."""
        return [a for a in self.pipeline()
                if a["status"] == "Envoyée" and a.get("follow_up_at")
                and str(a["follow_up_at"]) <= _today()]
