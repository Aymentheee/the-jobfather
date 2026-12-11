"""Background scraping: runs to completion off-thread, can be stopped, reports errors."""

from __future__ import annotations

import threading
import time

from conftest import make_job

from jobfather import scrape_runner
from jobfather.scrape_runner import ScrapeManager


def _wait(run, timeout=5.0):
    end = time.time() + timeout
    while run.running and time.time() < end:
        time.sleep(0.02)
    return run


def test_run_completes_without_llm(monkeypatch, cfg, store):
    jobs = [make_job("Data Intern"), make_job("Security Intern")]
    monkeypatch.setattr(scrape_runner, "collect_offers",
                        lambda c, urls, on_progress=None, should_stop=None: (jobs, ["wttj: down"]))
    run = _wait(ScrapeManager().start(cfg, store, use_llm=False, fresh=False, delay=0,
                                      extra_urls=[]))
    assert run.state == "done" and (run.collected, run.new) == (2, 2)
    assert run.source_errors == ["wttj: down"]
    assert all(store.is_seen(j.dedup_hash()) for j in jobs)
    for _ in range(50):                      # history is written right after the run ends
        if store.list_scrape_runs():
            break
        time.sleep(0.02)
    history = store.list_scrape_runs()
    assert history[0]["origin"] == "interface" and history[0]["collected"] == 2
    assert history[0]["errors"] == "wttj: down"


def test_only_one_run_at_a_time_and_stop(monkeypatch, cfg, store):
    release = threading.Event()

    def slow_collect(c, urls, on_progress=None, should_stop=None):
        release.wait(5)
        return [make_job("Data Intern")], []

    monkeypatch.setattr(scrape_runner, "collect_offers", slow_collect)
    manager = ScrapeManager()
    first = manager.start(cfg, store, use_llm=True, fresh=False, delay=0, extra_urls=[])
    assert manager.start(cfg, store, use_llm=True, fresh=False, delay=0,
                         extra_urls=[]) is first                     # no second run
    first.request_stop()
    release.set()
    assert _wait(first).state == "stopped"
    assert not store.is_seen(make_job("Data Intern").dedup_hash())  # never scored


def test_crash_is_reported(monkeypatch, cfg, store):
    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(scrape_runner, "collect_offers", boom)
    run = _wait(ScrapeManager().start(cfg, store, use_llm=False, fresh=False, delay=0,
                                      extra_urls=[]))
    assert run.state == "error" and "network down" in (run.error or "")
    assert run.finished_at is not None
