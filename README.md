# The Jobfather

> *"I'll make them an offer they can't refuse."* 🎬

[![CI](https://github.com/Aymentheee/the-jobfather/actions/workflows/ci.yml/badge.svg)](https://github.com/Aymentheee/the-jobfather/actions/workflows/ci.yml)

Open-source toolkit to **automate the job/internship search, tailor a LaTeX CV per offer, fill application forms and follow up** — human-in-the-loop by default.

It is 100% generic: a single `config.yaml` drives every rule (keywords, domains, duration, countries, contract type, exclusions, language, browser, alerts), so the same codebase handles very different searches (e.g. a 5–9 week Data/Cybersecurity internship in Asia, or a Psychology internship in France) with **no code change**.

![Accueil](docs/screenshots/offers.png)

---

## What it does

| | |
|---|---|
| **Collect** | LinkedIn + Indeed (`python-jobspy`, one sweep per country), Welcome to the Jungle (Playwright), and the **career boards of ~110 big companies** read exhaustively through their public ATS APIs (Greenhouse, Lever, SmartRecruiters, Ashby, Workable), plus **Workday** career sites (NVIDIA, Micron, Intel…) read politely within its rate limit: titles and locations only, one call every 6 s, internships filtered server side. |
| **Score cheaply** | A batched **title triage** drops clear mismatches (one LLM call per 20 offers), then the survivors are **scored 5 per call**; the same role found on two sources is scored once. Real run: **30 LLM calls for 328 offers**, so an exhaustive scrape fits in a free tier. |
| **Value your projects** | A `background` section in `config.yaml` lists projects or experiences with keywords (e.g. a FinTech project: `fintech`, `banking`, `payments`, `crypto`): an offer the AI keeps that names one of them gets a fixed **bonus** (10 points by default), applied in code and shown in its reasons ("atout Kapsys : fintech (+10)"); no extra LLM call. |
| **Keep offers fresh** | Missing descriptions are fetched (ATS APIs, Indeed by job key, LinkedIn's public page) and closed postings are marked *expired* and hidden. |
| **Search anywhere** | Any of the world's ~200 countries (LinkedIn only where Indeed has no site), whole **regions** (East / Southeast Asia, Western Europe, …) and **exclusions** (countries, cities): multi-country postings are kept only when they name a place you search ("Mumbai, Hong Kong or London" stays, "APAC, Bangalore" goes when India is excluded). |
| **Build your profile** | Import **several CVs** (PDF, Word, LaTeX, text): only what your profile lacks is proposed, you tick what to keep, and it can be translated into your other-language profile. Add experiences / projects / skills by hand, or edit the YAML (validated, backed up). |
| **Tailor** | One-page CV adapted from `master_cv.tex` with facts from `profile_<lang>.yaml` only (anti-hallucination), compiled with tectonic, **keeping your template's bold and italics** (pdfLaTeX font packages are mapped to their OpenType twins under XeTeX); cover letter in the offer's language, editable in the UI. |
| **Apply** | Greenhouse / Lever / Ashby forms are **pre-filled without any LLM** (identity, contact, CV upload, cover letter) in your own Chrome; you review and submit. Other sites fall back to a `browser-use` agent. |
| **Follow up** | Pipeline board (prepared → sent → interview → offer), follow-up reminders after N days with an AI-drafted message, and **interview preparation** (likely questions with answer plans from your real experience). |
| **Watch** | `jobfather watch` on a daily timer + push **alerts** (ntfy.sh, Discord, Telegram) for new top offers and due follow-ups. |

## Web UI

```bash
uv run jobfather ui          # http://localhost:8501
```

| | |
|---|---|
| ![Scraper](docs/screenshots/scrape.png) | ![Candidatures](docs/screenshots/applications.png) |
| **Scraper** — runs in the background (switch pages freely), live progress, Stop button, add a company's career board in one click. | **Candidatures** — reminders, pipeline board / editable table, interview prep. |
| ![Offres table](docs/screenshots/offers-table.png) | ![Paramètres](docs/screenshots/settings.png) |
| **Offres** — its own page, straight to the table: filters synced to the URL (rejected / expired hidden by default), CSV export, side drawer per offer (description, score reasons, prepare CV + letter, pre-fill the form). | **Paramètres** — search, zones (regions, exclusions), sources, boards, scoring and alerts; edits `config.yaml` with comments kept, validated before saving. |
| ![Analyse](docs/screenshots/analytics.png) | ![Profil](docs/screenshots/profile.png) |
| **Accueil** (landing page) — best offers, key figures, score distribution per source and 30-day activity; the Scraper page keeps the history of every collection (UI and daily `watch`). | **Profil** — import several CVs, review the proposed additions, add entries by hand, edit the YAML. |

Light and dark themes (⋮ menu → Settings → Theme). The look follows a gold/warm design system (Plus Jakarta Sans).

## Command line

```bash
uv run jobfather scrape [--delay 4]        # collect, dedup, triage + score (0-100)
uv run jobfather refresh [--all]           # fetch missing descriptions, mark closed offers expired
uv run jobfather prepare [--url URL]       # CV + cover letter per kept offer (no browser)
uv run jobfather cv --url URL              # tailor the CV to one offer → output/*.pdf
uv run jobfather apply --url URL           # CV + letter, fill the form, confirm before submitting
uv run jobfather run                       # scrape → score → apply, offer by offer
uv run jobfather watch                     # unattended: scrape + score + alerts + refresh + reminders
uv run jobfather schedule --at 08:00 [--install]   # run `watch` daily (systemd user timer / cron)
uv run jobfather boards discover "Company" [--add] # find a company's board on the 5 ATS
uv run jobfather boards list
uv run jobfather ui [--port 8501]
```

## Setup

Requirements: Python 3.11+, [`uv`](https://docs.astral.sh/uv/), [`tectonic`](https://tectonic-typesetting.github.io/) on your `PATH`, an LLM API key (Gemini free tier works; DeepSeek / OpenRouter / OpenAI too).

```bash
uv sync                                   # dependencies
uv run playwright install chromium        # browser for WTTJ / form filling tests
cp config.example.yaml   config.yaml
cp profile.example.yaml  profile_fr.yaml
cp profile.example.yaml  profile_en.yaml  # then translate it to English
cp .env.example          .env             # LLM key, optional alert channels
# add your LaTeX CV as master_cv.tex (XeTeX/tectonic compatible)
```

> **LaTeX note:** the template must be XeTeX/Tectonic compatible. Do **not** use pdfLaTeX-only commands such as `\input{glyphtounicode}` or `\pdfgentounicode=1`.

### Docker

```bash
docker build -t jobfather .
docker run --rm -p 8501:8501 -v "$PWD":/data jobfather            # web UI on :8501
docker run --rm -v "$PWD":/data jobfather jobfather watch          # any CLI command
```
Your private files (`config.yaml`, profiles, `master_cv.tex`, `.env`, `data/`, `output/`) stay in the mounted folder; nothing personal is baked into the image. To pre-fill forms from the container, point `browser.cdp_url` at `http://host.docker.internal:9222` and add `--add-host=host.docker.internal:host-gateway`.

### Your browser (form pre-filling)

Forms are filled in **your** Chrome so your sessions are reused. Chrome refuses remote debugging on its default profile, so use a dedicated one and sign in once:

```bash
google-chrome-stable --remote-debugging-port=9222 --user-data-dir="$HOME/.jobfather-chrome"
```
```yaml
# config.yaml
browser:
  cdp_url: "http://localhost:9222"
```
Nothing is submitted without your confirmation unless `application.auto_submit: true`.

### Alerts (optional)

Set `notifications.enabled: true` in `config.yaml` and any channel in `.env`:

| Channel | `.env` |
|---|---|
| [ntfy.sh](https://ntfy.sh) push (free, no account — install the app and subscribe to your topic) | `NTFY_TOPIC=<long-random-name>` |
| Discord | `DISCORD_WEBHOOK_URL=…` |
| Telegram | `TELEGRAM_BOT_TOKEN=…` and `TELEGRAM_CHAT_ID=…` |

Test it from **Paramètres → Envoyer une alerte de test**, then `uv run jobfather schedule --install` for a daily run.

### Google Sheets tracking (optional)

1. Create a Google Cloud **service account**, download its JSON key as `google_credentials.json` (gitignored).
2. Create a Sheet named like `tracking.google_sheets.spreadsheet_name` and share it (Editor) with the service account's `client_email`.

Each application then appends a row (date, company, position, platform, URL, AI score, CV, status). Without credentials the step is skipped; SQLite always logs.

## Privacy

`config.yaml`, `profile_*.yaml`, `master_cv.tex`, `.env`, `*credentials*.json`, `data/` (database, profile backups) and `output/` are **gitignored**; only the `*.example.*` templates are versioned. The CV and cover letter may only use facts from your profile files, and the profile is only ever added to: every write from the UI is preceded by a timestamped backup in `data/backups/`.

## Development

```bash
uv sync --extra dev
uv run pytest -q                 # 56 tests: pipeline (fake LLM), store, alerts, boards,
                                 # geography, profile import, CV bold/fonts, refresh parsing,
                                 # background runner, form filler on local copies of the
                                 # Greenhouse / Lever / Ashby forms
uv run ruff check src tests
uvx ty@1.4.0 check src/jobfather --python .venv
```
CI runs all of the above on every push, and builds + smoke-tests the Docker image.

## License

MIT — see `LICENSE`.
