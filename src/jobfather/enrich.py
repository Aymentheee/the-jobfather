"""Refresh stored offers: fetch missing descriptions and detect closed postings.

Every source is asked through the same public, login-free endpoints the scrapers
use: the ATS board APIs by posting id, Indeed's GraphQL API by job key (as
python-jobspy does) and LinkedIn's guest job-posting page.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from .config import Config
from .dedup import JobStore
from .scraping.ats_boards import _get_json, _strip_html

_LI_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
_LI_PAUSE = 3.0           # LinkedIn throttles bursts (HTTP 429)
_LI_BACKOFF = (5, 15, 30)  # waits before retrying a 429, then give up for this run
_INDEED_BATCH = 50
_INDEED_QUERY = ('query { jobData(jobKeys: [%s]) { results { job { key '
                 'description { html } } } } }')


@dataclass
class Refresh:
    open: bool | None             # None = could not tell
    description: str | None = None


def _status_of(url: str) -> int | None:
    try:
        req = urllib.request.Request(url, headers=_LI_UA)
        with urllib.request.urlopen(req, timeout=20):
            return 200
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None


def _http_open(code: int | None) -> bool | None:
    """Open state implied by an HTTP status: 404/410 = closed, anything else = unknown."""
    return False if code in (404, 410) else None


# ---- per-source fetchers ----------------------------------------------------
def _indeed(rows: list[dict]) -> dict[str, Refresh]:
    from jobspy.indeed.constant import headers  # same API key/headers as python-jobspy

    out: dict[str, Refresh] = {}
    keyed = {str(r["external_id"]).removeprefix("in-"): r["job_hash"]
             for r in rows if r.get("external_id")}
    keys = list(keyed)
    for i in range(0, len(keys), _INDEED_BATCH):
        chunk = keys[i:i + _INDEED_BATCH]
        query = _INDEED_QUERY % ", ".join(json.dumps(k) for k in chunk)
        req = urllib.request.Request("https://apis.indeed.com/graphql", headers=headers,
                                     data=json.dumps({"query": query}).encode())
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
        except Exception:
            continue  # unknown for this chunk
        found = {}
        for res in ((data.get("data") or {}).get("jobData") or {}).get("results") or []:
            job = res.get("job") or {}
            found[job.get("key")] = _strip_html((job.get("description") or {}).get("html", ""))
        for key in chunk:
            # A key missing from a successful answer is a posting Indeed removed.
            out[keyed[key]] = (Refresh(True, found[key] or None) if key in found
                               else Refresh(False))
    return out


def _linkedin(rows: list[dict], should_stop: Callable[[], bool]) -> dict[str, Refresh]:
    out: dict[str, Refresh] = {}
    for n, row in enumerate(rows):
        if should_stop():
            break
        job_id = str(row.get("external_id") or "").removeprefix("li-")
        if not job_id.isdigit():
            continue
        if n:
            time.sleep(_LI_PAUSE)
        url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
        page, code = None, None
        for wait in (0, *_LI_BACKOFF):
            if wait:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers=_LI_UA)
                with urllib.request.urlopen(req, timeout=20) as r:
                    page = r.read().decode("utf-8", "ignore")
                break
            except urllib.error.HTTPError as e:
                code = e.code
                if e.code != 429:
                    break
            except Exception:
                break
        if page is None:
            if code == 429:
                break  # still throttled after backing off: leave the rest for later
            if code is not None:
                out[row["job_hash"]] = Refresh(_http_open(code))
            continue
        closed = "No longer accepting applications" in page or "closed-job" in page
        start = page.find("show-more-less-html__markup")
        desc = None
        if start >= 0:
            body = page[page.find(">", start) + 1:]
            button = body.find("show-more-less-html__button")
            if button >= 0:
                button = body.rfind("<", 0, button)  # cut before that tag, not inside it
            end = min(x for x in (button, body.find("</section>"), len(body)) if x >= 0)
            desc = _strip_html(body[:end]) or None
        out[row["job_hash"]] = Refresh(not closed, desc)
    return out


def _board(row: dict, ats: str, token: str, ashby_cache: dict) -> Refresh:
    if ats == "workday":
        return Refresh(None)  # job details are served to browsers only (see scraping.workday)
    pid = str(row.get("external_id") or "")
    try:
        if ats == "greenhouse":
            d = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{pid}"
                          "?content=true")
            return Refresh(True, _strip_html(d.get("content", "")) or None)
        if ats == "lever":
            d = _get_json(f"https://api.lever.co/v0/postings/{token}/{pid}")
            extra = " ".join(_strip_html(x.get("content", "")) for x in d.get("lists") or [])
            return Refresh(True, f"{d.get('descriptionPlain') or ''} {extra}".strip() or None)
        if ats == "smartrecruiters":
            base = f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
            d = _get_json(f"{base}/{pid}")
            secs = (d.get("jobAd") or {}).get("sections") or {}
            text = " ".join((secs.get(k) or {}).get("text", "")
                            for k in ("jobDescription", "qualifications", "additionalInformation"))
            return Refresh(d.get("active", True) is not False, _strip_html(text) or None)
        if ats == "ashby":
            if token not in ashby_cache:
                jobs = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}"
                                 "?includeCompensation=false").get("jobs", [])
                ashby_cache[token] = {str(j.get("id")): j for j in jobs}
            j = ashby_cache[token].get(pid)
            return Refresh(False) if j is None else Refresh(True, j.get("descriptionPlain"))
        if ats == "workable":
            d = _get_json(f"https://apply.workable.com/api/v2/accounts/{token}/jobs/{pid}")
            text = " ".join(str(d.get(k) or "") for k in ("description", "requirements", "benefits"))
            return Refresh(True, _strip_html(text) or None)
    except urllib.error.HTTPError as e:
        return Refresh(_http_open(e.code))
    except Exception:
        return Refresh(None)
    return Refresh(None)


# ---- public API ---------------------------------------------------------------
def refresh_offers(
    rows: list[dict],
    cfg: Config,
    on_progress: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, Refresh]:
    """Return job_hash -> Refresh for the given ``seen_jobs`` rows."""
    stop = should_stop or (lambda: False)
    report = on_progress or (lambda _msg: None)
    tokens = {c.name: (c.ats.lower(), c.token) for c in cfg.sources.company_boards.companies}
    by_platform: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_platform[str(r.get("platform") or "")].append(r)

    out: dict[str, Refresh] = {}
    if by_platform.get("indeed") and not stop():
        report(f"Indeed — {len(by_platform['indeed'])} offres")
        out.update(_indeed(by_platform.pop("indeed")))
    if by_platform.get("linkedin") and not stop():
        report(f"LinkedIn — {len(by_platform['linkedin'])} offres (≈1,5 s chacune)")
        out.update(_linkedin(by_platform.pop("linkedin"), stop))
    ashby_cache: dict = {}
    rest = [r for rs in by_platform.values() for r in rs]
    for n, r in enumerate(rest, 1):
        if stop():
            break
        report(f"Autres sources — {n}/{len(rest)}")
        ats_token = tokens.get(str(r.get("company")))
        if ats_token and ats_token[0] == r.get("platform"):
            out[r["job_hash"]] = _board(r, *ats_token, ashby_cache)
        elif r.get("url"):
            out[r["job_hash"]] = Refresh(_http_open(_status_of(str(r["url"]))))
    return out


def apply_refresh(store: JobStore, results: dict[str, Refresh]) -> tuple[int, int]:
    """Persist descriptions and mark closed offers ``expired``. Returns (described, closed)."""
    described = closed = 0
    for job_hash, res in results.items():
        if res.description:
            store.set_description(job_hash, res.description)
            described += 1
        if res.open is False:
            store.update_status(job_hash, "expired")
            closed += 1
    return described, closed
