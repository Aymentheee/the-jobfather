"""Core data models shared across the pipeline."""

from __future__ import annotations

import hashlib

from pydantic import BaseModel, Field


class Job(BaseModel):
    """A single job/internship offer, normalised across every source."""

    platform: str                      # linkedin | indeed | wttj | workday | greenhouse | ...
    title: str
    company: str
    url: str
    description: str = ""
    location: str | None = None
    date_posted: str | None = None
    external_id: str | None = None     # source-native id when available
    language: str | None = None        # detected offer language (fr | en | ...)

    def dedup_hash(self) -> str:
        """Stable 16-char key used for SQLite deduplication.

        Prefers the source-native id, then the URL, then a (platform/title/company)
        fallback so the same offer seen twice is never processed twice.
        """
        basis = self.external_id or self.url or f"{self.platform}|{self.title}|{self.company}"
        return hashlib.sha256(basis.strip().lower().encode("utf-8")).hexdigest()[:16]

    def to_scoring_text(self) -> str:
        """Compact representation handed to the LLM scorer."""
        return (
            f"Title: {self.title}\n"
            f"Company: {self.company}\n"
            f"Location: {self.location or 'N/A'}\n"
            f"Posted: {self.date_posted or 'N/A'}\n"
            f"Description:\n{self.description[:4000]}"
        )


class ScoreResult(BaseModel):
    """Structured verdict returned by the LLM scorer."""

    score: int = Field(ge=0, le=100)
    language: str = "en"
    rejected: bool = False
    reasons: str = ""
    error: bool = False  # True when the call failed (network/rate-limit), not a real verdict


class ScoredJob(BaseModel):
    """A job paired with its scoring verdict."""

    job: Job
    score: int
    language: str
    reasons: str = ""
