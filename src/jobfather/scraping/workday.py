"""Workday career sites (``<tenant>.wdN.myworkdayjobs.com/<site>``), read politely.

Workday's public JSON API lists a site's postings and filters them by country and
job type, which is all this module uses. Its job-detail endpoint refuses non-browser
clients (HTTP 429 from the first call), so descriptions are never fetched: Workday
offers are scored on title, company and location, and opened in the browser.

The listing is rate-limited too (refused after ~15 calls 2 s apart; 50 calls 6 s
apart went through), so a site costs as few calls as possible: one to read its
facets, then one query filtered on the searched countries and, when that is all the
search wants, on internships (more pages only past 20 results). Every call goes
through one :class:`Pacer`: one at a time, ``interval`` seconds apart; the first 429
or dropped connection stops Workday for the rest of the run (:class:`Throttled`),
the other sources carry on.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict

from ..geo import COUNTRIES, GeoFilter

PAGE = 20            # Workday's maximum page size
MAX_PAGES = 5        # newest 100 postings per country and company
_TIMEOUT = 20
_HEADERS = {"User-Agent": "Mozilla/5.0 (jobfather)", "Accept": "application/json",
            "Content-Type": "application/json"}
# Facets that describe a place (country lists, site lists), not a job family.
_PLACE_FACET = re.compile(r"locat|countr|region|site|city", re.I)
_LOCALE = re.compile(r"[a-z]{2}-[A-Z]{2}")
_COUNTRY_NAMES = {c.lower() for c in COUNTRIES}
# Job-type facets ("Job Type", workerSubType...) and the values naming each contract.
_KIND_FACET = re.compile(r"type|subtype|employ|worker|contract", re.I)
_KINDS = {"internship": r"intern|student|trainee|stagiaire|\bstage\b|co-?op|placement",
          "apprenticeship": r"apprenti|alternan|dual stud"}


class Throttled(Exception):
    """Workday answered 429 or dropped the connection: stop asking for this run."""


class Pacer:
    """Serialises Workday calls, ``interval`` seconds apart; stops at the first refusal."""

    def __init__(self, interval: float = 6.0) -> None:
        self.interval = interval
        self.throttled = False
        self._lock = threading.Lock()
        self._last = 0.0

    def post(self, url: str, body: dict) -> dict:
        with self._lock:
            if self.throttled:
                raise Throttled(url)
            wait = self._last + self.interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                         headers=_HEADERS, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    self.throttled = True
                    raise Throttled(url) from e
                raise
            except (ConnectionError, urllib.error.URLError) as e:
                if isinstance(getattr(e, "reason", e), ConnectionError):
                    self.throttled = True
                    raise Throttled(url) from e
                raise
            finally:
                self._last = time.monotonic()


def parse_token(token: str) -> tuple[str, str, str]:
    """Board token or careers-page URL -> (host, tenant, site).

    Accepts ``nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite``, the same with
    ``https://`` and a locale (``/en-US/``), or ``wd3.myworkdaysite.com/recruiting/<tenant>/<site>``.
    """
    parts = [p for p in re.sub(r"^https?://", "", token.strip()).split("?")[0].split("/")
             if p and not _LOCALE.fullmatch(p)]
    if len(parts) < 2:
        raise ValueError(f"Workday token must be <host>/<site>, got {token!r}")
    host = parts[0].lower()
    if parts[1] == "recruiting" and len(parts) >= 4:   # myworkdaysite.com form
        return host, parts[2], parts[3]
    return host, host.split(".")[0], parts[1]


def site_api(token: str) -> str:
    host, tenant, site = parse_token(token)
    return f"https://{host}/wday/cxs/{tenant}/{site}"


def job_url(token: str, path: str) -> str:
    host, tenant, site = parse_token(token)
    if host.endswith("myworkdaysite.com"):
        return f"https://{host}/recruiting/{tenant}/{site}{path}"
    return f"https://{host}/{site}{path}"


def list_jobs(api: str, facets: dict, offset: int, pacer: Pacer) -> dict:
    return pacer.post(f"{api}/jobs", {"appliedFacets": facets, "limit": PAGE,
                                      "offset": offset, "searchText": ""})


def _facet_groups(facets: list[dict], pattern: re.Pattern) -> list[tuple[str, list[dict]]]:
    """(parameter, values) of every facet, nested ones included, whose name matches."""
    groups: list[tuple[str, list[dict]]] = []

    def walk(items: list[dict]) -> None:
        for f in items:
            values = f.get("values") or []
            leaves = [v for v in values if "id" in v and "facetParameter" not in v]
            if leaves and pattern.search(f"{f.get('facetParameter')} {f.get('descriptor')}"):
                groups.append((str(f["facetParameter"]), leaves))
            walk([v for v in values if "facetParameter" in v])

    walk(facets)
    return groups


def kind_facet(facets: list[dict], contract_types: list[str]) -> tuple[str, list[str]] | None:
    """(facet parameter, value ids) of the job types matching the wanted contracts
    ("Intern (Fixed Term)", "Student / Intern"...), when only internships or
    apprenticeships are wanted; None when the site has no such type or any job goes."""
    words = [_KINDS[c] for c in contract_types if c in _KINDS]
    if not words or len(words) < len(contract_types):
        return None
    wanted = re.compile("|".join(words), re.I)
    for param, values in _facet_groups(facets, _KIND_FACET):
        ids = [str(v["id"]) for v in values if wanted.search(str(v.get("descriptor") or ""))]
        if ids:
            return param, ids
    return None


def country_facets(facets: list[dict], geo: GeoFilter) -> dict[str, tuple[str, list[str], int]]:
    """Searched country -> (facet parameter, value ids, postings), from the place facet
    that names them; a country list wins over a site list (fewer ids to send)."""
    groups = _facet_groups(facets, _PLACE_FACET)

    def countryness(group: tuple[str, list[dict]]) -> tuple[bool, float, int]:
        param, values = group
        names = sum(str(v.get("descriptor") or "").strip().lower() in _COUNTRY_NAMES
                    for v in values)
        return "countr" not in param.lower(), -names / len(values), len(values)

    groups.sort(key=countryness)
    for param, values in groups:
        hits: dict[str, list[str]] = defaultdict(list)
        counts: dict[str, int] = defaultdict(int)
        for v in values:
            if country := geo.country_of(str(v.get("descriptor") or "")):
                hits[country].append(str(v["id"]))
                counts[country] += int(v.get("count", PAGE) or 0)  # no count: one page
        if hits:
            return {c: (param, ids, counts[c]) for c, ids in hits.items()}
    return {}
