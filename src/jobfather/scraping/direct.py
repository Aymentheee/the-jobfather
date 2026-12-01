"""Direct career-site URL scraper (Workday / Greenhouse / Lever / SmartRecruiters).

These ATS pages are JS-rendered, so we render with Playwright and extract the
visible posting text. ``platform`` is inferred from the host for tracking.
"""

from __future__ import annotations

import urllib.parse

from ..models import Job


def detect_platform(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    for key in ("workday", "greenhouse", "lever", "smartrecruiters"):
        if key in host or key in url.lower():
            return key
    return "direct"


def fetch_direct(url: str, headless: bool = True) -> Job:
    """Render one career-site posting into a :class:`Job`."""
    from playwright.sync_api import sync_playwright  # lazy import

    title = company = "(unknown)"
    description = ""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        page = browser.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=30000)
            raw_title = (page.title() or "").strip()
            if raw_title:
                # Titles are usually "Role - Company" or "Role | Company".
                parts = [p.strip() for p in __import__("re").split(r"[|\-–—]", raw_title)]
                title = parts[0] or raw_title
                if len(parts) > 1:
                    company = parts[-1]
            h1 = page.query_selector("h1")
            if h1 and h1.inner_text().strip():
                title = h1.inner_text().strip()
            description = page.inner_text("body")[:8000].strip()
        finally:
            browser.close()

    return Job(
        platform=detect_platform(url),
        title=title,
        company=company,
        url=url,
        description=description,
        external_id=url.split("?")[0].rstrip("/").rsplit("/", 1)[-1],
    )
