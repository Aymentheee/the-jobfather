"""Load and validate the user-facing ``config.yaml`` (pydantic).

Every filtering/behaviour rule lives in the YAML file so the whole tool is
reconfigurable without touching code.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class DurationWeeks(BaseModel):
    min: int | None = None
    max: int | None = None


class SearchCfg(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    target_domains: list[str] = Field(default_factory=list)
    contract_types: list[str] = Field(default_factory=list)
    duration_weeks: DurationWeeks = Field(default_factory=DurationWeeks)
    availability: list[str] = Field(default_factory=list)


class BackgroundItem(BaseModel):
    """A project or experience that earns offers a bonus: a plus, never a requirement.
    An offer the scorer keeps that names one of ``keywords`` (company, title or
    description; whole words, plural allowed) gets ``bonus`` points, in code, so it is
    the same every time. Facts written on the CV stay in profile_<lang>.yaml."""

    name: str
    role: str = ""
    summary: str = ""                  # what the project is, for you (not used to match)
    keywords: list[str] = Field(default_factory=list)
    bonus: int = Field(default=10, ge=0, le=50)


class LocationCfg(BaseModel):
    countries: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)        # presets, see jobfather.geo.REGIONS
    exclude_countries: list[str] = Field(default_factory=list)
    exclude_locations: list[str] = Field(default_factory=list)  # cities / free text to drop
    cities: list[str] = Field(default_factory=list)
    remote: bool = False

    def effective_countries(self) -> list[str]:
        """Countries searched: listed ones + region presets, minus exclusions."""
        from .geo import geo_filter

        return geo_filter(self).countries


class FiltersCfg(BaseModel):
    blacklist_keywords: list[str] = Field(default_factory=list)
    blacklist_companies: list[str] = Field(default_factory=list)
    min_score: int = 60
    triage: bool = True           # cheap batched title triage before detailed scoring
    triage_batch: int = 20        # offers per triage call
    score_batch: int = 5          # offers per detailed scoring call (1 = one call each)


class JobspyCfg(BaseModel):
    enabled: bool = True
    sites: list[str] = Field(default_factory=lambda: ["linkedin", "indeed"])
    results_wanted: int = 50
    hours_old: int = 168
    location: str = ""
    country_indeed: str = ""
    linkedin_fetch_description: bool = True  # False = fewer LinkedIn 429s, but no descriptions


class WttjCfg(BaseModel):
    enabled: bool = False
    results_wanted: int = 30


class DirectCfg(BaseModel):
    urls: list[str] = Field(default_factory=list)


class BoardCompany(BaseModel):
    name: str
    ats: str                      # greenhouse | lever | smartrecruiters | ashby | workable | workday
    token: str                    # the board id/slug; for Workday <host>/<site> (see scraping.workday)


class CompanyBoardsCfg(BaseModel):
    """Career boards of big companies, queried via public ATS APIs."""

    enabled: bool = False
    max_per_company: int = 0      # cap postings kept per company (0 = no cap, exhaustive)
    companies: list[BoardCompany] = Field(default_factory=list)


class SourcesCfg(BaseModel):
    jobspy: JobspyCfg = Field(default_factory=JobspyCfg)
    wttj: WttjCfg = Field(default_factory=WttjCfg)
    direct: DirectCfg = Field(default_factory=DirectCfg)
    company_boards: CompanyBoardsCfg = Field(default_factory=CompanyBoardsCfg)


class BrowserCfg(BaseModel):
    engine: str = "firefox"            # firefox | chrome
    user_data_dir: str = ""
    cdp_url: str | None = None
    headless: bool = False


class CvCfg(BaseModel):
    master_template: str = "master_cv.tex"
    output_dir: str = "output"
    max_pages: int = 1
    max_fix_attempts: int = 3


class ApplicationCfg(BaseModel):
    auto_submit: bool = False


class NotificationsCfg(BaseModel):
    """Push alerts for new top offers and due follow-ups. Channel secrets live in
    .env: NTFY_TOPIC (+ NTFY_SERVER), DISCORD_WEBHOOK_URL, TELEGRAM_BOT_TOKEN +
    TELEGRAM_CHAT_ID. Every channel whose variables are set is used."""

    enabled: bool = False
    min_score: int = 70           # alert only for offers scoring at least this
    max_items: int = 10           # offers listed per alert
    follow_up_days: int = 7       # remind to follow up this long after sending


class GoogleSheetsCfg(BaseModel):
    enabled: bool = False
    spreadsheet_name: str = "The Jobfather Applications"
    worksheet_name: str = "Applications"
    credentials_file: str = "google_credentials.json"


class SqliteCfg(BaseModel):
    db_path: str = "data/seen_jobs.sqlite"


class TrackingCfg(BaseModel):
    google_sheets: GoogleSheetsCfg = Field(default_factory=GoogleSheetsCfg)
    sqlite: SqliteCfg = Field(default_factory=SqliteCfg)


class Config(BaseModel):
    default_language: str = "fr"
    search: SearchCfg = Field(default_factory=SearchCfg)
    background: list[BackgroundItem] = Field(default_factory=list)
    location: LocationCfg = Field(default_factory=LocationCfg)
    filters: FiltersCfg = Field(default_factory=FiltersCfg)
    sources: SourcesCfg = Field(default_factory=SourcesCfg)
    browser: BrowserCfg = Field(default_factory=BrowserCfg)
    cv: CvCfg = Field(default_factory=CvCfg)
    application: ApplicationCfg = Field(default_factory=ApplicationCfg)
    tracking: TrackingCfg = Field(default_factory=TrackingCfg)
    notifications: NotificationsCfg = Field(default_factory=NotificationsCfg)

    @classmethod
    def load(cls, path: str | Path = "config.yaml") -> Config:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(
                f"{p} not found. Copy config.example.yaml to config.yaml and edit it."
            )
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return cls.model_validate(data)
