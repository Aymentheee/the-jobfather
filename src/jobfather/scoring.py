"""Language detection, cheap hard filters, and LLM relevance scoring (0-100)."""

from __future__ import annotations

from .config import Config
from .llm import LLMClient
from .models import Job, ScoredJob, ScoreResult

_SYSTEM = """You are a strict recruiter assistant filtering job offers for a candidate.
Score how well the offer matches the candidate's HARD criteria from 0 to 100.
Be conservative: reject false positives (wrong domain, wrong contract type, wrong
country, or a duration outside the required range) by setting "rejected": true and a
low score. Only genuinely matching offers deserve a high score.
Reply with ONLY a JSON object:
{"score": <int 0-100>, "language": "<fr|en>", "rejected": <bool>, "reasons": "<short>"}"""


def detect_language(job: Job, default: str = "fr") -> str:
    """Return 'fr' or 'en' for the offer, falling back to ``default``."""
    text = f"{job.title}\n{job.description}".strip()
    if not text:
        return default
    try:
        from langdetect import DetectorFactory, detect

        DetectorFactory.seed = 0  # deterministic
        lang = detect(text)
    except Exception:
        return default
    return lang if lang in ("fr", "en") else default


class Scorer:
    def __init__(self, cfg: Config, llm: LLMClient | None = None) -> None:
        self.cfg = cfg
        self.llm = llm or LLMClient()

    # -- cheap pre-filter (no LLM call) ----------------------------------
    def hard_rejected(self, job: Job) -> str | None:
        """Return a rejection reason, or None if the offer passes."""
        haystack = f"{job.title} {job.description}".lower()
        for kw in self.cfg.filters.blacklist_keywords:
            if kw.lower() in haystack:
                return f"blacklisted keyword: {kw}"
        company = (job.company or "").lower()
        for c in self.cfg.filters.blacklist_companies:
            if c.lower() in company:
                return f"blacklisted company: {c}"
        return None

    # -- LLM scoring ------------------------------------------------------
    def _criteria_block(self) -> str:
        s, loc = self.cfg.search, self.cfg.location
        d = s.duration_weeks
        duration = (
            f"{d.min or '?'}-{d.max or '?'} weeks"
            if (d.min or d.max) else "no duration constraint"
        )
        return (
            f"- Target domains: {', '.join(s.target_domains) or 'any'}\n"
            f"- Contract types: {', '.join(s.contract_types) or 'any'}\n"
            f"- Duration: {duration}\n"
            f"- Availability windows: {', '.join(s.availability) or 'any'}\n"
            f"- Countries: {', '.join(loc.countries) or 'any'}\n"
            f"- Cities: {', '.join(loc.cities) or 'any'}\n"
            f"- Remote acceptable: {loc.remote}"
        )

    def score(self, job: Job) -> ScoreResult:
        reason = self.hard_rejected(job)
        if reason:
            return ScoreResult(
                score=0,
                language=detect_language(job, self.cfg.default_language),
                rejected=True,
                reasons=reason,
            )
        user = (
            "CANDIDATE HARD CRITERIA:\n"
            f"{self._criteria_block()}\n\n"
            "JOB OFFER:\n"
            f"{job.to_scoring_text()}"
        )
        try:
            data = self.llm.complete_json(_SYSTEM, user)
            result = ScoreResult.model_validate(data)
        except Exception as exc:  # network / rate-limit / malformed output
            return ScoreResult(
                score=0,
                language=detect_language(job, self.cfg.default_language),
                rejected=True,
                error=True,
                reasons=f"scoring error: {type(exc).__name__}: {str(exc)[:120]}",
            )
        if result.language not in ("fr", "en"):
            result.language = detect_language(job, self.cfg.default_language)
        return result

    def score_all(self, jobs: list[Job]) -> list[ScoredJob]:
        """Score every job; keep those >= min_score and not rejected."""
        kept: list[ScoredJob] = []
        for job in jobs:
            res = self.score(job)
            job.language = res.language
            if not res.rejected and res.score >= self.cfg.filters.min_score:
                kept.append(
                    ScoredJob(
                        job=job,
                        score=res.score,
                        language=res.language,
                        reasons=res.reasons,
                    )
                )
        kept.sort(key=lambda sj: sj.score, reverse=True)
        return kept
