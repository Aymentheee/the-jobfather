-- The Jobfather — local SQLite schema
-- seen_jobs: dedup cache of every offer the bot has encountered.
-- applications: one row per application attempt (mirrors the Google Sheets log).

CREATE TABLE IF NOT EXISTS seen_jobs (
    job_hash    TEXT PRIMARY KEY,          -- stable dedup key (platform + external id / url)
    platform    TEXT,                      -- linkedin | indeed | wttj | workday | greenhouse | lever | smartrecruiters
    external_id TEXT,
    url         TEXT,
    title       TEXT,
    company     TEXT,
    location    TEXT,
    language    TEXT,                       -- detected offer language (fr | en | ...)
    score       INTEGER,                    -- LLM score 0-100
    status      TEXT DEFAULT 'new',         -- new | scored | rejected | applied | skipped | error
    first_seen  TEXT DEFAULT (datetime('now')),
    last_seen   TEXT DEFAULT (datetime('now'))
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
    cv_pdf_path TEXT,                        -- exact PDF sent
    status      TEXT                         -- Envoyée | Ignorée | Erreur
);

CREATE INDEX IF NOT EXISTS idx_seen_status ON seen_jobs(status);
CREATE INDEX IF NOT EXISTS idx_app_company ON applications(company);
