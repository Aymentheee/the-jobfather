"""SQLite-backed dedup cache and application log.

Self-initialises the schema so a fresh clone works without a manual migration.
Also used later by the Google Sheets connector (Module 4) to mirror applications.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .models import Job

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
    status      TEXT
);
CREATE INDEX IF NOT EXISTS idx_seen_status ON seen_jobs(status);
CREATE INDEX IF NOT EXISTS idx_app_company ON applications(company);
"""


class JobStore:
    """Thin wrapper over the local SQLite database."""

    def __init__(self, db_path: str | Path = "data/seen_jobs.sqlite") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)
            # Databases created before the UI detail drawer lack these columns.
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(seen_jobs)")}
            for col in ("description", "reasons"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE seen_jobs ADD COLUMN {col} TEXT")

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
    ) -> None:
        """Mirror a Google Sheets application row locally (used from Module 4)."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO applications
                    (job_hash, company, position, platform, url, ai_score,
                     cv_pdf_path, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job.dedup_hash(), job.company, job.title, job.platform, job.url,
                 ai_score, cv_pdf_path, status),
            )
