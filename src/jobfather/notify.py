"""Push notifications: new top offers and applications due for a follow-up.

Channels are enabled by environment variables (put them in .env), any combination:
- ntfy.sh: ``NTFY_TOPIC`` (+ optional ``NTFY_SERVER``) — free phone push, no account.
  Anyone who knows the topic can read it, so pick a long random one.
- Discord: ``DISCORD_WEBHOOK_URL``.
- Telegram: ``TELEGRAM_BOT_TOKEN`` + ``TELEGRAM_CHAT_ID``.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Iterable

from .config import Config
from .models import Job


def _post_json(url: str, payload: dict) -> None:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15):  # noqa: S310 (user-configured endpoints)
        pass


def channels() -> list[str]:
    """Names of the channels configured in the environment."""
    out = []
    if os.getenv("NTFY_TOPIC"):
        out.append("ntfy")
    if os.getenv("DISCORD_WEBHOOK_URL"):
        out.append("discord")
    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        out.append("telegram")
    return out


def send(title: str, body: str, click_url: str | None = None) -> dict[str, str]:
    """Send to every configured channel. Returns channel -> "ok" or the error."""
    results: dict[str, str] = {}
    for name in channels():
        try:
            if name == "ntfy":
                server = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
                payload = {"topic": os.environ["NTFY_TOPIC"], "title": title,
                           "message": body, "tags": ["briefcase"]}
                if click_url:
                    payload["click"] = click_url
                _post_json(server, payload)  # JSON publish keeps UTF-8 titles intact
            elif name == "discord":
                _post_json(os.environ["DISCORD_WEBHOOK_URL"],
                           {"content": f"**{title}**\n{body}"[:2000]})
            elif name == "telegram":
                api = os.getenv("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
                _post_json(f"{api}/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                           {"chat_id": os.environ["TELEGRAM_CHAT_ID"],
                            "text": f"{title}\n\n{body}"[:4000],
                            "disable_web_page_preview": True})
            results[name] = "ok"
        except Exception as exc:
            results[name] = f"{type(exc).__name__}: {exc}"
    return results


def notify_offers(cfg: Config, kept: Iterable[tuple[Job, int, str]]) -> dict[str, str]:
    """Alert about newly kept offers scoring at least ``notifications.min_score``."""
    n = cfg.notifications
    top = sorted((k for k in kept if k[1] >= n.min_score), key=lambda k: -k[1])
    if not n.enabled or not top:
        return {}
    lines = [f"• {score} — {job.title} @ {job.company} ({job.location or '—'})\n  {job.url}"
             for job, score, _ in top[: n.max_items]]
    more = f"\n… et {len(top) - n.max_items} autres" if len(top) > n.max_items else ""
    title = f"The Jobfather : {len(top)} nouvelle(s) offre(s) ≥ {n.min_score}"
    return send(title, "\n".join(lines) + more, click_url=top[0][0].url)


def notify_followups(cfg: Config, due: list[dict]) -> dict[str, str]:
    """Remind which sent applications are due for a follow-up."""
    if not cfg.notifications.enabled or not due:
        return {}
    lines = [f"• {a['company']} — {a['position']} (envoyée le {str(a['applied_at'])[:10]})"
             for a in due[: cfg.notifications.max_items]]
    return send(f"The Jobfather : {len(due)} candidature(s) à relancer", "\n".join(lines))
