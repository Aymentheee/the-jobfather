"""Background scraping job, independent of any UI session.

Streamlit interrupts a page's script as soon as the user navigates elsewhere, so a
scrape run inline in the page would die half-way. The web UI instead starts a run
here, on its own thread, and only polls it — leaving the page no longer matters.
"""

from __future__ import annotations

import threading
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime

from .config import Config
from .dedup import JobStore
from .notify import notify_offers
from .pipeline import collect_offers, dedup_new, score_and_store
from .scoring import detect_language


@dataclass
class ScrapeRun:
    """Live state of one scraping run (read by the UI, written by the worker)."""

    use_llm: bool
    fresh: bool
    delay: float
    extra_urls: list[str]
    state: str = "running"          # running | done | stopped | error
    phase: str = "Démarrage…"
    scored: int = 0
    to_score: int = 0
    collected: int = 0
    new: int = 0
    kept: int = 0
    rejected: int = 0
    errored: int = 0
    triaged: int = 0                # dropped by the cheap title triage
    reused: int = 0                 # verdict reused from the same offer elsewhere
    llm_calls: int = 0
    source_errors: list[str] = field(default_factory=list)
    notified: dict[str, str] = field(default_factory=dict)   # alert channel -> outcome
    error: str | None = None
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: datetime | None = None
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def running(self) -> bool:
        return self.state == "running"

    def request_stop(self) -> None:
        self._stop.set()
        self.phase = "Arrêt demandé — fin de l'étape en cours…"

    def stop_requested(self) -> bool:
        return self._stop.is_set()


class ScrapeManager:
    """Owns at most one scraping run at a time (the UI is local and single-user)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.current: ScrapeRun | None = None

    def start(self, cfg: Config, store: JobStore, *, use_llm: bool, fresh: bool,
              delay: float, extra_urls: list[str]) -> ScrapeRun:
        with self._lock:
            if self.current is not None and self.current.running:
                return self.current
            run = ScrapeRun(use_llm=use_llm, fresh=fresh, delay=delay, extra_urls=extra_urls)
            self.current = run
        threading.Thread(target=self._work, args=(run, cfg, store), daemon=True,
                         name="jobfather-scrape").start()
        return run

    @staticmethod
    def _work(run: ScrapeRun, cfg: Config, store: JobStore) -> None:
        try:
            def on_collect(msg: str) -> None:
                if not run.stop_requested():
                    run.phase = f"Collecte : {msg}"

            jobs, run.source_errors = collect_offers(
                cfg, run.extra_urls, on_progress=on_collect, should_stop=run.stop_requested)
            run.collected = len(jobs)
            new_jobs = dedup_new(jobs, store, fresh=run.fresh)
            run.new = len(new_jobs)

            if not run.use_llm:
                run.phase = "Enregistrement…"
                for job in new_jobs:
                    job.language = detect_language(job, cfg.default_language)
                    store.upsert_job(job, status="new")
            elif new_jobs and not run.stop_requested():
                run.to_score = len(new_jobs)

                def on_score(i: int, n: int) -> None:
                    run.scored = i
                    if not run.stop_requested():
                        run.phase = f"Scoring IA : {i}/{n}"

                result = score_and_store(cfg, new_jobs, store, delay=run.delay,
                                         on_progress=on_score, should_stop=run.stop_requested)
                run.kept = len(result["kept"])
                for k in ("rejected", "errored", "triaged", "reused", "llm_calls"):
                    setattr(run, k, result[k])
                run.notified = notify_offers(cfg, result["kept"])
            run.state = "stopped" if run.stop_requested() else "done"
            run.phase = "Arrêté" if run.state == "stopped" else "Terminé"
        except Exception as exc:  # surfaced in the UI instead of dying silently
            run.state = "error"
            run.error = f"{type(exc).__name__}: {exc}"
            run.phase = "Erreur"
        finally:
            run.finished_at = datetime.now()
            # History is a convenience: never let it mask the run's own outcome.
            with suppress(Exception):
                store.record_scrape_run(
                    started_at=f"{run.started_at:%Y-%m-%d %H:%M:%S}",
                    finished_at=f"{run.finished_at:%Y-%m-%d %H:%M:%S}", origin="interface",
                    state=run.state, collected=run.collected, new=run.new, kept=run.kept,
                    rejected=run.rejected, triaged=run.triaged, errored=run.errored,
                    llm_calls=run.llm_calls,
                    errors="; ".join(run.source_errors + ([run.error] if run.error else [])))
