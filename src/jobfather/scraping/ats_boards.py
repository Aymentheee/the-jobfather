"""Company career-board source via public ATS APIs.

Supports Greenhouse, Lever and SmartRecruiters boards (no API key needed).
Keeps only postings whose title matches a keyword AND whose location is in the
target Asian countries/cities (so global companies' non-Asia jobs are dropped).
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from ..config import BoardCompany, CompanyBoardsCfg
from ..models import Job
from .base import JobSource

_UA = {"User-Agent": "Mozilla/5.0 (jobfather)"}
_TIMEOUT = 15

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
    "seoul", "busan", "incheon", "pangyo",                              # Korea
    "singapore",                                                        # Singapore
    "hong kong", "kowloon",                                             # Hong Kong
    "taipei", "taichung", "kaohsiung", "hsinchu",                       # Taiwan
    "shanghai", "beijing", "shenzhen", "guangzhou", "hangzhou", "chengdu",  # China
    "kuala lumpur", "penang", "cyberjaya", "petaling",                  # Malaysia
    "jakarta", "bandung", "surabaya",                                   # Indonesia
    "bangkok", "chiang mai",                                            # Thailand
    "ho chi minh", "hanoi", "da nang", "saigon",                        # Vietnam
    "manila", "cebu", "makati", "taguig", "bgc",                        # Philippines
    "dubai", "abu dhabi", "sharjah",                                    # UAE
    "riyadh", "jeddah", "doha", "kuwait city", "manama", "muscat",      # Gulf
}


def _get_json(url: str):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:  # noqa: S310 (trusted ATS hosts)
        return json.load(r)


def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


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
        # SmartRecruiters is queried with `q=`; use the domain synonyms there too.
        self.query_terms = self.match_terms or [""]
        self.max_per = cfg.max_per_company
        self.loc_tokens = ({c.lower() for c in (countries or [])}
                           | _ASIA_CITIES | {"asia", "apac", "remote - asia"})

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        handlers = {
            "greenhouse": self._greenhouse,
            "lever": self._lever,
            "smartrecruiters": self._smartrecruiters,
        }
        for comp in self.cfg.companies:
            fn = handlers.get(comp.ats.lower())
            if not fn:
                continue
            try:
                jobs += fn(comp)
            except Exception:
                continue  # a dead/renamed board must not break the others
        return jobs

    # -- matching --------------------------------------------------------
    def _kw_match(self, title: str) -> bool:
        t = title.lower()
        return (not self.match_terms) or any(k in t for k in self.match_terms)

    def _loc_match(self, loc: str) -> bool:
        if not loc:
            return False
        low = loc.lower()
        return any(tok in low for tok in self.loc_tokens)

    # -- per-ATS fetchers ------------------------------------------------
    def _greenhouse(self, comp: BoardCompany) -> list[Job]:
        data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{comp.token}/jobs")
        out: list[Job] = []
        for j in data.get("jobs", []):
            title = j.get("title", "")
            loc = (j.get("location") or {}).get("name", "")
            if not (self._kw_match(title) and self._loc_match(loc)):
                continue
            desc = ""
            try:
                d = _get_json(
                    f"https://boards-api.greenhouse.io/v1/boards/{comp.token}"
                    f"/jobs/{j['id']}?content=true"
                )
                desc = _strip_html(d.get("content", ""))[:6000]
            except Exception:
                pass
            out.append(Job(platform="greenhouse", title=title, company=comp.name,
                           url=j.get("absolute_url", ""), description=desc,
                           location=loc, external_id=str(j.get("id"))))
            if len(out) >= self.max_per:
                break
        return out

    def _lever(self, comp: BoardCompany) -> list[Job]:
        data = _get_json(f"https://api.lever.co/v0/postings/{comp.token}?mode=json")
        out: list[Job] = []
        for j in data:
            title = j.get("text", "")
            loc = (j.get("categories") or {}).get("location", "")
            if not (self._kw_match(title) and self._loc_match(loc)):
                continue
            desc = j.get("descriptionPlain") or _strip_html(j.get("description", ""))
            out.append(Job(platform="lever", title=title, company=comp.name,
                           url=j.get("hostedUrl", ""), description=(desc or "")[:6000],
                           location=loc, external_id=str(j.get("id"))))
            if len(out) >= self.max_per:
                break
        return out

    def _smartrecruiters(self, comp: BoardCompany) -> list[Job]:
        out: list[Job] = []
        for kw in self.query_terms:
            url = f"https://api.smartrecruiters.com/v1/companies/{comp.token}/postings?limit=100"
            if kw:
                url += "&q=" + urllib.parse.quote(kw)
            try:
                data = _get_json(url)
            except Exception:
                continue
            for j in data.get("content", []):
                title = j.get("name", "")
                loc = j.get("location") or {}
                locstr = loc.get("fullLocation") or ", ".join(
                    x for x in [loc.get("city"), loc.get("country")] if x
                )
                if not (self._kw_match(title) and self._loc_match(locstr)):
                    continue
                pid = j.get("id")
                desc = ""
                try:
                    d = _get_json(
                        f"https://api.smartrecruiters.com/v1/companies/{comp.token}/postings/{pid}"
                    )
                    secs = (d.get("jobAd") or {}).get("sections") or {}
                    parts = [(secs.get(k) or {}).get("text", "")
                             for k in ("jobDescription", "qualifications", "additionalInformation")]
                    desc = _strip_html(" ".join(parts))[:6000]
                except Exception:
                    pass
                out.append(Job(platform="smartrecruiters", title=title, company=comp.name,
                               url=f"https://jobs.smartrecruiters.com/{comp.token}/{pid}",
                               description=desc, location=locstr, external_id=str(pid)))
                if len(out) >= self.max_per:
                    break
            if len(out) >= self.max_per:
                break
        return out
