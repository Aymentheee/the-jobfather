"""Board matching, the shipped example config, and refresh parsing (fake network)."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest
from conftest import make_job

from jobfather import enrich
from jobfather.config import CompanyBoardsCfg, Config
from jobfather.scraping.ats_boards import AtsBoardSource

ROOT = Path(__file__).parent.parent


def test_board_matching_uses_domain_synonyms_and_asian_cities():
    src = AtsBoardSource(CompanyBoardsCfg(), ["Data Analyst"], ["Singapore", "South Korea"],
                         domains=["Data", "Cybersecurity"])
    assert src._keep("Machine Learning Engineer Intern", "Seoul")        # synonym + city
    assert src._keep("SOC Analyst", "Pangyo, Korea")
    assert not src._keep("Account Executive", "Singapore")               # off-domain
    assert not src._keep("Data Scientist", "Bengaluru, India")           # off-region
    assert src.country_codes == ["kr", "sg"]


def test_example_config_is_valid():
    cfg = Config.load(ROOT / "config.example.yaml")
    ats = {c.ats for c in cfg.sources.company_boards.companies}
    assert ats <= {"greenhouse", "lever", "smartrecruiters", "ashby", "workable"}
    assert cfg.filters.triage and cfg.filters.score_batch >= 1


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_linkedin_refresh_parses_description_and_closed(monkeypatch, cfg):
    pages = {
        "1": '<div class="show-more-less-html__markup x">Build <b>dashboards</b> in SQL'
             '</div><button class="show-more-less-html__button">more</button>',
        "2": "<section>No longer accepting applications</section>",
    }

    def fake_urlopen(req, timeout=0):
        job_id = req.full_url.rsplit("/", 1)[-1]
        if job_id == "3":
            raise urllib.error.HTTPError(req.full_url, 404, "gone", None, None)
        return _Resp(pages[job_id].encode())

    monkeypatch.setattr(enrich.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(enrich, "_LI_PAUSE", 0)
    rows = [{"job_hash": f"h{i}", "platform": "linkedin", "external_id": f"li-{i}"}
            for i in (1, 2, 3)]
    res = enrich.refresh_offers(rows, cfg)
    assert res["h1"].open is True and res["h1"].description == "Build dashboards in SQL"
    assert res["h2"].open is False
    assert res["h3"].open is False                                        # 404 = closed


def test_indeed_missing_key_means_closed(monkeypatch, cfg, store):
    def fake_urlopen(req, timeout=0):
        body = {"data": {"jobData": {"results": [
            {"job": {"key": "aaa", "description": {"html": "<p>Intern role</p>"}}}]}}}
        return _Resp(json.dumps(body).encode())

    monkeypatch.setattr(enrich.urllib.request, "urlopen", fake_urlopen)
    jobs = [make_job("A", platform="indeed", ext="in-aaa"), make_job("B", platform="indeed",
                                                                       ext="in-bbb")]
    for j in jobs:
        store.upsert_job(j, score=80, status="scored")
    rows = store.list_seen()
    described, closed = enrich.apply_refresh(store, enrich.refresh_offers(rows, cfg))
    assert (described, closed) == (1, 1)
    assert store.get_job(jobs[1].dedup_hash())["status"] == "expired"
    assert store.get_job(jobs[0].dedup_hash())["description"] == "Intern role"


@pytest.mark.parametrize("code,expected", [(404, False), (410, False), (500, None), (None, None)])
def test_http_status_to_open_state(code, expected):
    assert enrich._http_open(code) is expected


def test_jobspy_keeps_linkedin_where_indeed_has_no_site(monkeypatch):
    import jobspy

    from jobfather.config import JobspyCfg
    from jobfather.scraping.jobspy_source import JobSpySource

    calls = []

    def fake_scrape_jobs(**kw):
        calls.append((kw["location"], kw["site_name"], kw["country_indeed"]))

    monkeypatch.setattr(jobspy, "scrape_jobs", fake_scrape_jobs)
    JobSpySource(JobspyCfg(), ["Data"], ["Singapore", "Cambodia", "Turkey"]).fetch()
    assert calls == [("Singapore", ["linkedin", "indeed"], "Singapore"),
                     ("Cambodia", ["linkedin"], None),        # jobspy would reject the query
                     ("Turkey", ["linkedin", "indeed"], "Turkey")]
