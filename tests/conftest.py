"""Shared fixtures: an isolated SQLite store, a config, and a scriptable fake LLM."""

from __future__ import annotations

import re

import pytest

from jobfather.config import Config
from jobfather.dedup import JobStore
from jobfather.models import Job


class FakeLLM:
    """Stands in for LLMClient: triage drops titles containing "Senior"; detailed
    scoring gives 80 to internships and 10 to anything else. Records every call."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[str] = []
        self.fail = fail

    def complete_json(self, system: str, user: str) -> dict:
        self.calls.append("triage" if "triage" in system else "score")
        if self.fail:
            raise RuntimeError("429 quota exceeded")
        if "triage" in system:
            lines = re.findall(r"^(\d+)\. (.*?) \|", user, re.M)
            return {"drop": [int(i) for i, title in lines if "Senior" in title]}
        offers = re.findall(r"### OFFER (\d+)\nTitle: (.*)", user)
        if not offers:  # single-offer prompt
            title = re.search(r"Title: (.*)", user).group(1)
            return self._verdict(title)
        return {"results": [{"id": int(i), **self._verdict(t)} for i, t in offers]}

    @staticmethod
    def _verdict(title: str) -> dict:
        intern = "intern" in title.lower()
        return {"score": 80 if intern else 10, "language": "en", "rejected": not intern,
                "reasons": "fake"}


@pytest.fixture
def store(tmp_path) -> JobStore:
    return JobStore(tmp_path / "jobs.sqlite")


@pytest.fixture
def cfg() -> Config:
    return Config.model_validate({
        "search": {"keywords": ["Data Analyst"], "target_domains": ["Data", "Cybersecurity"],
                   "contract_types": ["internship"]},
        "location": {"countries": ["Singapore", "Japan"]},
        "filters": {"min_score": 60, "triage_batch": 20, "score_batch": 5},
    })


@pytest.fixture
def fake_llm(monkeypatch) -> FakeLLM:
    from jobfather import pipeline
    from jobfather.scoring import Scorer

    llm = FakeLLM()
    monkeypatch.setattr(pipeline, "Scorer", lambda c: Scorer(c, llm=llm))
    return llm


def make_job(title: str, company: str = "Acme", platform: str = "greenhouse",
             ext: str | None = None, location: str = "Singapore") -> Job:
    ext = ext or f"{company}-{title}"
    return Job(platform=platform, title=title, company=company, url=f"https://x/{ext}",
               external_id=ext, location=location, description="desc")
