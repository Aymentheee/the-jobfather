"""The Jobfather command-line interface (Typer)."""

from __future__ import annotations

import contextlib
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .config import Config
from .dedup import APPLICATION_TO_OFFER_STATUS, JobStore
from .models import Job
from .notify import notify_followups, notify_offers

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
    """Run every enabled source (jobspy / WTTJ / company boards / direct URLs)."""
    from .pipeline import collect_offers

    with console.status("Collecte : jobspy · career boards · WTTJ · URLs…") as status:
        jobs, errors = collect_offers(cfg, extra_urls,
                                      on_progress=lambda msg: status.update(f"Collecte : {msg}"))
    for e in errors:
        console.print(f"[yellow]  {e}[/yellow]")
    return jobs


def _new_jobs(cfg: Config, store: JobStore, extra_urls: list[str], fresh: bool) -> list[Job]:
    """Collect, then keep offers not already cached (unless ``fresh``)."""
    from .pipeline import dedup_new

    jobs = _collect(cfg, extra_urls)
    new_jobs = dedup_new(jobs, store, fresh=fresh)
    console.print(f"[bold]{len(jobs)}[/bold] collected, [bold]{len(new_jobs)}[/bold] new.")
    return new_jobs


def _score(cfg: Config, store: JobStore, jobs: list[Job], delay: float) -> dict:
    """Triage + batched scoring (pipeline.score_and_store) with a live status line."""
    from .pipeline import score_and_store

    with console.status("Scoring IA…") as status:
        result = score_and_store(
            cfg, jobs, store, delay=delay,
            on_progress=lambda i, n: status.update(f"Scoring IA… {i}/{n}"))
    summary = (
        f"[green]{len(result['kept'])} kept[/green] · {result['rejected']} rejected"
        f" ({result['triaged']} by the title triage) · {result['llm_calls']} LLM calls"
        f" for {len(jobs)} offers"
    )
    if result["reused"]:
        summary += f" · {result['reused']} verdicts reused"
    if result["errored"]:
        summary += (f" · [yellow]{result['errored']} not scored[/yellow] (network/quota — "
                    "retried next run; add --delay 4)")
    console.print(summary + "\n")
    _report_notify(notify_offers(cfg, result["kept"]))
    return result


def _report_notify(sent: dict[str, str]) -> None:
    for channel, outcome in sent.items():
        color = "green" if outcome == "ok" else "yellow"
        console.print(f"[{color}]↳ alerte {channel} : {outcome}[/{color}]")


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
    new_jobs = _new_jobs(cfg, store, url, fresh)

    if no_llm:
        from .scoring import detect_language

        for job in new_jobs:
            job.language = detect_language(job, cfg.default_language)
            store.upsert_job(job, status="new")
        _print_jobs([(j, None, "") for j in new_jobs])
        return

    _print_jobs(_score(cfg, store, new_jobs, delay)["kept"])


def _print_jobs(rows: list[tuple[Job, int | None, str]]) -> None:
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
    url: str | None = typer.Option(None, "--url", "-u", help="Career-site URL to tailor for"),
    title: str | None = typer.Option(None, "--title", help="Manual offer title"),
    company: str | None = typer.Option(None, "--company", help="Manual offer company"),
    description: str | None = typer.Option(None, "--description", help="Manual offer text"),
    lang: str | None = typer.Option(None, "--lang", help="Force offer language (fr|en)"),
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
    url: str | None = typer.Option(None, "--url", "-u", help="Job application URL"),
    cv: str | None = typer.Option(None, "--cv", help="Use this CV PDF instead of generating one"),
    lang: str | None = typer.Option(None, "--lang", help="Force offer language (fr|en)"),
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
    store.upsert_job(job, score=score, status=APPLICATION_TO_OFFER_STATUS.get(status, "error"))
    store.record_application(job, ai_score=score, cv_pdf_path=cv_path, status=status,
                             follow_up_days=cfg.notifications.follow_up_days)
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
    cv_override: str | None = None,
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

    new_jobs = _new_jobs(cfg, store, [], fresh)
    kept = [(job, score) for job, score, _ in _score(cfg, store, new_jobs, 0.0)["kept"]]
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
    url: str | None = typer.Option(None, "--url", "-u", help="Prepare one offer URL instead of scraping"),
    lang: str | None = typer.Option(None, "--lang", help="Force offer language (fr|en)"),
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
        targets: list[tuple[Job, int | None]] = [(job, None)]
    else:
        new_jobs = _new_jobs(cfg, store, [], fresh)
        targets = [(job, score) for job, score, _ in _score(cfg, store, new_jobs, delay)["kept"]]
        if limit > 0:
            targets = targets[:limit]

    tracker = _sheets_tracker(cfg)
    for i, (job, score) in enumerate(targets, 1):
        if len(targets) > 1:
            console.rule(f"[bold]{i}/{len(targets)}[/bold]  {job.title} @ {job.company}  (score {score})")
        _prepare_one(cfg, job, score, not no_cover, store, tracker, show_cover=(url is not None))

    console.print("\n[bold green]Done.[/bold green] Submit each offer yourself with the CV + cover letter above.")


ACTIVE_STATUSES = ("scored", "prepared", "applied", "interview", "offer")


@app.command()
def refresh(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    all_offers: bool = typer.Option(False, "--all", help="Every stored offer, not only the "
                                    "kept / prepared / applied ones"),
    limit: int = typer.Option(0, "--limit", "-n", help="Max offers to check (0 = all)"),
) -> None:
    """Fetch missing descriptions and mark offers that are no longer online as expired."""
    from .enrich import apply_refresh, refresh_offers

    cfg = _load_config(config)
    store = JobStore(cfg.tracking.sqlite.db_path)
    rows = [r for r in store.list_seen(limit=1_000_000)
            if r["status"] != "expired" and (all_offers or r["status"] in ACTIVE_STATUSES)]
    if limit > 0:
        rows = rows[:limit]
    with console.status(f"Vérification de {len(rows)} offres…") as status:
        results = refresh_offers(rows, cfg, on_progress=lambda m: status.update(m))
    described, closed = apply_refresh(store, results)
    console.print(f"[bold]{len(rows)}[/bold] offres vérifiées · [green]{described}[/green] "
                  f"descriptions à jour · [yellow]{closed}[/yellow] expirées · "
                  f"{len(rows) - len(results)} non vérifiables (limitées ou sans URL)")


@app.command()
def watch(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    delay: float = typer.Option(4.0, "--delay", help="Seconds between LLM calls"),
    no_refresh: bool = typer.Option(False, "--no-refresh",
                                    help="Skip re-checking active offers (descriptions / closed)"),
) -> None:
    """Unattended run for a timer: scrape → triage/score → alert on new top offers →
    refresh active offers → remind due follow-ups."""
    from datetime import datetime

    from .pipeline import dedup_new

    cfg = _load_config(config)
    store = JobStore(cfg.tracking.sqlite.db_path)
    started = datetime.now()
    console.rule(f"The Jobfather watch — {started:%Y-%m-%d %H:%M}")
    jobs = _collect(cfg, [])
    new_jobs = dedup_new(jobs, store)
    console.print(f"[bold]{len(jobs)}[/bold] collected, [bold]{len(new_jobs)}[/bold] new.")
    result = _score(cfg, store, new_jobs, delay)
    store.record_scrape_run(
        started_at=f"{started:%Y-%m-%d %H:%M:%S}",
        finished_at=f"{datetime.now():%Y-%m-%d %H:%M:%S}", origin="watch", state="done",
        collected=len(jobs), new=len(new_jobs), kept=len(result["kept"]),
        rejected=result["rejected"], triaged=result["triaged"], errored=result["errored"],
        llm_calls=result["llm_calls"])
    if not no_refresh:
        refresh(config=config, all_offers=False, limit=0)
    due = store.due_followups()
    if due:
        console.print(f"[yellow]{len(due)} candidature(s) à relancer.[/yellow]")
        _report_notify(notify_followups(cfg, due))


@app.command()
def schedule(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    at: str = typer.Option("08:00", "--at", help="Daily time, HH:MM"),
    install: bool = typer.Option(False, "--install",
                                 help="Write and enable the systemd user timer"),
) -> None:
    """Run `jobfather watch` every day with a systemd user timer (Linux).
    Without --install, only prints the units (and a cron alternative)."""
    import re
    import shutil
    import subprocess

    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
        console.print("[red]--at must be HH:MM (24h).[/red]")
        raise typer.Exit(code=1)
    root = Path.cwd().resolve()
    uv = shutil.which("uv") or "uv"
    cfg_path = Path(config).resolve()
    service = (
        "[Unit]\nDescription=The Jobfather — daily job watch\n\n"
        f"[Service]\nType=oneshot\nWorkingDirectory={root}\n"
        f"ExecStart={uv} run jobfather watch -c {cfg_path}\n"
    )
    timer = (
        f"[Unit]\nDescription=Run The Jobfather watch daily at {at}\n\n"
        f"[Timer]\nOnCalendar=*-*-* {at}:00\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    unit_dir = Path.home() / ".config/systemd/user"
    if not install:
        console.print(f"[bold]{unit_dir}/jobfather-watch.service[/bold]\n{service}")
        console.print(f"[bold]{unit_dir}/jobfather-watch.timer[/bold]\n{timer}")
        hh, mm = at.split(":")
        console.print(f"[dim]Cron alternative: {int(mm)} {int(hh)} * * * cd {root} && "
                      f"{uv} run jobfather watch -c {cfg_path} >> watch.log 2>&1[/dim]\n"
                      "Run again with [bold]--install[/bold] to enable the timer.")
        return
    unit_dir.mkdir(parents=True, exist_ok=True)
    (unit_dir / "jobfather-watch.service").write_text(service, encoding="utf-8")
    (unit_dir / "jobfather-watch.timer").write_text(timer, encoding="utf-8")
    for cmd in (["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "--now", "jobfather-watch.timer"]):
        subprocess.run(cmd, check=True)
    console.print(f"[green]✓ Timer enabled: watch runs daily at {at}.[/green] "
                  "Logs: journalctl --user -u jobfather-watch")


boards_app = typer.Typer(help="Company career boards: find and add companies.",
                         no_args_is_help=True)
app.add_typer(boards_app, name="boards")


@boards_app.command("discover")
def boards_discover(
    name: str = typer.Argument(..., help='Company name, e.g. "Funding Societies", or a '
                                         "Workday careers-page URL"),
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    add: bool = typer.Option(False, "--add", help="Add the best board to config.yaml"),
) -> None:
    """Find a company's board on Greenhouse / Lever / SmartRecruiters / Ashby / Workable
    (or check a Workday careers-page URL)."""
    from .boards import add_board, company_name, discover

    cfg = _load_config(config)
    with console.status(f"Recherche du board de « {name} »…"):
        found = discover(name, cfg)
    if not found:
        console.print("[yellow]Aucun board trouvé (essaie une autre orthographe ; sur Workday, "
                      "passe l'adresse de son site carrières ; sinon c'est un site maison).[/yellow]")
        raise typer.Exit(code=1)
    table = Table()
    for col in ("ATS", "Token", "Offres", "Pertinentes (pays + métier)"):
        table.add_column(col)
    for f in found:
        table.add_row(f.ats, f.token, str(f.total), str(f.matches))
    console.print(table)
    if add:
        best, label = found[0], company_name(name)
        if add_board(config, label, best.ats, best.token):
            console.print(f"[green]✓ Ajouté : {label} ({best.ats}/{best.token})[/green]")
        else:
            console.print("[dim]Déjà présent dans config.yaml.[/dim]")


@boards_app.command("list")
def boards_list(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
) -> None:
    """List the configured company boards."""
    cfg = _load_config(config)
    table = Table()
    for col in ("Entreprise", "ATS", "Token"):
        table.add_column(col)
    for c in cfg.sources.company_boards.companies:
        table.add_row(c.name, c.ats, c.token)
    console.print(table)


def _sheets_tracker(cfg: Config):
    from .tracking import SheetsTracker

    return SheetsTracker(cfg)


@app.command()
def ui(
    config: str = typer.Option("config.yaml", "--config", "-c", help="Path to config.yaml"),
    port: int = typer.Option(8501, "--port", "-p", help="Port for the web UI"),
    address: str = typer.Option("localhost", "--address",
                                help="Interface to listen on (0.0.0.0 inside Docker)"),
) -> None:
    """Launch the local web UI (Streamlit) to scrape and browse offers."""
    import os
    import subprocess
    import sys

    ui_path = Path(__file__).parent / "ui.py"
    env = os.environ.copy()
    env["JOBFATHER_CONFIG"] = str(Path(config).resolve())
    console.print(f"[cyan]The Jobfather UI → http://localhost:{port}  (Ctrl+C to stop)[/cyan]")
    with contextlib.suppress(KeyboardInterrupt):
        subprocess.run(
            [sys.executable, "-m", "streamlit", "run", str(ui_path),
             "--server.port", str(port), "--server.address", address,
             "--server.headless", "true"],
            env=env, check=False,
        )


if __name__ == "__main__":
    app()
