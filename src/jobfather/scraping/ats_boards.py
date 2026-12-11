"""Company career-board source via public ATS APIs.

Supports Greenhouse, Lever, SmartRecruiters, Ashby, Workable and Workday boards (no
API key needed; Workday is paced and listed without descriptions, see
``scraping.workday``). Keeps only postings whose title matches a keyword / target-domain
synonym AND whose location is in the target countries/cities, so global
companies' off-target jobs are dropped. Boards are read exhaustively (every
page, every target country) and companies are fetched in parallel.
"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from dataclasses import dataclass

from ..config import BoardCompany, CompanyBoardsCfg
from ..geo import GeoFilter
from ..models import Job
from . import workday
from .base import JobSource

_UA = {"User-Agent": "Mozilla/5.0 (jobfather)", "Accept": "application/json"}
_TIMEOUT = 20
_COMPANY_WORKERS = 8
_DETAIL_WORKERS = 6
_SR_PAGE = 100
_SR_MAX_PAGES = 30   # safety net: 3,000 postings per country per company

# Domain → role-title synonyms. Lets a broad `target_domains` entry ("Data",
# "Cybersecurity") catch the many title variants a company board actually uses,
# instead of only the literal search keywords. Keyed by a substring of the domain.
_DOMAIN_SYNONYMS = {
    "data": [
        "data analyst", "data scientist", "data engineer", "data analytics",
        "analytics engineer", "analytics", "business intelligence", "bi analyst",
        "machine learning", "ml engineer", "data science", "big data",
    ],
    "cyber": [
        "cybersecurity", "cyber security", "security engineer", "security analyst",
        "information security", "infosec", "soc analyst", "security operations",
        "penetration test", "pentest", "threat", "vulnerability", "appsec",
    ],
    "security": [
        "cybersecurity", "cyber security", "security engineer", "security analyst",
        "information security", "infosec", "soc analyst", "security operations",
        "penetration test", "pentest", "threat", "vulnerability", "appsec",
    ],
}

def _get_json(url: str):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
        return json.load(r)


def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class _Posting:
    title: str
    location: str
    url: str
    external_id: str
    description: str = ""
    detail: Callable[[], str] | None = None  # lazily fetches the description


class AtsBoardSource(JobSource):
    name = "company_boards"

    def __init__(
        self,
        cfg: CompanyBoardsCfg,
        keywords: list[str],
        countries: list[str],
        domains: list[str] | None = None,
        geo: GeoFilter | None = None,
        contract_types: list[str] | None = None,
    ) -> None:
        self.cfg = cfg
        self.contract_types = contract_types or []  # Workday filters job types server side
        self.keywords = [k.lower() for k in (keywords or [])]
        # Title-match terms = the literal keywords PLUS role synonyms for each
        # target domain, so big boards surface their real Data/Security titles.
        terms = set(self.keywords)
        for dom in (domains or []):
            low = dom.lower()
            for key, syns in _DOMAIN_SYNONYMS.items():
                if key in low:
                    terms.update(syns)
        self.match_terms = sorted(terms)
        self.max_per = cfg.max_per_company  # 0 = no cap
        # Where: countries (+ their aliases / major cities), region labels such as
        # "APAC", minus exclusions — see jobfather.geo.
        self.geo = geo or GeoFilter.build(countries or [])
        self.country_codes = self.geo.iso_codes
        self.workday = workday.Pacer()  # one paced queue for every Workday site

    def fetch(
        self,
        on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> list[Job]:
        # Workday boards last: they wait on one slow queue and must not hold the
        # worker slots the other boards need.
        companies = sorted(self.cfg.companies, key=lambda c: c.ats.lower() == "workday")
        jobs: list[Job] = []
        with ThreadPoolExecutor(max_workers=_COMPANY_WORKERS) as pool:
            futures = {pool.submit(self._fetch_company, c): c for c in companies}
            for done, fut in enumerate(as_completed(futures), 1):
                with suppress(Exception):  # a dead/renamed board must not break the others
                    jobs += fut.result()
                if on_progress:
                    on_progress(f"{done}/{len(companies)} entreprises ({futures[fut].name})")
                if should_stop and should_stop():
                    for f in futures:
                        f.cancel()
                    self.workday.throttled = True  # queued Workday calls give up at once
                    break
        return jobs

    # -- matching --------------------------------------------------------
    def _kw_match(self, title: str) -> bool:
        t = title.lower()
        return (not self.match_terms) or any(k in t for k in self.match_terms)

    def _loc_match(self, loc: str) -> bool:
        return self.geo.classify(loc) == "allowed"

    def _keep(self, title: str, loc: str) -> bool:
        return self._kw_match(title) and self._loc_match(loc)

    # -- per company -----------------------------------------------------
    def _fetch_company(self, comp: BoardCompany) -> list[Job]:
        lister = {
            "greenhouse": self._greenhouse,
            "lever": self._lever,
            "smartrecruiters": self._smartrecruiters,
            "ashby": self._ashby,
            "workable": self._workable,
            "workday": self._workday,
        }.get(comp.ats.lower())
        if lister is None:
            return []
        postings = lister(comp)
        if self.max_per:
            postings = postings[: self.max_per]

        def describe(p: _Posting) -> _Posting:
            if not p.description and p.detail:
                with suppress(Exception):  # keep the posting even without its text
                    p.description = p.detail()
            return p

        with ThreadPoolExecutor(max_workers=_DETAIL_WORKERS) as pool:
            postings = list(pool.map(describe, postings))
        return [
            Job(platform=comp.ats.lower(), title=p.title, company=comp.name, url=p.url,
                description=p.description[:6000], location=p.location,
                external_id=p.external_id)
            for p in postings
        ]

    # -- per-ATS listers -------------------------------------------------
    def _greenhouse(self, comp: BoardCompany) -> list[_Posting]:
        base = f"https://boards-api.greenhouse.io/v1/boards/{comp.token}/jobs"
        out = []
        for j in _get_json(base).get("jobs", []):
            title = j.get("title", "")
            loc = (j.get("location") or {}).get("name", "")
            if not self._keep(title, loc):
                continue
            jid = j.get("id")
            out.append(_Posting(
                title=title, location=loc, url=j.get("absolute_url", ""), external_id=str(jid),
                detail=lambda jid=jid: _strip_html(
                    _get_json(f"{base}/{jid}?content=true").get("content", "")),
            ))
        return out

    def _lever(self, comp: BoardCompany) -> list[_Posting]:
        out = []
        for j in _get_json(f"https://api.lever.co/v0/postings/{comp.token}?mode=json"):
            title = j.get("text", "")
            cats = j.get("categories") or {}
            loc = ", ".join([cats.get("location") or "", *(cats.get("allLocations") or [])])
            if not self._keep(title, loc):
                continue
            desc = j.get("descriptionPlain") or _strip_html(j.get("description", ""))
            extra = " ".join(_strip_html(x.get("content", "")) for x in j.get("lists") or [])
            out.append(_Posting(title=title, location=cats.get("location") or loc,
                                url=j.get("hostedUrl", ""), external_id=str(j.get("id")),
                                description=f"{desc} {extra}".strip()))
        return out

    def _smartrecruiters(self, comp: BoardCompany) -> list[_Posting]:
        base = f"https://api.smartrecruiters.com/v1/companies/{comp.token}/postings"
        # Exhaustive: every page of every target country (server-side filter).
        # Without known country codes, fall back to one title query per term.
        queries = ([f"country={c}" for c in self.country_codes] if self.country_codes
                   else [f"q={urllib.parse.quote(t)}" for t in (self.match_terms or [""])])
        out, seen = [], set()
        for q in queries:
            for page in range(_SR_MAX_PAGES):
                try:
                    data = _get_json(f"{base}?{q}&limit={_SR_PAGE}&offset={page * _SR_PAGE}")
                except Exception:
                    break
                content = data.get("content", [])
                for j in content:
                    pid = j.get("id")
                    title = j.get("name", "")
                    loc = j.get("location") or {}
                    locstr = loc.get("fullLocation") or ", ".join(
                        x for x in [loc.get("city"), loc.get("country")] if x)
                    country_ok = bool(self.country_codes) and loc.get("country") in self.country_codes
                    if pid in seen or not self._kw_match(title):
                        continue
                    if self.geo.classify(locstr) == "excluded" or not (
                            country_ok or self._loc_match(locstr)):
                        continue
                    seen.add(pid)
                    out.append(_Posting(
                        title=title, location=locstr, external_id=str(pid),
                        url=f"https://jobs.smartrecruiters.com/{comp.token}/{pid}",
                        detail=lambda pid=pid: self._sr_detail(base, pid),
                    ))
                if len(content) < _SR_PAGE:
                    break
        return out

    @staticmethod
    def _sr_detail(base: str, pid) -> str:
        secs = (_get_json(f"{base}/{pid}").get("jobAd") or {}).get("sections") or {}
        parts = [(secs.get(k) or {}).get("text", "")
                 for k in ("jobDescription", "qualifications", "additionalInformation")]
        return _strip_html(" ".join(parts))

    def _ashby(self, comp: BoardCompany) -> list[_Posting]:
        data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{comp.token}"
                         "?includeCompensation=false")
        out = []
        for j in data.get("jobs", []):
            if j.get("isListed") is False:
                continue
            title = j.get("title", "")
            locs = [j.get("location") or ""] + [
                s.get("location") or "" for s in j.get("secondaryLocations") or []]
            country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry")
            loc = ", ".join(x for x in [*locs, country or ""] if x)
            if not self._keep(title, loc):
                continue
            out.append(_Posting(title=title, location=j.get("location") or loc,
                                url=j.get("jobUrl", ""), external_id=str(j.get("id")),
                                description=j.get("descriptionPlain") or ""))
        return out

    def _workable(self, comp: BoardCompany) -> list[_Posting]:
        data = _get_json(f"https://apply.workable.com/api/v1/widget/accounts/{comp.token}")
        out = []
        for j in data.get("jobs", []):
            title = j.get("title", "")
            locs = [", ".join(x for x in [place.get("city"), place.get("country")] if x)
                    for place in j.get("locations") or []]
            locs.append(", ".join(x for x in [j.get("city"), j.get("country")] if x))
            loc = " | ".join(x for x in locs if x)
            if not self._keep(title, loc):
                continue
            code = j.get("shortcode", "")
            out.append(_Posting(
                title=title, location=locs[0] or loc, external_id=str(code),
                url=j.get("url") or f"https://apply.workable.com/{comp.token}/j/{code}/",
                detail=lambda code=code: _strip_html(" ".join(
                    str(v) for k, v in _get_json(
                        f"https://apply.workable.com/api/v2/accounts/{comp.token}/jobs/{code}"
                    ).items() if k in ("description", "requirements", "benefits"))),
            ))
        return out

    def _workday(self, comp: BoardCompany) -> list[_Posting]:
        # Two calls per site most of the time (the listing is rate-limited): one to
        # read its facets, then one query filtered server side on the searched
        # countries that have postings (values of one facet are OR-ed) and, when that
        # is all the search wants, on internships. Without a place facet, the newest
        # postings are matched on their location text.
        api = workday.site_api(comp.token)
        first = workday.list_jobs(api, {}, 0, self.workday)
        facets = first.get("facets") or []
        applied: dict[str, list[str]] = {}
        if kind := workday.kind_facet(facets, self.contract_types):
            applied[kind[0]] = kind[1]
        by_country = {c: v for c, v in workday.country_facets(facets, self.geo).items() if v[2]}
        if by_country:
            applied[next(iter(by_country.values()))[0]] = [
                i for _, ids, _ in by_country.values() for i in ids]
        only = next(iter(by_country)) if len(by_country) == 1 else None
        data = workday.list_jobs(api, applied, 0, self.workday) if applied else first
        total = int(data.get("total") or 0)
        out, seen = [], set()
        for page in range(min(workday.MAX_PAGES, -(-total // workday.PAGE))):
            if page:
                data = workday.list_jobs(api, applied, page * workday.PAGE, self.workday)
            posts = data.get("jobPostings") or []
            for p in posts:
                path, title = p.get("externalPath") or "", p.get("title") or ""
                where = p.get("locationsText") or ""   # "Tokyo, Japan" or "3 Locations"
                if not path or path in seen or not self._kw_match(title):
                    continue
                if not by_country and not self._loc_match(where):
                    continue
                seen.add(path)
                loc = f"{only}, {where}" if only and not self.geo.country_of(where) else where
                url = workday.job_url(comp.token, path)  # paths repeat across sites
                out.append(_Posting(title=title, location=loc, url=url, external_id=url))
            if len(posts) < workday.PAGE:
                break
        return out
