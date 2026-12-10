"""Company career-board source via public ATS APIs.

Supports Greenhouse, Lever, SmartRecruiters, Ashby and Workable boards (no API
key needed). Keeps only postings whose title matches a keyword / target-domain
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
from dataclasses import dataclass

from ..config import BoardCompany, CompanyBoardsCfg
from ..models import Job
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

# Major Asian cities → let "Seoul"/"Tokyo"-only locations match their country.
_ASIA_CITIES = {
    "tokyo", "osaka", "kyoto", "yokohama", "fukuoka", "nagoya",          # Japan
    "seoul", "busan", "incheon", "pangyo", "seongnam",                  # Korea
    "singapore",                                                        # Singapore
    "hong kong", "kowloon",                                             # Hong Kong
    "taipei", "taichung", "kaohsiung", "hsinchu",                       # Taiwan
    "shanghai", "beijing", "shenzhen", "guangzhou", "hangzhou", "chengdu",
    "suzhou", "wuhan", "nanjing", "xi'an", "dalian",                    # China
    "kuala lumpur", "penang", "cyberjaya", "petaling", "johor",         # Malaysia
    "jakarta", "bandung", "surabaya", "tangerang",                      # Indonesia
    "bangkok", "chiang mai",                                            # Thailand
    "ho chi minh", "hanoi", "da nang", "saigon",                        # Vietnam
    "manila", "cebu", "makati", "taguig", "bgc", "pasig",               # Philippines
    "dubai", "abu dhabi", "sharjah",                                    # UAE
    "riyadh", "jeddah", "doha", "kuwait city", "manama", "muscat",      # Gulf
}

# Country name → ISO-3166 alpha-2 (SmartRecruiters filters server-side by code).
_ISO2 = {
    "singapore": "sg", "japan": "jp", "south korea": "kr", "korea": "kr",
    "hong kong": "hk", "taiwan": "tw", "china": "cn", "malaysia": "my",
    "indonesia": "id", "thailand": "th", "vietnam": "vn", "viet nam": "vn",
    "philippines": "ph", "united arab emirates": "ae", "uae": "ae",
    "saudi arabia": "sa", "qatar": "qa", "kuwait": "kw", "bahrain": "bh", "oman": "om",
    "australia": "au", "new zealand": "nz", "india": "in", "france": "fr",
    "germany": "de", "united kingdom": "gb", "uk": "gb", "spain": "es", "italy": "it",
    "netherlands": "nl", "belgium": "be", "switzerland": "ch", "ireland": "ie",
    "portugal": "pt", "sweden": "se", "poland": "pl", "canada": "ca",
    "united states": "us", "usa": "us", "brazil": "br", "mexico": "mx",
}


def _get_json(url: str):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:  # noqa: S310 (trusted ATS hosts)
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
    ) -> None:
        self.cfg = cfg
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
        self.loc_tokens = ({c.lower() for c in (countries or [])}
                           | _ASIA_CITIES | {"asia", "apac", "remote - asia"})
        self.country_codes = sorted({_ISO2[c.lower()] for c in (countries or [])
                                     if c.lower() in _ISO2})

    def fetch(
        self,
        on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> list[Job]:
        companies = list(self.cfg.companies)
        jobs: list[Job] = []
        with ThreadPoolExecutor(max_workers=_COMPANY_WORKERS) as pool:
            futures = {pool.submit(self._fetch_company, c): c for c in companies}
            for done, fut in enumerate(as_completed(futures), 1):
                try:
                    jobs += fut.result()
                except Exception:
                    pass  # a dead/renamed board must not break the others
                if on_progress:
                    on_progress(f"{done}/{len(companies)} entreprises ({futures[fut].name})")
                if should_stop and should_stop():
                    for f in futures:
                        f.cancel()
                    break
        return jobs

    # -- matching --------------------------------------------------------
    def _kw_match(self, title: str) -> bool:
        t = title.lower()
        return (not self.match_terms) or any(k in t for k in self.match_terms)

    def _loc_match(self, loc: str) -> bool:
        low = (loc or "").lower()
        return bool(low) and any(tok in low for tok in self.loc_tokens)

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
        }.get(comp.ats.lower())
        if lister is None:
            return []
        postings = lister(comp)
        if self.max_per:
            postings = postings[: self.max_per]

        def describe(p: _Posting) -> _Posting:
            if not p.description and p.detail:
                try:
                    p.description = p.detail()
                except Exception:
                    pass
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
            loc = ", ".join([cats.get("location") or ""] + list(cats.get("allLocations") or []))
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
                    if not (country_ok or self._loc_match(locstr)):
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
            loc = ", ".join(x for x in locs + [country or ""] if x)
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
            locs = [", ".join(x for x in [l.get("city"), l.get("country")] if x)
                    for l in j.get("locations") or []]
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
