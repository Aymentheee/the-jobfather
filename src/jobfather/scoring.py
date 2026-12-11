"""Language detection, cheap hard filters, and LLM relevance scoring (0-100)."""

from __future__ import annotations

import re

from .config import BackgroundItem, Config
from .geo import geo_filter
from .llm import LLMClient
from .models import Job, ScoredJob, ScoreResult

_SYSTEM = """You are a strict recruiter assistant filtering job offers for a candidate.
Score how well the offer matches the candidate's HARD criteria from 0 to 100.
Be conservative: reject false positives (wrong domain, wrong contract type, wrong
country, or a duration outside the required range) by setting "rejected": true and a
low score. Only genuinely matching offers deserve a high score.
Reply with ONLY a JSON object:
{"score": <int 0-100>, "language": "<fr|en>", "rejected": <bool>, "reasons": "<short>"}"""

# Cheap first pass: one call triages a whole batch from title/company/location only,
# so the detailed (description-sized) scoring runs only on plausible offers.
_TRIAGE_SYSTEM = """You triage job offers for a candidate before a detailed review.
For each numbered offer you only see: title | company | location.
Decide whether it is PLAUSIBLY relevant to the candidate's hard criteria.
Optimise for recall: when in doubt, KEEP.
- A title WITHOUT "intern"/"stage" is NOT a reason to drop: many internships use a
  plain job title ("Data Analyst", "SMB Analytics", "Security Engineer"). Keep them.
- Keep titles in another language, generic titles, unknown or broad locations.
DROP only clear mismatches, i.e. when the title or location itself proves it:
- the title names seniority: Senior, Sr, Lead, Principal, Staff, Manager, Head,
  Director, VP, Chief, Expert, Architect (when only internships are wanted);
- the domain is obviously unrelated to the target domains (e.g. sales, nursing,
  driver, accounting when looking for Data/Cyber);
- the location is clearly outside the target countries.
Reply with ONLY a JSON object listing the clear mismatches to drop (every offer you
do not list is kept): {"drop": [<numbers of the offers to drop>]}"""

TRIAGE_REASON = "Tri rapide : hors critères d'après le titre, l'entreprise ou le lieu"

# Detailed scoring of several offers per call: the free tier caps requests per day,
# so batching is what lets an exhaustive scrape fit in the quota.
_BATCH_SYSTEM = """You are a strict recruiter assistant filtering job offers for a candidate.
You receive several numbered offers. Score EACH offer independently (do not compare
them) from 0 to 100 against the candidate's HARD criteria.
Be conservative: reject false positives (wrong domain, wrong contract type, wrong
country, or a duration outside the required range) by setting "rejected": true and a
low score. Only genuinely matching offers deserve a high score.
Reply with ONLY a JSON object with exactly one entry per offer:
{"results": [{"id": <offer number>, "score": <int 0-100>, "language": "<fr|en>",
"rejected": <bool>, "reasons": "<short>"}]}"""
_BATCH_DESCRIPTION = 2500  # chars of description per offer in a batch


def _keyword_pattern(words: list[str]) -> re.Pattern[str]:
    """Whole-word, case-insensitive match of any of ``words`` (plural "s"/"es" allowed);
    the captured group is the keyword as written in the offer."""
    alts = "|".join(re.escape(w.strip()) for w in sorted(words, key=len, reverse=True)
                    if w.strip())
    return re.compile(rf"(?<![\w-])({alts})(?:e?s)?(?![\w-])", re.IGNORECASE)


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
        self.geo = geo_filter(cfg.location)
        self.background = [(b, _keyword_pattern(b.keywords)) for b in cfg.background
                           if any(k.strip() for k in b.keywords)]

    # -- cheap pre-filter (no LLM call) ----------------------------------
    def hard_rejected(self, job: Job) -> str | None:
        """Return a rejection reason, or None if the offer passes."""
        if self.geo.classify(job.location) == "excluded":
            return f"Lieu exclu : {job.location}"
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
            f"- Countries: {', '.join(self.geo.countries) or 'any'}\n"
            f"- Excluded places: "
            f"{', '.join(loc.exclude_countries + loc.exclude_locations) or 'none'}\n"
            f"- Cities: {', '.join(loc.cities) or 'any'}\n"
            f"- Remote acceptable: {loc.remote}"
        )

    def background_match(self, job: Job) -> tuple[BackgroundItem, list[str]] | None:
        """The best-paying background item whose keywords the offer names, with the hits."""
        text = f"{job.company}\n{job.title}\n{job.description or ''}"
        best = None
        for item, pattern in self.background:
            hits = list(dict.fromkeys(h.lower() for h in pattern.findall(text)))
            if hits and (best is None or item.bonus > best[0].bonus):
                best = (item, hits)
        return best

    def _with_background(self, job: Job, res: ScoreResult) -> ScoreResult:
        """Add the background bonus to a kept verdict (never to a rejection or an error)."""
        match = None if res.rejected or res.error else self.background_match(job)
        if match:
            item, hits = match
            res.score = min(100, res.score + item.bonus)
            res.reasons = (f"{res.reasons} · atout {item.name} : {', '.join(hits[:3])} "
                           f"(+{item.bonus})").lstrip(" ·")
        return res

    def triage(self, jobs: list[Job]) -> list[bool] | None:
        """Keep/drop verdict per job from one LLM call; None if the call failed
        (the caller must then leave the batch unscored, to be retried later).

        The model lists the offers to DROP: an offer it forgets is kept, so an
        omission costs a detailed scoring call instead of a missed internship."""
        lines = [f"{i}. {j.title} | {j.company} | {j.location or 'N/A'}"
                 for i, j in enumerate(jobs)]
        user = (f"CANDIDATE HARD CRITERIA:\n{self._criteria_block()}\n\n"
                "OFFERS:\n" + "\n".join(lines))
        try:
            data = self.llm.complete_json(_TRIAGE_SYSTEM, user)
            drop = {int(i) for i in data.get("drop", [])}
        except Exception:
            return None
        return [i not in drop for i in range(len(jobs))]

    def _error(self, job: Job, exc: Exception | str) -> ScoreResult:
        detail = exc if isinstance(exc, str) else f"{type(exc).__name__}: {str(exc)[:120]}"
        return ScoreResult(score=0, language=detect_language(job, self.cfg.default_language),
                           rejected=True, error=True, reasons=f"scoring error: {detail}")

    def score_batch(self, jobs: list[Job]) -> list[ScoreResult]:
        """Score several offers in one LLM call (one result per job, same order).
        Offers the model leaves out come back as errors, to be retried later."""
        if len(jobs) == 1:
            return [self.score(jobs[0])]
        offers = "\n\n".join(f"### OFFER {i}\n{j.to_scoring_text(_BATCH_DESCRIPTION)}"
                             for i, j in enumerate(jobs))
        user = (f"CANDIDATE HARD CRITERIA:\n{self._criteria_block()}\n\n"
                f"JOB OFFERS:\n{offers}")
        try:
            items = self.llm.complete_json(_BATCH_SYSTEM, user).get("results", [])
        except Exception as exc:
            return [self._error(j, exc) for j in jobs]
        by_id: dict[int, ScoreResult] = {}
        for item in items:
            try:
                by_id[int(item["id"])] = ScoreResult.model_validate(
                    {k: item[k] for k in ("score", "language", "rejected", "reasons") if k in item})
            except Exception:
                continue
        results = []
        for i, job in enumerate(jobs):
            res = by_id.get(i) or self._error(job, "offer missing from the batch answer")
            if not res.error and res.language not in ("fr", "en"):
                res.language = detect_language(job, self.cfg.default_language)
            results.append(self._with_background(job, res))
        return results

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
            return self._error(job, exc)
        if result.language not in ("fr", "en"):
            result.language = detect_language(job, self.cfg.default_language)
        return self._with_background(job, result)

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
