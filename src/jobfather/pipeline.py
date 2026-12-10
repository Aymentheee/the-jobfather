"""Reusable collection + scoring pipeline shared by the CLI and the web UI.

Functions here are silent (no printing) and report progress through optional
callbacks, so any front-end can drive them.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from .config import Config
from .dedup import JobStore
from .models import Job
from .scoring import Scorer


def collect_offers(
    cfg: Config, extra_urls: Iterable[str] | None = None
) -> tuple[list[Job], list[str]]:
    """Run every enabled source. Returns (jobs, errors); a failing source does
    not abort the others."""
    jobs: list[Job] = []
    errors: list[str] = []

    if cfg.sources.jobspy.enabled and cfg.search.keywords:
        from .scraping.jobspy_source import JobSpySource

        try:
            jobs += JobSpySource(
                cfg.sources.jobspy, cfg.search.keywords, countries=cfg.location.countries
            ).fetch()
        except Exception as exc:
            errors.append(f"jobspy: {exc}")

    cb = cfg.sources.company_boards
    if cb.enabled and cb.companies:
        from .scraping.ats_boards import AtsBoardSource

        try:
            jobs += AtsBoardSource(
                cb,
                cfg.search.keywords,
                cfg.location.countries,
                domains=cfg.search.target_domains,
            ).fetch()
        except Exception as exc:
            errors.append(f"company_boards: {exc}")

    if cfg.sources.wttj.enabled and cfg.search.keywords:
        from .scraping.wttj import WttjSource

        try:
            jobs += WttjSource(
                cfg.sources.wttj, cfg.search.keywords, headless=cfg.browser.headless
            ).fetch()
        except Exception as exc:
            errors.append(f"wttj: {exc}")

    urls = list(cfg.sources.direct.urls) + list(extra_urls or [])
    if urls:
        from .scraping.direct import fetch_direct

        for url in urls:
            try:
                jobs.append(fetch_direct(url, headless=cfg.browser.headless))
            except Exception as exc:
                errors.append(f"{url}: {exc}")

    return jobs, errors


def dedup_new(jobs: list[Job], store: JobStore, fresh: bool = False) -> list[Job]:
    """Keep only offers not already in the SQLite cache (unless ``fresh``)."""
    return [j for j in jobs if fresh or not store.is_seen(j.dedup_hash())]


def score_and_store(
    cfg: Config,
    jobs: list[Job],
    store: JobStore,
    delay: float = 0.0,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Score each job, persist non-errored ones (errored = retried next run).

    Returns ``{"kept": [(job, score, reasons)...], "rejected": int, "errored": int}``.
    """
    scorer = Scorer(cfg)
    kept: list[tuple[Job, int, str]] = []
    n_rejected = n_errored = 0
    total = len(jobs)

    for i, job in enumerate(jobs):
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
