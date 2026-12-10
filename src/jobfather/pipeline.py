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
from .models import Job
from .scoring import Scorer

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

    if cfg.sources.jobspy.enabled and cfg.search.keywords and not stopped():
        from .scraping.jobspy_source import JobSpySource

        try:
            jobs += JobSpySource(
                cfg.sources.jobspy, cfg.search.keywords, countries=cfg.location.countries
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
                cfg.location.countries,
                domains=cfg.search.target_domains,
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
    """Score each job, persist non-errored ones (errored = retried next run).

    Returns ``{"kept": [(job, score, reasons)...], "rejected": int, "errored": int}``.
    Unscored jobs left when ``should_stop`` fires are simply not cached, so the
    next run picks them up again.
    """
    scorer = Scorer(cfg)
    kept: list[tuple[Job, int, str]] = []
    n_rejected = n_errored = 0
    total = len(jobs)

    for i, job in enumerate(jobs):
        if should_stop and should_stop():
            break
        res = scorer.score(job)
        job.language = res.language
        if res.error:
            n_errored += 1
        else:
            keep = (not res.rejected) and res.score >= cfg.filters.min_score
            store.upsert_job(
                job, score=res.score, status="scored" if keep else "rejected",
                reasons=res.reasons,
            )
            if keep:
                kept.append((job, res.score, res.reasons))
            else:
                n_rejected += 1
        if on_progress:
            on_progress(i + 1, total)
        if delay and i < total - 1:
            time.sleep(delay)

    kept.sort(key=lambda t: t[1], reverse=True)
    return {"kept": kept, "rejected": n_rejected, "errored": n_errored}
