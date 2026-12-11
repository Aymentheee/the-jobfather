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
    from jobfather.boards import ATS

    assert ats <= set(ATS) and "workday" in ats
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


def test_workday_tokens_and_job_urls():
    from jobfather.scraping import workday

    assert workday.parse_token("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternal/") == (
        "nvidia.wd5.myworkdayjobs.com", "nvidia", "NVIDIAExternal")
    assert workday.parse_token("wd3.myworkdaysite.com/recruiting/acme/Careers") == (
        "wd3.myworkdaysite.com", "acme", "Careers")
    assert workday.site_api("intel.wd1.myworkdayjobs.com/External") == (
        "https://intel.wd1.myworkdayjobs.com/wday/cxs/intel/External")
    assert workday.job_url("intel.wd1.myworkdayjobs.com/External", "/job/Japan/X_1") == (
        "https://intel.wd1.myworkdayjobs.com/External/job/Japan/X_1")
    with pytest.raises(ValueError):
        workday.parse_token("intel.wd1.myworkdayjobs.com")


def test_workday_asks_once_for_every_searched_country(monkeypatch):
    from jobfather.config import BoardCompany
    from jobfather.scraping import workday

    facets = [
        {"facetParameter": "jobFamilyGroup", "descriptor": "Job Category",
         "values": [{"descriptor": "Japan Sales", "id": "fam", "count": 5}]},  # not a place
        {"facetParameter": "locationMainGroup", "values": [
            {"facetParameter": "locationHierarchy1", "descriptor": "Locations", "values": [
                {"descriptor": "Japan", "id": "jp", "count": 21},
                {"descriptor": "India", "id": "in", "count": 40},
                {"descriptor": "Singapore", "id": "sg", "count": 1},
                {"descriptor": "Taiwan", "id": "tw", "count": 0}]},
            {"facetParameter": "locations", "descriptor": "Sites", "values": [
                {"descriptor": "Japan, Tokyo", "id": "tokyo", "count": 21}]}]},
    ]

    def post(title, where):
        return {"title": title, "externalPath": f"/job/{title.replace(' ', '-')}",
                "locationsText": where}

    countries = '{"locationHierarchy1": ["jp", "sg"]}'      # India not searched, Taiwan empty
    pages = {
        ("{}", 0): {"total": 900, "facets": facets, "jobPostings": [post("Data Lead", "Austin")]},
        (countries, 0): {"total": 22, "jobPostings": [post(f"Sales {i}", "Osaka") for i in range(19)]
                         + [post("Data Analyst Intern", "Tokyo, Japan")]},
        (countries, 20): {"total": 0, "jobPostings": [post("Data Scientist", "Osaka, Japan"),
                                                      post("Data Engineer", "2 Locations")]},
    }
    calls = []

    def fake_list_jobs(api, applied, offset, pacer):
        calls.append((json.dumps(applied), offset))
        return pages[(json.dumps(applied), offset)]

    monkeypatch.setattr(workday, "list_jobs", fake_list_jobs)
    src = AtsBoardSource(CompanyBoardsCfg(), ["data"], ["Japan", "Singapore", "Taiwan"])
    got = src._workday(BoardCompany(name="Acme", ats="workday",
                                    token="acme.wd5.myworkdayjobs.com/Careers"))
    assert [(p.title, p.location) for p in got] == [
        ("Data Analyst Intern", "Tokyo, Japan"), ("Data Scientist", "Osaka, Japan"),
        ("Data Engineer", "2 Locations")]
    assert got[0].url == got[0].external_id == (
        "https://acme.wd5.myworkdayjobs.com/Careers/job/Data-Analyst-Intern")
    assert calls == [("{}", 0), (countries, 0), (countries, 20)]
    assert enrich._board({"external_id": got[0].url}, "workday", "acme", {}).open is None


def test_workday_keeps_only_internships_server_side(monkeypatch):
    from jobfather.config import BoardCompany
    from jobfather.scraping import workday

    kinds = {"facetParameter": "workerSubType", "descriptor": "Job Type", "values": [
        {"descriptor": "Regular Employee", "id": "reg"},
        {"descriptor": "Intern (Fixed Term)", "id": "int"}]}
    places = {"facetParameter": "locationCountry", "descriptor": "Country", "values": [
        {"descriptor": "Taiwan", "id": "tw", "count": 300}]}
    query = '{"workerSubType": ["int"], "locationCountry": ["tw"]}'
    pages = {
        "{}": {"total": 2000, "facets": [kinds, places], "jobPostings": []},
        query: {"total": 2, "jobPostings": [
            {"title": "Data Science Intern", "externalPath": "/job/a", "locationsText": "Taipei"},
            {"title": "Data Intern", "externalPath": "/job/b", "locationsText": "3 Locations"},
            {"title": "Hardware Intern", "externalPath": "/job/c", "locationsText": "Hsinchu"}]},
    }
    calls = []

    def fake_list_jobs(api, applied, offset, pacer):
        calls.append(json.dumps(applied))
        return pages[json.dumps(applied)]

    monkeypatch.setattr(workday, "list_jobs", fake_list_jobs)
    src = AtsBoardSource(CompanyBoardsCfg(), ["data"], ["Taiwan", "Japan"],
                         contract_types=["internship"])
    got = src._workday(BoardCompany(name="Acme", ats="workday", token="acme.wd1.myworkdayjobs.com/X"))
    assert [(p.title, p.location) for p in got] == [
        ("Data Science Intern", "Taipei"), ("Data Intern", "Taiwan, 3 Locations")]
    assert calls == ["{}", query]                                # two calls for the whole site
    assert workday.kind_facet([kinds], ["internship", "cdi"]) is None   # any job goes


def test_workday_stops_at_the_first_refusal(monkeypatch):
    from jobfather.scraping import workday

    hits = []

    def refuse(req, timeout):
        hits.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", None, None)

    monkeypatch.setattr(workday.urllib.request, "urlopen", refuse)
    pacer = workday.Pacer(interval=0)
    for _ in range(2):
        with pytest.raises(workday.Throttled):
            workday.list_jobs("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/C", {}, 0, pacer)
    assert pacer.throttled and len(hits) == 1                     # no second request
