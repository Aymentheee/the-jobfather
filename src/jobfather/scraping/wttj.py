"""Welcome to the Jungle (WTTJ) scraper via Playwright.

WTTJ is an Algolia-backed, client-rendered site, so we drive a real browser.
Selectors are centralised below because WTTJ changes its markup regularly —
tweak ``_CARD`` / ``_DESC`` here if the layout shifts.
"""

from __future__ import annotations

import re
import urllib.parse

from ..config import WttjCfg
from ..models import Job
from .base import JobSource

_BASE = "https://www.welcometothejungle.com"
_SEARCH = _BASE + "/fr/jobs?query={query}&page={page}"
# Job-card anchors look like /fr/companies/<company>/jobs/<slug>
_CARD = "a[href*='/jobs/']"
_DESC = "div[data-testid='job-section-description'], section, main"


class WttjSource(JobSource):
    name = "wttj"

    def __init__(
        self,
        cfg: WttjCfg,
        keywords: list[str],
        headless: bool = True,
        fetch_descriptions: bool = True,
    ) -> None:
        self.cfg = cfg
        self.keywords = keywords or [""]
        self.headless = headless
        self.fetch_descriptions = fetch_descriptions

    def fetch(self) -> list[Job]:
        from playwright.sync_api import sync_playwright  # lazy import

        jobs: dict[str, Job] = {}
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless)
            page = browser.new_page()
            for term in self.keywords:
                self._collect_term(page, term, jobs)
            if self.fetch_descriptions:
                for job in list(jobs.values())[: self.cfg.results_wanted]:
                    if not job.description:
                        job.description = self._fetch_description(page, job.url)
            browser.close()
        return list(jobs.values())[: self.cfg.results_wanted]

    def _collect_term(self, page, term: str, jobs: dict[str, Job]) -> None:
        query = urllib.parse.quote(term)
        page.goto(_SEARCH.format(query=query, page=1), wait_until="networkidle")
        try:
            page.wait_for_selector(_CARD, timeout=15000)
        except Exception:
            return
        for anchor in page.query_selector_all(_CARD):
            href = anchor.get_attribute("href") or ""
            if "/jobs/" not in href:
                continue
            url = href if href.startswith("http") else _BASE + href
            url = url.split("?")[0]
            if url in jobs:
                continue
            title = (anchor.inner_text() or "").strip().split("\n")[0]
            company = self._company_from_url(url)
            jobs[url] = Job(
                platform="wttj",
                title=title or "(untitled)",
                company=company,
                url=url,
                external_id=url.rsplit("/", 1)[-1],
            )

    def _fetch_description(self, page, url: str) -> str:
        try:
            page.goto(url, wait_until="networkidle", timeout=20000)
            el = page.query_selector(_DESC)
            return (el.inner_text() if el else page.inner_text("body"))[:6000].strip()
        except Exception:
            return ""

    @staticmethod
    def _company_from_url(url: str) -> str:
        m = re.search(r"/companies/([^/]+)/jobs/", url)
        return m.group(1).replace("-", " ").title() if m else "(unknown)"
