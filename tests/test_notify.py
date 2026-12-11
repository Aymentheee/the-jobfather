"""Alerts go to every configured channel, with UTF-8 intact, and only when warranted."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import make_job

from jobfather.notify import notify_followups, notify_offers


@pytest.fixture
def inbox(monkeypatch):
    received: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, json.loads(body)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("NTFY_TOPIC", "jobfather-test")
    monkeypatch.setenv("NTFY_SERVER", base)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", f"{base}/discord")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("TELEGRAM_API", base)
    yield received
    server.shutdown()


def test_top_offers_reach_every_channel(cfg, inbox):
    cfg.notifications.enabled = True
    cfg.notifications.min_score = 70
    kept = [(make_job("Stagiaire Données — Séoul"), 90, ""), (make_job("Data Intern"), 50, "")]
    sent = notify_offers(cfg, kept)

    assert sent == {"ntfy": "ok", "discord": "ok", "telegram": "ok"}
    paths = sorted(p for p, _ in inbox)
    assert paths == ["/", "/bot123:abc/sendMessage", "/discord"]
    ntfy = next(b for p, b in inbox if p == "/")
    assert "Séoul" in ntfy["message"] and "Data Intern" not in ntfy["message"]  # < min_score
    assert ntfy["topic"] == "jobfather-test"


def test_disabled_or_nothing_new_sends_nothing(cfg, inbox):
    assert notify_offers(cfg, [(make_job("Data Intern"), 95, "")]) == {}   # disabled
    cfg.notifications.enabled = True
    assert notify_offers(cfg, [(make_job("Data Intern"), 10, "")]) == {}   # below threshold
    assert notify_followups(cfg, []) == {}
    assert inbox == []


def test_followup_reminder(cfg, inbox):
    cfg.notifications.enabled = True
    due = [{"company": "Grab", "position": "Data Intern", "applied_at": "2026-12-01 10:00:00"}]
    assert notify_followups(cfg, due)["discord"] == "ok"
    discord = next(b for p, b in inbox if p == "/discord")
    assert "Grab" in discord["content"] and "relancer" in discord["content"]
