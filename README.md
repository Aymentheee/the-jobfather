# The Jobfather

> *"I'll make them an offer they can't refuse."* 🎬

Open-source toolkit to **automate the job/internship search, tailor a LaTeX CV per offer, and fill application forms** — human-in-the-loop by default.

It is 100% generic: a single `config.yaml` drives every rule (keywords, duration, country, contract type, exclusions, language, browser profile, auto-submit), so the same codebase handles very different searches (e.g. a 5–9 week Data/Cybersecurity internship in Asia, or a Psychology internship in France) with **no code change**.

> **Status:** V1 — human-in-the-loop. The agent fills everything and pauses before the final *Submit*; you confirm in the terminal.

---

## How it works

```
 config.yaml ──┐
               ├─▶ 1. Collect & filter   python-jobspy (LinkedIn/Indeed) + Playwright (WTTJ) + manual career URLs
               │                         └─ dedup (SQLite) ─ detect language ─ LLM score 0–100 ─ drop false positives
 profile_fr /  ├─▶ 2. Tailor CV          LLM picks relevant projects/skills from profile_<lang>.yaml,
 profile_en ───┤                         adapts master_cv.tex, compiles with tectonic, enforces 1 page
 master_cv.tex ┤
               ├─▶ 3. Cover letter        short message / letter generated in the offer's language
               ├─▶ 4. Fill form           browser-use drives your logged-in browser, uploads the PDF,
               │                          then PAUSES before Submit  ([Enter]=send, s=skip)
               └─▶ 5. Track               one row per application in Google Sheets (gspread)
```

## Tech stack

| Concern            | Tool |
|--------------------|------|
| Language / env     | Python 3.11+, [`uv`](https://docs.astral.sh/uv/) |
| Job scraping       | `python-jobspy` (LinkedIn, Indeed) + dedicated Playwright scraper (WTTJ) + **company career boards** via public ATS APIs (Greenhouse/Lever/SmartRecruiters/Ashby/Workable — every page of every target country, ~50 big groups seeded) + manual career URLs |
| Form filling       | `browser-use` (Playwright) against an existing Firefox/Chrome profile (`user_data_dir` / CDP) |
| LLM (cheap, agnostic) | `litellm` — switch model via `.env` (default `gemini/gemini-flash-lite-latest` or `deepseek/deepseek-chat`) |
| CV compilation     | `tectonic` (XeTeX) — output in `output/` |
| Tracking           | Google Sheets (`gspread`) + local SQLite dedup cache |

## Requirements

- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- [`tectonic`](https://tectonic-typesetting.github.io/) on your `PATH`
- A logged-in Firefox or Chrome profile (to keep sessions and limit CAPTCHAs)
- An LLM API key (Gemini / DeepSeek / OpenRouter / OpenAI)
- (Optional) A Google service-account JSON for Sheets tracking

## Setup

```bash
# 1. Install dependencies into a local venv
uv sync

# 2. Install the Playwright browser(s)
uv run playwright install

# 3. Create your private config from the examples
cp config.example.yaml   config.yaml
cp profile.example.yaml  profile_fr.yaml
cp profile.example.yaml  profile_en.yaml   # then translate it to English
cp .env.example          .env

# 4. Add your LaTeX CV template as master_cv.tex (XeTeX/tectonic compatible)
```

Then edit `config.yaml`, `profile_fr.yaml`, `profile_en.yaml` and `.env`.

> **LaTeX note:** the template must be XeTeX/Tectonic compatible. Do **not** use pdfLaTeX-only commands such as `\input{glyphtounicode}` or `\pdfgentounicode=1` — tectonic will fail to compile them.

### Google Sheets tracking (optional)

1. In Google Cloud, create a **service account** and download its JSON key.
2. Save it as `google_credentials.json` at the repo root (gitignored).
3. Create a Google Sheet, name it to match `tracking.google_sheets.spreadsheet_name`,
   and **share it (Editor)** with the service account's `client_email`.

Each application then appends a row: Date, Company, Position, Platform, URL, AI score,
CV PDF path, Status. Without credentials the step is skipped silently (SQLite still logs).

## Privacy

`config.yaml`, `profile_fr.yaml`, `profile_en.yaml`, `master_cv.tex`, `.env` and any `*credentials*.json` are **gitignored**. Only the `*.example.*` templates are versioned. Nothing personal is committed.

## Usage (planned CLI)

```bash
uv run jobfather ui                  # local web UI: scrape & browse offers (Streamlit)
uv run jobfather scrape              # collect, dedup & score offers (0-100)
uv run jobfather cv --url <URL>      # tailor master_cv.tex to one offer → output/*.pdf
uv run jobfather prepare             # FREE: scrape → score → CV + cover letter per offer (no browser)
uv run jobfather prepare --url <URL> # FREE: CV + cover letter for one offer, to submit yourself
uv run jobfather apply --url <URL>   # tailor CV + cover message, fill the form, pause before Submit
uv run jobfather run                 # full pipeline: scrape → score → CV → apply → track
```

> **Free, no-API-billing workflow:** `prepare` does everything except the browser
> form-fill. It scores offers and writes `output/cv_<company>_<date>.pdf` and
> `output/cover_<company>_<date>.txt` for each kept offer, so you submit them
> yourself. This is the high-value part (per-offer tailoring) and stays within the
> LLM free tier; only the token-heavy `apply` agent benefits from paid API limits.

### Web UI

```bash
uv run jobfather ui          # opens http://localhost:8501
```
A local multipage [Streamlit](https://streamlit.io/) app (Kapsys-inspired look,
light/dark theme via the ⋮ menu → Settings):

- **Offres** — stats, score distribution chart, filters synced to the URL (shareable
  views), and a side drawer per offer (description, score reasons, prepare / mark as
  applied / skip).
- **Scraper** — runs every enabled source in the background (switching pages doesn't
  interrupt it; a sidebar badge shows progress everywhere), with optional AI scoring,
  a delay knob and a Stop button.
- **Préparer** — free CV + cover letter for one offer, downloadable.
- **Candidatures** — history of prepared, sent and skipped applications.

### Reusing your logged-in browser (Module 3)

`browser-use` 1.0 is **Chromium/Chrome only** (no Firefox). The most reliable way to
keep your sessions (and limit CAPTCHAs) is to start a Chromium-based browser with a
remote-debugging port and point `config.yaml` at it.

> **Chrome blocks remote debugging on the default profile** for security, so you must
> use a **dedicated** `--user-data-dir` and sign in once inside that window (sessions
> then persist there for future runs):

```bash
google-chrome-stable --remote-debugging-port=9222 --user-data-dir="$HOME/.jobfather-chrome"
# verify it is live:  curl -s http://localhost:9222/json/version
```
```yaml
# config.yaml
browser:
  cdp_url: "http://localhost:9222"
```

By default the agent fills everything, uploads the CV and pastes the cover message,
then **pauses before the final Submit** — press `[Enter]` to send or `s` to skip.
Set `application.auto_submit: true` for fully autonomous submission (V2).

## License

MIT — see `LICENSE`.
