"""LinkedIn + Indeed scraping via python-jobspy."""

from __future__ import annotations

from collections.abc import Callable

from ..config import JobspyCfg
from ..models import Job
from .base import JobSource


def _clean(value) -> str | None:
    """jobspy returns NaN/float for missing cells; normalise to str|None."""
    try:
        import pandas as pd

        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
    except Exception:
        if value is None:
            return None
    s = str(value).strip()
    return s or None


def _on_indeed(country: str) -> bool:
    """Whether Indeed has a site for this country (jobspy rejects the whole query if not)."""
    from jobspy import Country

    try:
        Country(country)
    except ValueError:
        return False
    return True


class JobSpySource(JobSource):
    name = "jobspy"

    def __init__(
        self, cfg: JobspyCfg, keywords: list[str], countries: list[str] | None = None
    ) -> None:
        self.cfg = cfg
        self.keywords = keywords or [""]
        # Sweep every target country (one Indeed/LinkedIn query each); fall back
        # to the single jobspy.location when no country list is given.
        self.countries = countries or [cfg.location]

    def fetch(
        self,
        on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> list[Job]:
        from jobspy import scrape_jobs  # lazy: heavy optional dependency

        jobs: list[Job] = []
        seen_urls: set[str] = set()
        queries = [(c, t) for c in self.countries for t in self.keywords]

        for n, (country, term) in enumerate(queries, 1):
            if should_stop and should_stop():
                break
            if on_progress:
                on_progress(f"{country or '—'} · {term or '—'} ({n}/{len(queries)})")
            sites, indeed_country = self.cfg.sites, country or self.cfg.country_indeed or None
            if indeed_country and not _on_indeed(indeed_country):
                # e.g. Cambodia: no Indeed site, so search LinkedIn only
                sites, indeed_country = [s for s in sites if s != "indeed"], None
            if not sites:
                continue
            try:
                df = scrape_jobs(
                    site_name=sites,
                    search_term=term or None,
                    location=country or self.cfg.location or None,
                    results_wanted=self.cfg.results_wanted,
                    hours_old=self.cfg.hours_old or None,
                    country_indeed=indeed_country,
                    linkedin_fetch_description=self.cfg.linkedin_fetch_description,
                )
            except Exception:
                continue  # unsupported country / transient error: skip, keep going
            if df is None or len(df) == 0:
                continue

            for rec in df.to_dict("records"):
                url = _clean(rec.get("job_url")) or _clean(rec.get("job_url_direct"))
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                jobs.append(
                    Job(
                        platform=_clean(rec.get("site")) or "jobspy",
                        title=_clean(rec.get("title")) or "(untitled)",
                        company=_clean(rec.get("company")) or "(unknown)",
                        url=url,
                        description=_clean(rec.get("description")) or "",
                        location=_clean(rec.get("location")),
                        date_posted=_clean(rec.get("date_posted")),
                        external_id=_clean(rec.get("id")),
                    )
                )
        return jobs
