"""score_and_store: free verdicts, batched triage, batched scoring, error handling."""

from __future__ import annotations

from conftest import FakeLLM, make_job

from jobfather.pipeline import score_and_store


def test_triage_and_batching_cut_llm_calls(cfg, store, fake_llm):
    jobs = ([make_job(f"Data Analyst Intern {i}") for i in range(6)]
            + [make_job(f"Senior Data Engineer {i}") for i in range(14)])
    res = score_and_store(cfg, jobs, store)

    assert len(res["kept"]) == 6
    assert res["triaged"] == 14                      # seniors dropped by the title triage
    # 1 triage call for 20 offers + 2 detailed calls for the 6 survivors (5 per call)
    assert fake_llm.calls == ["triage", "score", "score"]
    assert res["llm_calls"] == 3


def test_same_offer_from_another_source_reuses_verdict(cfg, store, fake_llm):
    score_and_store(cfg, [make_job("Data Analyst Intern", platform="greenhouse", ext="gh-1")],
                    store)
    calls_before = len(fake_llm.calls)
    # Same company + title seen later on LinkedIn: different hash, no new LLM call.
    res = score_and_store(cfg, [make_job("Data Analyst  Intern!", platform="linkedin",
                                         ext="li-9")], store)
    assert len(fake_llm.calls) == calls_before
    assert res["reused"] == 1 and len(res["kept"]) == 1


def test_duplicates_in_one_run_are_scored_once(cfg, store, fake_llm):
    jobs = [make_job("Security Intern", platform="lever", ext="a"),
            make_job("Security Intern", platform="linkedin", ext="b")]
    res = score_and_store(cfg, jobs, store)
    assert len(res["kept"]) == 2 and res["reused"] == 1
    assert fake_llm.calls == ["triage", "score"]


def test_blacklist_is_free(cfg, store, fake_llm):
    cfg.filters.blacklist_companies = ["Evil Corp"]
    res = score_and_store(cfg, [make_job("Data Intern", company="Evil Corp")], store)
    assert fake_llm.calls == [] and res["rejected"] == 1


def test_llm_failure_is_not_cached(cfg, store, monkeypatch):
    from jobfather import pipeline
    from jobfather.scoring import Scorer

    monkeypatch.setattr(pipeline, "Scorer", lambda c: Scorer(c, llm=FakeLLM(fail=True)))
    job = make_job("Data Analyst Intern")
    res = score_and_store(cfg, [job], store)
    assert res["errored"] == 1
    assert not store.is_seen(job.dedup_hash())       # retried on the next run


def test_stop_leaves_rest_unscored(cfg, store, fake_llm):
    jobs = [make_job(f"Data Intern {i}") for i in range(12)]
    res = score_and_store(cfg, jobs, store, should_stop=lambda: len(fake_llm.calls) >= 2)
    assert len(res["kept"]) == 5                     # only the first scoring batch ran
    assert sum(store.is_seen(j.dedup_hash()) for j in jobs) == 5


def test_progress_reaches_total(cfg, store, fake_llm):
    seen = []
    jobs = [make_job("Data Intern"), make_job("Senior Analyst"), make_job("Data Intern 2")]
    score_and_store(cfg, jobs, store, on_progress=lambda i, n: seen.append((i, n)))
    assert seen[-1] == (3, 3)


class RecordingLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__()
        self.users: list[str] = []

    def complete_json(self, system: str, user: str) -> dict:
        self.users.append(user)
        return super().complete_json(system, user)


def test_background_keywords_add_a_bonus_in_code(cfg, store, monkeypatch):
    from jobfather import pipeline
    from jobfather.config import BackgroundItem
    from jobfather.scoring import Scorer

    llm = RecordingLLM()
    monkeypatch.setattr(pipeline, "Scorer", lambda c: Scorer(c, llm=llm))
    cfg.background = [BackgroundItem(name="Kapsys", keywords=["fintech", "payments", " "],
                                     bonus=15)]
    jobs = [make_job("Data Analyst Intern", company="Payments Co"),  # word in the company
            make_job("FinTech Data Intern"),                          # case-insensitive
            make_job("Paymentsology Intern"),                         # not a whole word
            make_job("Sales Rep", company="FinTech Ltd")]             # rejected: no bonus
    res = score_and_store(cfg, jobs, store)

    kept = {job.title: (score, reasons) for job, score, reasons in res["kept"]}
    assert kept["Data Analyst Intern"] == (95, "fake · atout Kapsys : payments (+15)")
    assert kept["FinTech Data Intern"][0] == 95
    assert kept["Paymentsology Intern"][0] == 80
    assert res["rejected"] == 1
    assert not any("Kapsys" in u for u in llm.users)  # no extra prompt tokens, no extra call
