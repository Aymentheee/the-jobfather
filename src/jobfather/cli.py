"""The Jobfather command-line interface (Typer)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from .config import Config
from .dedup import JobStore
from .models import Job

app = typer.Typer(
    name="jobfather",
    help="The Jobfather — automated job search, LaTeX CV tailoring and application-form filling.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


def _load_config(path: str) -> Config:
    try:
        return Config.load(path)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


def _collect(cfg: Config, extra_urls: list[str]) -> list[Job]:
    """Run every enabled source plus any manual direct URLs."""
    jobs: list[Job] = []

    if cfg.sources.jobspy.enabled and cfg.search.keywords:
        from .scraping.jobspy_source import JobSpySource

        console.print("[cyan]• jobspy (LinkedIn/Indeed)…[/cyan]")
        try:
            jobs += JobSpySource(cfg.sources.jobspy, cfg.search.keywords).fetch()
        except Exception as exc:
            console.print(f"[yellow]  jobspy failed: {exc}[/yellow]")

    if cfg.sources.wttj.enabled and cfg.search.keywords:
        from .scraping.wttj import WttjSource

        console.print("[cyan]• Welcome to the Jungle…[/cyan]")
        try:
            jobs += WttjSource(
                cfg.sources.wttj, cfg.search.keywords, headless=cfg.browser.headless
            ).fetch()
        except Exception as exc:
            console.print(f"[yellow]  WTTJ failed: {exc}[/yellow]")

    direct_urls = list(cfg.sources.direct.urls) + list(extra_urls)
    if direct_urls:
        from .scraping.direct import fetch_direct

        console.print(f"[cyan]• direct URLs ({len(direct_urls)})…[/cyan]")
        for url in direct_urls:
            try:
                jobs.append(fetch_direct(url, headless=cfg.browser.headless))
            except Exception as exc:
                console.print(f"[yellow]  {url} failed: {exc}[/yellow]")

    return jobs


@app.command()
def scrape(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    url: list[str] = typer.Option([], "--url", "-u", help="Extra direct career-site URL(s)"),
    fresh: bool = typer.Option(False, "--fresh", help="Ignore the SQLite dedup cache"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Skip LLM scoring (collect only)"),
    delay: float = typer.Option(0.0, "--delay", help="Seconds to wait between LLM scoring calls (avoid rate limits)"),
) -> None:
    """Collect offers, deduplicate, detect language and score them (0-100)."""
    cfg = _load_config(config)
    store = JobStore(cfg.tracking.sqlite.db_path)

    jobs = _collect(cfg, url)
    console.print(f"[bold]{len(jobs)}[/bold] offers collected.")

    # Deduplicate against the SQLite cache.
    new_jobs: list[Job] = []
    for job in jobs:
        if not fresh and store.is_seen(job.dedup_hash()):
            continue
        new_jobs.append(job)
    console.print(f"[bold]{len(new_jobs)}[/bold] new after dedup.")

    if no_llm:
        from .scoring import detect_language

        for job in new_jobs:
            job.language = detect_language(job, cfg.default_language)
            store.upsert_job(job, status="new")
        _print_jobs([(j, None, "") for j in new_jobs])
        return

    import time

    from .scoring import Scorer

    scorer = Scorer(cfg)
    kept: list[tuple[Job, int, str]] = []
    n_rejected = n_errored = 0
    with console.status("Scoring with the LLM…"):
        for job in new_jobs:
            res = scorer.score(job)
            job.language = res.language
            if res.error:
                # Transient failure (network / rate-limit): do NOT cache it,
                # so the offer is retried on the next run instead of lost.
                n_errored += 1
                continue
            keep = (not res.rejected) and res.score >= cfg.filters.min_score
            store.upsert_job(
                job, score=res.score, status="scored" if keep else "rejected"
            )
            if keep:
                kept.append((job, res.score, res.reasons))
            else:
                n_rejected += 1
            if delay:
                time.sleep(delay)

    kept.sort(key=lambda t: t[1], reverse=True)
    summary = (
        f"[green]{len(kept)} kept[/green] · {n_rejected} rejected"
        f" (score < {cfg.filters.min_score} or off-criteria)"
    )
    if n_errored:
        summary += (
            f" · [yellow]{n_errored} not scored[/yellow] (network/rate-limit — "
            "retry, or add --delay 2)"
        )
    console.print(summary + "\n")
    _print_jobs(kept)


def _print_jobs(rows: list[tuple[Job, Optional[int], str]]) -> None:
    if not rows:
        console.print("[dim]Nothing to show.[/dim]")
        return
    table = Table(show_lines=False)
    table.add_column("Score", justify="right", style="bold")
    table.add_column("Lang")
    table.add_column("Title", overflow="fold", max_width=40)
    table.add_column("Company", max_width=24)
    table.add_column("Platform")
    table.add_column("URL", overflow="fold", max_width=40)
    for job, score, _reasons in rows:
        table.add_row(
            "-" if score is None else str(score),
            job.language or "?",
            job.title,
            job.company,
            job.platform,
            job.url,
        )
    console.print(table)


@app.command()
def cv(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Career-site URL to tailor for"),
    title: Optional[str] = typer.Option(None, "--title", help="Manual offer title"),
    company: Optional[str] = typer.Option(None, "--company", help="Manual offer company"),
    description: Optional[str] = typer.Option(None, "--description", help="Manual offer text"),
    lang: Optional[str] = typer.Option(None, "--lang", help="Force offer language (fr|en)"),
) -> None:
    """Tailor master_cv.tex to one offer and compile it to output/ with tectonic."""
    cfg = _load_config(config)

    if url:
        from .scraping.direct import fetch_direct

        console.print(f"[cyan]Fetching {url}…[/cyan]")
        job = fetch_direct(url, headless=cfg.browser.headless)
    elif title and company:
        job = Job(platform="manual", title=title, company=company, url="",
                  description=description or "")
    else:
        console.print("[red]Provide --url OR (--title and --company).[/red]")
        raise typer.Exit(code=1)

    from .scoring import detect_language

    job.language = lang if lang in ("fr", "en") else detect_language(job, cfg.default_language)
    console.print(f"[dim]Offer language: {job.language}[/dim]")

    from .cv import generate_cv

    with console.status("Adapting & compiling the CV…"):
        res = generate_cv(job, cfg)

    if res.ok:
        console.print(f"[green]✓ {res.message}[/green]")
        console.print(f"  PDF: [bold]{res.pdf_path}[/bold]")
        console.print(f"  TeX: {res.tex_path}")
    else:
        console.print(f"[red]✗ {res.message}[/red]")
        raise typer.Exit(code=1)


@app.command()
def apply(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Job application URL"),
    cv: Optional[str] = typer.Option(None, "--cv", help="Use this CV PDF instead of generating one"),
    lang: Optional[str] = typer.Option(None, "--lang", help="Force offer language (fr|en)"),
    no_cover: bool = typer.Option(False, "--no-cover", help="Do not generate a cover message"),
) -> None:
    """Fill one application form (human-in-the-loop) with browser-use, then pause
    before Submit for your confirmation."""
    cfg = _load_config(config)
    if not url:
        console.print("[red]--url is required.[/red]")
        raise typer.Exit(code=1)

    from .scoring import detect_language
    from .scraping.direct import fetch_direct

    console.print(f"[cyan]Fetching {url}…[/cyan]")
    job = fetch_direct(url, headless=cfg.browser.headless)
    job.language = lang if lang in ("fr", "en") else detect_language(job, cfg.default_language)
    console.print(f"[dim]{job.title} @ {job.company} — language: {job.language}[/dim]")

    # Login-walled boards (LinkedIn/Indeed) can't be read without a session, so the
    # CV/cover would be built from a "Sign in" page. Warn and let the user supply text.
    wall = ("join linkedin", "sign in", "log in", "se connecter", "connexion")
    if any(w in job.title.lower() for w in wall) or len(job.description) < 120:
        console.print(
            "[yellow]⚠ The page looks login-walled or empty (common on LinkedIn/"
            "Indeed). The CV/cover would be built from this, not the real offer.\n"
            "  → Prefer a direct ATS URL (Greenhouse/Lever/Workday/SmartRecruiters) "
            "or Welcome to the Jungle for a reliable apply test.[/yellow]"
        )

    _apply_one(cfg, job, score=None, cv_override=cv, with_cover=not no_cover)


def _track(cfg: Config, job: Job, score, cv_path, status, store=None, tracker=None) -> None:
    """Record an application outcome in SQLite and (if enabled) Google Sheets."""
    store = store or JobStore(cfg.tracking.sqlite.db_path)
    db_status = {"Envoyée": "applied", "Ignorée": "skipped", "Préparée": "prepared"}.get(status, "error")
    store.upsert_job(job, score=score, status=db_status)
    store.record_application(job, ai_score=score, cv_pdf_path=cv_path, status=status)
    try:
        from .tracking import SheetsTracker

        tracker = tracker or SheetsTracker(cfg)
        if tracker.log(job, score, cv_path, status):
            console.print("[dim]↳ logged to Google Sheets[/dim]")
    except Exception as exc:
        console.print(f"[yellow]↳ Google Sheets log failed: {exc}[/yellow]")


def _apply_one(
    cfg: Config,
    job: Job,
    score=None,
    cv_override: Optional[str] = None,
    with_cover: bool = True,
    store=None,
    tracker=None,
):
    """CV → cover → fill form (human-in-the-loop) → track, for one offer."""
    if cv_override:
        cv_path = cv_override
        console.print(f"[dim]Using CV: {cv_path}[/dim]")
    else:
        from .cv import generate_cv

        with console.status("Tailoring & compiling the CV…"):
            res = generate_cv(job, cfg)
        if not res.ok:
            console.print(f"[red]CV generation failed: {res.message}[/red]")
            _track(cfg, job, score, None, "Erreur", store, tracker)
            return None
        cv_path = str(res.pdf_path)
        console.print(f"[green]CV ready:[/green] {cv_path}")

    cover = ""
    if with_cover:
        from .cover_letter import generate_cover_message
        from .cv.generate import friendly_llm_error

        try:
            with console.status("Writing the cover message…"):
                cover = generate_cover_message(job, cfg)
            console.print("[green]Cover message ready.[/green]")
        except Exception as exc:
            console.print(f"[yellow]Cover message skipped — {friendly_llm_error(exc)}[/yellow]")

    from .apply import apply_to_job

    result = apply_to_job(job, cv_path, cover, cfg)
    color = {"Envoyée": "green", "Ignorée": "yellow", "Erreur": "red"}.get(result.status, "white")
    console.print(f"[{color}]{result.status}[/{color}] — {result.message}")
    _track(cfg, job, score, cv_path, result.status, store, tracker)
    return result


@app.command()
def run(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    limit: int = typer.Option(0, "--limit", "-n", help="Max offers to apply to (0 = all kept)"),
    fresh: bool = typer.Option(False, "--fresh", help="Ignore the SQLite dedup cache"),
) -> None:
    """Full pipeline: scrape → dedup → score → (per kept offer) CV → cover → apply → track."""
    cfg = _load_config(config)
    store = JobStore(cfg.tracking.sqlite.db_path)

    jobs = _collect(cfg, [])
    new_jobs = [
        j for j in jobs if fresh or not store.is_seen(j.dedup_hash())
    ]
    console.print(f"[bold]{len(jobs)}[/bold] collected, [bold]{len(new_jobs)}[/bold] new.")

    from .scoring import Scorer

    scorer = Scorer(cfg)
    kept: list[tuple[Job, int]] = []
    with console.status("Scoring…"):
        for job in new_jobs:
            r = scorer.score(job)
            job.language = r.language
            if r.error:
                continue  # don't cache transient failures; retry next run
            keep = (not r.rejected) and r.score >= cfg.filters.min_score
            store.upsert_job(job, score=r.score, status="scored" if keep else "rejected")
            if keep:
                kept.append((job, r.score))
    kept.sort(key=lambda t: t[1], reverse=True)
    if limit > 0:
        kept = kept[:limit]
    console.print(f"[green]{len(kept)}[/green] offer(s) to apply to.\n")

    from .tracking import SheetsTracker

    tracker = SheetsTracker(cfg)
    for i, (job, score) in enumerate(kept, 1):
        console.rule(f"[bold]{i}/{len(kept)}[/bold]  {job.title} @ {job.company}  (score {score})")
        _apply_one(cfg, job, score=score, store=store, tracker=tracker)


def _prepare_one(cfg, job, score, with_cover, store, tracker, show_cover) -> None:
    """Tailor the CV + cover letter for one offer (no browser). Saves files."""
    from datetime import date

    from .cv import generate_cv
    from .cv.generate import _slug, friendly_llm_error

    with console.status("Tailoring & compiling the CV…"):
        res = generate_cv(job, cfg)
    if not res.ok:
        console.print(f"[red]✗ CV failed: {res.message}[/red]")
        _track(cfg, job, score, None, "Erreur", store, tracker)
        return
    console.print(f"[green]✓ CV:[/green] {res.pdf_path}")

    if with_cover:
        from .cover_letter import generate_cover_message

        try:
            with console.status("Writing the cover letter…"):
                cover = generate_cover_message(job, cfg)
            cover_path = Path(cfg.cv.output_dir) / (
                f"cover_{_slug(job.company)}_{date.today().isoformat()}.txt"
            )
            cover_path.write_text(cover, encoding="utf-8")
            console.print(f"[green]✓ Cover letter:[/green] {cover_path}")
            if show_cover:
                console.print(f"\n[dim]{cover}[/dim]\n")
        except Exception as exc:
            console.print(f"[yellow]Cover letter skipped — {friendly_llm_error(exc)}[/yellow]")

    _track(cfg, job, score, str(res.pdf_path), "Préparée", store, tracker)


@app.command()
def prepare(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Prepare one offer URL instead of scraping"),
    lang: Optional[str] = typer.Option(None, "--lang", help="Force offer language (fr|en)"),
    limit: int = typer.Option(0, "--limit", "-n", help="Max offers to prepare (0 = all kept)"),
    fresh: bool = typer.Option(False, "--fresh", help="Ignore the SQLite dedup cache"),
    no_cover: bool = typer.Option(False, "--no-cover", help="Do not generate cover letters"),
    delay: float = typer.Option(0.0, "--delay", help="Seconds between LLM scoring calls"),
) -> None:
    """FREE pipeline (no browser): scrape → score → tailor a CV + cover letter per
    offer. Produces output/cv_*.pdf and output/cover_*.txt to submit yourself."""
    cfg = _load_config(config)
    store = JobStore(cfg.tracking.sqlite.db_path)

    if url:
        from .scoring import detect_language
        from .scraping.direct import fetch_direct

        console.print(f"[cyan]Fetching {url}…[/cyan]")
        job = fetch_direct(url, headless=cfg.browser.headless)
        job.language = lang if lang in ("fr", "en") else detect_language(job, cfg.default_language)
        console.print(f"[dim]{job.title} @ {job.company} — language: {job.language}[/dim]")
        targets: list[tuple[Job, Optional[int]]] = [(job, None)]
    else:
        import time

        from .scoring import Scorer

        jobs = _collect(cfg, [])
        new_jobs = [j for j in jobs if fresh or not store.is_seen(j.dedup_hash())]
        console.print(f"[bold]{len(jobs)}[/bold] collected, [bold]{len(new_jobs)}[/bold] new.")

        scorer = Scorer(cfg)
        kept: list[tuple[Job, Optional[int]]] = []
        n_rejected = n_errored = 0
        with console.status("Scoring with the LLM…"):
            for job in new_jobs:
                r = scorer.score(job)
                job.language = r.language
                if r.error:
                    n_errored += 1
                    continue
                keep = (not r.rejected) and r.score >= cfg.filters.min_score
                store.upsert_job(job, score=r.score, status="scored" if keep else "rejected")
                if keep:
                    kept.append((job, r.score))
                else:
                    n_rejected += 1
                if delay:
                    time.sleep(delay)
        kept.sort(key=lambda t: (t[1] or 0), reverse=True)
        if limit > 0:
            kept = kept[:limit]
        summary = f"[green]{len(kept)} to prepare[/green] · {n_rejected} rejected"
        if n_errored:
            summary += f" · [yellow]{n_errored} not scored[/yellow] (retry / --delay 2)"
        console.print(summary + "\n")
        targets = kept

    tracker = _sheets_tracker(cfg)
    for i, (job, score) in enumerate(targets, 1):
        if len(targets) > 1:
            console.rule(f"[bold]{i}/{len(targets)}[/bold]  {job.title} @ {job.company}  (score {score})")
        _prepare_one(cfg, job, score, not no_cover, store, tracker, show_cover=(url is not None))

    console.print("\n[bold green]Done.[/bold green] Submit each offer yourself with the CV + cover letter above.")


def _sheets_tracker(cfg: Config):
    from .tracking import SheetsTracker

    return SheetsTracker(cfg)


@app.command()
def ui(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    port: int = typer.Option(8501, "--port", "-p", help="Port for the web UI"),
) -> None:
    """Launch the local web UI (Streamlit) to scrape and browse offers."""
    import os
    import subprocess
    import sys

    ui_path = Path(__file__).parent / "ui.py"
    env = os.environ.copy()
    env["JOBFATHER_CONFIG"] = str(Path(config).resolve())
    console.print(f"[cyan]The Jobfather UI → http://localhost:{port}  (Ctrl+C to stop)[/cyan]")
    try:
        subprocess.run(
            [sys.executable, "-m", "streamlit", "run", str(ui_path),
             "--server.port", str(port)],
            env=env,
        )
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    app()
