"""Reusable collection + scoring pipeline shared by the CLI and the web UI.

Functions here are silent (no printing) and report progress through optional
callbacks, so any front-end can drive them — including a background thread
that can be asked to stop between steps.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from .config import Config
from .dedup import JobStore
from .geo import geo_filter
from .models import Job
from .scoring import TRIAGE_REASON, Scorer, detect_language

Progress = Callable[[str], None]
StopFlag = Callable[[], bool]


def collect_offers(
    cfg: Config,
    extra_urls: Iterable[str] | None = None,
    on_progress: Progress | None = None,
    should_stop: StopFlag | None = None,
) -> tuple[list[Job], list[str]]:
    """Run every enabled source. Returns (jobs, errors); a failing source does
    not abort the others. ``on_progress`` receives "<source> — <detail>" lines."""
    jobs: list[Job] = []
    errors: list[str] = []

    def report(source: str) -> Progress:
        return lambda detail: on_progress(f"{source} — {detail}") if on_progress else None

    def stopped() -> bool:
        return bool(should_stop and should_stop())

    geo = geo_filter(cfg.location)  # countries + regions, minus exclusions

    if cfg.sources.jobspy.enabled and cfg.search.keywords and not stopped():
        from .scraping.jobspy_source import JobSpySource

        try:
            jobs += JobSpySource(
                cfg.sources.jobspy, cfg.search.keywords, countries=geo.countries
            ).fetch(on_progress=report("LinkedIn & Indeed"), should_stop=should_stop)
        except Exception as exc:
            errors.append(f"jobspy: {exc}")

    cb = cfg.sources.company_boards
    if cb.enabled and cb.companies and not stopped():
        from .scraping.ats_boards import AtsBoardSource

        try:
            jobs += AtsBoardSource(
                cb,
                cfg.search.keywords,
                geo.countries,
                domains=cfg.search.target_domains,
                geo=geo,
                contract_types=cfg.search.contract_types,
            ).fetch(on_progress=report("Career boards"), should_stop=should_stop)
        except Exception as exc:
            errors.append(f"company_boards: {exc}")

    if cfg.sources.wttj.enabled and cfg.search.keywords and not stopped():
        from .scraping.wttj import WttjSource

        report("Welcome to the Jungle")("recherche…")
        try:
            jobs += WttjSource(
                cfg.sources.wttj, cfg.search.keywords, headless=cfg.browser.headless
            ).fetch()
        except Exception as exc:
            errors.append(f"wttj: {exc}")

    urls = list(cfg.sources.direct.urls) + list(extra_urls or [])
    if urls and not stopped():
        from .scraping.direct import fetch_direct

        for n, url in enumerate(urls, 1):
            report("URL directe")(f"{n}/{len(urls)}")
            try:
                jobs.append(fetch_direct(url, headless=cfg.browser.headless))
            except Exception as exc:
                errors.append(f"{url}: {exc}")

    # The same offer can be listed twice (multi-location boards, overlapping
    # sources): keep one per dedup hash so it is not scored twice.
    unique = {}
    for job in jobs:
        unique.setdefault(job.dedup_hash(), job)
    return list(unique.values()), errors


def dedup_new(jobs: list[Job], store: JobStore, fresh: bool = False) -> list[Job]:
    """Keep only offers not already in the SQLite cache (unless ``fresh``)."""
    return [j for j in jobs if fresh or not store.is_seen(j.dedup_hash())]


def score_and_store(
    cfg: Config,
    jobs: list[Job],
    store: JobStore,
    delay: float = 0.0,
    on_progress: Callable[[int, int], None] | None = None,
    should_stop: StopFlag | None = None,
) -> dict:
    """Score jobs as cheaply as possible and persist the verdicts.

    1. Free verdicts: blacklist hits, and offers already scored under another
       source (same company + title) reuse that verdict.
    2. Triage (``filters.triage``): one LLM call per ``triage_batch`` offers drops
       clear mismatches from their title/company/location alone.
    3. Detailed scoring of the survivors, ``score_batch`` offers per call.
    Duplicates inside ``jobs`` are scored once. Errored jobs (network/quota) and
    jobs left when ``should_stop`` fires are not cached, so the next run retries
    them. ``delay`` seconds separate LLM calls.

    Returns ``{"kept": [(job, score, reasons)...], "rejected", "errored", "triaged",
    "reused", "llm_calls"}``.
    """
    flt = cfg.filters
    scorer = Scorer(cfg)
    stop = should_stop or (lambda: False)
    kept: list[tuple[Job, int, str]] = []
    stats = {"rejected": 0, "errored": 0, "triaged": 0, "reused": 0, "llm_calls": 0}
    total, done = len(jobs), 0

    def advance(n: int) -> None:
        nonlocal done
        done += n
        if on_progress:
            on_progress(done, total)

    def record(job: Job, score: int, rejected: bool, reasons: str) -> None:
        keep = (not rejected) and score >= flt.min_score
        store.upsert_job(job, score=score, status="scored" if keep else "rejected",
                         reasons=reasons)
        if keep:
            kept.append((job, score, reasons))
        else:
            stats["rejected"] += 1

    def llm_call() -> None:
        if delay and stats["llm_calls"]:
            time.sleep(delay)
        stats["llm_calls"] += 1

    # 1) Free verdicts; group the rest by offer identity (one LLM verdict per group).
    index = store.scored_index()
    groups: dict[str, list[Job]] = {}
    for job in jobs:
        prior = index.get(job.offer_key())
        reason = scorer.hard_rejected(job)
        if reason:
            job.language = detect_language(job, cfg.default_language)
            record(job, 0, True, reason)
            advance(1)
        elif prior is not None:
            job.language = detect_language(job, cfg.default_language)
            score, status, why = prior
            record(job, score, status == "rejected", f"Même offre déjà scorée — {why or ''}")
            stats["reused"] += 1
            advance(1)
        else:
            groups.setdefault(job.offer_key(), []).append(job)
    leaders = [g[0] for g in groups.values()]

    # 2) Batched triage on titles.
    survivors = leaders
    if flt.triage and leaders:
        survivors = []
        size = max(1, flt.triage_batch)
        for i in range(0, len(leaders), size):
            if stop():
                break
            chunk = leaders[i:i + size]
            llm_call()
            verdicts = scorer.triage(chunk)
            for job, ok in zip(chunk, verdicts or [None] * len(chunk), strict=True):
                group = groups[job.offer_key()]
                if ok is None:
                    stats["errored"] += len(group)
                    advance(len(group))
                elif ok:
                    survivors.append(job)
                else:
                    for j in group:
                        j.language = detect_language(j, cfg.default_language)
                        record(j, 0, True, TRIAGE_REASON)
                    stats["triaged"] += len(group)
                    advance(len(group))

    # 3) Detailed scoring, several offers per call.
    size = max(1, flt.score_batch)
    for i in range(0, len(survivors), size):
        if stop():
            break
        chunk = survivors[i:i + size]
        llm_call()
        for job, res in zip(chunk, scorer.score_batch(chunk), strict=True):
            group = groups[job.offer_key()]
            if res.error:
                stats["errored"] += len(group)
            else:
                for j in group:
                    j.language = res.language
                    record(j, res.score, res.rejected, res.reasons)
                stats["reused"] += len(group) - 1
            advance(len(group))

    kept.sort(key=lambda t: t[1], reverse=True)
    return {"kept": kept, **stats}
