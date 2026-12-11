"""Shared helpers for The Jobfather web UI pages.

Streamlit runs the entrypoint (``ui.py``) and every page in ``app_pages/`` as a
standalone script, so whatever they share lives here and is imported absolutely
(``from jobfather.ui_common import ...``).

The look follows the Kapsys design system (Plus Jakarta Sans, gold accents,
warm neutrals): landing-style blocks the native widgets can't draw (hero, logo
marquee, stats band, feature cards, process band) are rendered as HTML with the
Kapsys sizes and animations; inputs, buttons and tables stay native Streamlit.
"""

from __future__ import annotations

import importlib
import math
import os
import re
from html import escape
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st

from jobfather.config import Config
from jobfather.dedup import JobStore
from jobfather.models import Job
from jobfather.scrape_runner import ScrapeManager

CONFIG_PATH = os.environ.get("JOBFATHER_CONFIG", "config.yaml")
ASSETS = Path(__file__).parent / "assets"

# DB status -> French label, in the order filters and badges list them.
STATUS_LABELS = {
    "new": "Nouvelle",
    "scored": "Retenue",
    "prepared": "Préparée",
    "applied": "Candidatée",
    "interview": "Entretien",
    "offer": "Offre reçue",
    "declined": "Refusée",
    "skipped": "Ignorée",
    "rejected": "Rejetée",
    "expired": "Expirée",
    "error": "Erreur",
}
STATUS_COLORS = ["#6b8fb5", "#b8963e", "#7a9a6b", "#2e8b57", "#8a7fb0", "#1f9d55",
                 "#a5655a", "#9a9890", "#b0aca2", "#c9c4b8", "#c0504d"]
SENT_STATUSES = ("applied", "interview", "offer", "declined")

# Lucide icon bodies (ISC license), drawn as stroke SVGs by `icon()`.
_ICONS = {
    "arrow-right": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
    "shield-check": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 '
                    '1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 '
                    '1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 '
             '0-20"/><path d="M2 12h20"/>',
    "building": '<path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M6 12H4a2 2 0 0 0-2 '
                '2v6a2 2 0 0 0 2 2h2"/><path d="M18 9h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2"/>'
                '<path d="M10 6h4"/><path d="M10 10h4"/><path d="M10 14h4"/><path d="M10 18h4"/>',
    "trees": '<path d="M10 10v.2A3 3 0 0 1 8.9 16H5a3 3 0 0 1-1-5.8V10a3 3 0 0 1 6 0Z"/>'
             '<path d="M7 16v6"/><path d="M13 19v3"/><path d="M12 19h8.3a1 1 0 0 0 .7-1.7L18 '
             '14h.3a1 1 0 0 0 .7-1.7L16 9h.2a1 1 0 0 0 .8-1.7L13 3l-1.4 1.5"/>',
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "sparkles": '<path d="M9.94 15.5A2 2 0 0 0 8.5 14.06l-6.14-1.58a.5.5 0 0 1 0-.96L8.5 9.94A2 2 0 '
                '0 0 9.94 8.5l1.58-6.14a.5.5 0 0 1 .96 0L14.06 8.5A2 2 0 0 0 15.5 9.94l6.14 '
                '1.58a.5.5 0 0 1 0 .96L15.5 14.06a2 2 0 0 0-1.44 1.44l-1.58 6.14a.5.5 0 0 1-.96 0z"/>',
    "file-text": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 '
                 '2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    "send": '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
    "lock": '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 '
            '10 0v4"/>',
}


def icon(name: str) -> str:
    """Decorative icon. st.html strips inline <svg>, so icons are CSS masks painted
    in currentColor; size them with the ``--s`` custom property in CSS."""
    return f'<span class="jf-i jf-i-{name}" aria-hidden="true"></span>'


def _icon_css() -> str:
    rules = []
    for name, body in _ICONS.items():
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               'stroke="black" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
               f"{body}</svg>")
        uri = "data:image/svg+xml," + quote(svg)
        rules.append(f'.jf-i-{name}{{-webkit-mask-image:url("{uri}");mask-image:url("{uri}")}}')
    return ("<style>.jf-i{display:inline-block;flex-shrink:0;width:var(--s,22px);"
            "height:var(--s,22px);background:currentColor;-webkit-mask:no-repeat center/contain;"
            f"mask:no-repeat center/contain}}{''.join(rules)}</style>")


# Kapsys neutrals per appearance; gold accents are shared.
_THEME_VARS = {
    "light": {
        "ink": "#1a1a2e", "ink2": "#504e49", "muted": "#6b6862", "soft": "#918e86",
        "card": "#ffffff", "cream": "#f8f7f4", "line": "#eae9e4", "line2": "#d8d6cf",
        "dark": "#141318", "glass": "rgba(255,255,255,.95)",
        "shadow-md": "0 4px 16px rgba(26,26,46,.06)", "shadow-xl": "0 24px 60px rgba(26,26,46,.12)",
    },
    "dark": {
        "ink": "#ecebe6", "ink2": "#c9c6bf", "muted": "#a8a59d", "soft": "#85827b",
        "card": "#1c1b24", "cream": "#17161d", "line": "#2a2933", "line2": "#3a3944",
        "dark": "#0c0b10", "glass": "rgba(28,27,36,.92)",
        "shadow-md": "0 4px 16px rgba(0,0,0,.35)", "shadow-xl": "0 24px 60px rgba(0,0,0,.5)",
    },
}

_CSS = """
<style>
  :root {
    --jf-gold: #b8963e; --jf-gold-light: #c9a84f; --jf-gold-bg: rgba(184,150,62,.08);
    --jf-gold-border: rgba(184,150,62,.28); --jf-ease: cubic-bezier(.4,0,.2,1);
  }
  html, body { -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; }
  header[data-testid="stHeader"] { background: transparent; }

  /* ---- motion (Kapsys) ---- */
  @keyframes jfFadeUp { from { opacity: 0; transform: translateY(20px); } to { opacity: 1; transform: none; } }
  @keyframes jfMarquee { to { transform: translateX(-50%); } }
  @keyframes jfFloat { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-8px); } }
  @keyframes jfPulse {
    0% { transform: scale(.95); box-shadow: 0 0 0 0 rgba(16,185,129,.7); }
    70% { transform: scale(1); box-shadow: 0 0 0 8px rgba(16,185,129,0); }
    100% { transform: scale(.95); box-shadow: 0 0 0 0 rgba(16,185,129,0); }
  }
  /* "backwards" so hover transforms still work once the entrance is over */
  .jf-anim { animation: jfFadeUp .6s ease backwards; animation-delay: var(--d, 0s); }

  /* ---- overline / section headers ---- */
  .jf-overline {
    font-size: .8rem; font-weight: 700; letter-spacing: .15em; text-transform: uppercase;
    color: var(--jf-gold); margin-bottom: .75rem;
  }
  .jf-overline.small { font-size: .74rem; margin-bottom: .25rem; }
  .jf-section { text-align: center; max-width: 760px; margin: 3.5rem auto 2.25rem; }
  .jf-section.left { text-align: left; max-width: none; margin: 2.5rem 0 1.25rem; }
  .jf-section h2, .jf-page h1 {
    font-weight: 800; letter-spacing: -.02em; line-height: 1.15; margin: 0 0 1rem; padding: 0;
    color: var(--jf-ink);
  }
  .jf-section h2 { font-size: clamp(2rem, 3.5vw, 2.8rem); }
  .jf-section.left h2 { font-size: clamp(1.5rem, 2.4vw, 1.9rem); margin-bottom: .5rem; }
  .jf-section h2 .gold, .jf-page h1 .gold { color: var(--jf-gold); }
  .jf-section-desc { font-size: 1.1rem; line-height: 1.6; color: var(--jf-muted); max-width: 600px; margin: 0 auto; }
  .jf-section.left .jf-section-desc { margin: 0; font-size: 1rem; }

  /* ---- page header (app pages) ---- */
  .jf-page { margin: .5rem 0 2rem; }
  .jf-page h1 { font-size: clamp(2.2rem, 3.6vw, 2.8rem); margin-bottom: .75rem; }
  .jf-page p { font-size: 1.1rem; line-height: 1.7; color: var(--jf-muted); max-width: 720px; margin: 0; }

  /* ---- hero ---- */
  .jf-hero { padding: 1.5rem 0 .25rem; }
  .jf-hero .jf-overline { letter-spacing: .18em; margin-bottom: 1rem; }
  .jf-hero h1 {
    font-size: clamp(2.4rem, 3.6vw, 3.6rem); font-weight: 800; line-height: 1.12;
    letter-spacing: -.03em; margin: 0 0 1.5rem; padding: 0; color: var(--jf-ink);
  }
  .jf-hero h1 .gold { color: var(--jf-gold); }
  .jf-hero-desc { font-size: 1.15rem; line-height: 1.7; color: var(--jf-muted); max-width: 650px; margin: 0 0 1.75rem; }
  .jf-tags { display: flex; flex-wrap: wrap; gap: .6rem; margin-bottom: .75rem; }
  .jf-tag {
    background: var(--jf-cream); border: 1px solid var(--jf-line2); border-radius: 20px;
    padding: .4rem .85rem; font-size: .85rem; font-weight: 600; color: var(--jf-ink2);
    transition: all .25s var(--jf-ease);
  }
  .jf-tag:hover { border-color: var(--jf-gold); color: var(--jf-gold); background: var(--jf-gold-bg); }
  .jf-trust { display: flex; align-items: center; gap: 1rem; flex-wrap: wrap; font-size: .88rem; color: var(--jf-ink2); }
  .jf-trust-item { display: flex; align-items: center; gap: .4rem; }
  .jf-trust .stars { color: #f59e0b; letter-spacing: 1.5px; }
  .jf-trust .sep { color: var(--jf-soft); }
  .jf-trust .jf-i { color: var(--jf-gold); --s: 16px; }
  .jf-how-visual .jf-i { --s: 56px; }

  /* hero visual: floating stack of top offers + live badge */
  .jf-visual { position: relative; padding: 1.5rem .75rem 3.25rem; }
  .jf-stack { position: relative; animation: jfFloat 6s ease-in-out infinite; }
  .jf-stack .ghost {
    position: absolute; inset: 14px -10px -14px 10px; background: var(--jf-card);
    border: 1px solid var(--jf-line); border-radius: 20px; transform: rotate(3deg); opacity: .7;
  }
  .jf-stack .ghost.far { inset: 28px -20px -28px 20px; transform: rotate(6deg); opacity: .4; }
  .jf-board {
    position: relative; background: var(--jf-card); border: 1px solid var(--jf-line);
    border-radius: 20px; box-shadow: var(--jf-shadow-xl); padding: 1.4rem 1.5rem .6rem;
  }
  .jf-board-head {
    display: flex; justify-content: space-between; align-items: center; margin-bottom: .4rem;
    font-size: .74rem; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: var(--jf-soft);
  }
  .jf-offer { display: flex; align-items: center; gap: .9rem; padding: .85rem 0; border-top: 1px solid var(--jf-line); }
  .jf-board-head + .jf-offer { border-top: none; }
  .jf-offer-logo {
    width: 40px; height: 40px; border-radius: 12px; flex-shrink: 0; display: flex; align-items: center;
    justify-content: center; font-weight: 800; font-size: .85rem; color: var(--jf-gold);
    background: var(--jf-gold-bg); border: 1px solid var(--jf-gold-border);
  }
  .jf-offer-main { flex: 1; min-width: 0; }
  .jf-offer-title, .jf-offer-sub { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .jf-offer-title { font-weight: 700; font-size: .95rem; color: var(--jf-ink); }
  .jf-offer-sub { font-size: .8rem; color: var(--jf-muted); }
  .jf-score {
    font-weight: 800; font-size: .82rem; color: var(--jf-gold); background: var(--jf-gold-bg);
    border: 1px solid var(--jf-gold-border); border-radius: 20px; padding: .2rem .6rem; flex-shrink: 0;
  }
  .jf-badge-float {
    position: absolute; left: 0; bottom: .25rem; display: flex; align-items: center; gap: .75rem;
    background: var(--jf-glass); backdrop-filter: blur(10px); border: 1px solid var(--jf-line2);
    border-radius: 12px; padding: .75rem 1.1rem; box-shadow: 0 10px 30px rgba(0,0,0,.08);
  }
  .jf-badge-float strong { display: block; font-size: .9rem; color: var(--jf-ink); }
  .jf-badge-float span { font-size: .78rem; color: var(--jf-muted); }
  .jf-pulse { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; background: #10b981; animation: jfPulse 2s infinite; }
  .jf-pulse.idle { background: var(--jf-gold); animation: none; }

  /* ---- logo marquee ---- */
  .jf-logos {
    padding: 2.25rem 0; margin: 1.75rem 0 .5rem; background: var(--jf-cream); overflow: hidden;
    border: 1px solid var(--jf-line); border-radius: 20px;
  }
  .jf-logos p {
    text-align: center; font-size: .75rem; text-transform: uppercase; letter-spacing: .18em;
    font-weight: 700; color: var(--jf-soft); margin: 0 0 1.25rem;
  }
  .jf-marquee {
    mask-image: linear-gradient(to right, transparent 0%, #000 10%, #000 90%, transparent 100%);
    -webkit-mask-image: linear-gradient(to right, transparent 0%, #000 10%, #000 90%, transparent 100%);
  }
  .jf-marquee-track { display: flex; gap: 4rem; width: max-content; animation: jfMarquee 45s linear infinite; }
  .jf-marquee:hover .jf-marquee-track { animation-play-state: paused; }
  .jf-marquee-item {
    font-weight: 700; font-size: 1.25rem; letter-spacing: -.02em; color: var(--jf-ink2);
    opacity: .8; white-space: nowrap; transition: all .25s var(--jf-ease);
  }
  .jf-marquee-item:hover { opacity: 1; color: var(--jf-gold); }

  /* ---- stats band ---- */
  .jf-stats {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 2rem; text-align: center;
    padding: 2.75rem 1.5rem; margin: 1.25rem 0; background: var(--jf-cream);
    border: 1px solid var(--jf-line); border-radius: 20px;
  }
  .jf-stat-value { font-size: 2.5rem; font-weight: 800; color: var(--jf-gold); letter-spacing: -.02em; line-height: 1.2; margin-bottom: .4rem; }
  .jf-stat-label { font-size: .9rem; font-weight: 500; color: var(--jf-muted); }

  /* ---- feature cards ---- */
  .jf-features { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1.75rem; margin-bottom: 1rem; }
  .jf-feature {
    padding: 1.75rem 2rem; border-radius: 20px; border: 1px solid var(--jf-line);
    background: var(--jf-card); transition: all .25s var(--jf-ease);
  }
  .jf-feature:hover { border-color: var(--jf-gold-border); box-shadow: var(--jf-shadow-md); transform: translateY(-3px); }
  .jf-feature.off { opacity: .55; }
  .jf-feature-head { display: flex; align-items: center; gap: .85rem; margin-bottom: .75rem; }
  .jf-feature-icon { color: var(--jf-gold); width: 42px; height: 42px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
  .jf-feature h3 { font-size: 1.2rem; font-weight: 700; margin: 0; padding: 0; color: var(--jf-ink); }
  .jf-feature p { color: var(--jf-muted); font-size: .95rem; line-height: 1.6; margin: 0; }

  /* ---- "how it works" dark band ---- */
  .jf-how {
    background: var(--jf-dark); color: #fff; border: 1px solid var(--jf-line); border-radius: 28px;
    padding: 4.5rem 2.5rem 4rem; margin: 3.5rem 0 1.5rem;
  }
  .jf-how .jf-section { margin-top: 0; margin-bottom: 3.5rem; }
  .jf-how .jf-section h2 { color: #fff; }
  .jf-how .jf-section-desc { color: #918e86; }
  .jf-how-wrap { position: relative; }
  .jf-how-line, .jf-how-fill {
    position: absolute; top: calc(150px + 1.5rem + 22px); left: 16.66%; height: 4px;
    transform: translateY(-50%); border-radius: 2px; z-index: 0;
  }
  .jf-how-line { width: 66.66%; background: rgba(255,255,255,.1); }
  .jf-how-fill { width: 66.66%; background: var(--jf-gold); box-shadow: 0 0 10px rgba(212,175,55,.5); }
  .jf-how-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 3rem; position: relative; z-index: 1; }
  .jf-how-step { display: flex; flex-direction: column; align-items: center; gap: 1.5rem; text-align: center; }
  .jf-how-visual {
    width: 100%; height: 150px; display: flex; align-items: center; justify-content: center;
    color: var(--jf-gold); background: rgba(255,255,255,.03); border: 1px solid rgba(255,255,255,.06);
    border-radius: 28px; transition: all .25s var(--jf-ease);
  }
  .jf-how-visual:hover { background: rgba(255,255,255,.06); border-color: rgba(255,255,255,.12); transform: translateY(-4px); }
  /* default = final state (used when scroll-driven animations aren't supported) */
  .jf-how-num {
    width: 44px; height: 44px; border-radius: 50%; flex-shrink: 0; display: flex; align-items: center;
    justify-content: center; font-weight: 900; font-size: 1.15rem; border: 3px solid var(--jf-gold);
    background: var(--jf-gold); color: #141318; box-shadow: 0 4px 15px rgba(212,175,55,.4); transform: scale(1.1);
  }
  .jf-how-step h4 { font-size: 1.5rem; font-weight: 800; margin: 0 0 .75rem; padding: 0; color: #fff; }
  .jf-how-step p { color: #b8b5ad; font-size: 1.05rem; line-height: 1.6; font-weight: 500; margin: 0; }
  @keyframes jfFill { from { width: 0; } to { width: 66.66%; } }
  @keyframes jfNum {
    from { background: #141318; color: var(--jf-gold); box-shadow: none; transform: none; }
    to { background: var(--jf-gold); color: #141318; box-shadow: 0 4px 15px rgba(212,175,55,.4); transform: scale(1.1); }
  }
  @supports (animation-timeline: view()) {
    /* finishes by the time the line reaches 60% of the viewport height, so even a
       tall screen at the bottom of the page sees it complete */
    .jf-how-fill { animation: jfFill linear both; animation-timeline: view(); animation-range: entry 100% cover 40%; }
    .jf-how-num { animation: jfNum linear both; animation-timeline: view(); }
    .jf-how-step:nth-child(1) .jf-how-num { animation-range: cover 8% cover 12%; }
    .jf-how-step:nth-child(2) .jf-how-num { animation-range: cover 22% cover 26%; }
    .jf-how-step:nth-child(3) .jf-how-num { animation-range: cover 36% cover 40%; }
  }

  /* ---- dark CTA (a keyed st.container, so it can hold a real button) ---- */
  .st-key-jf-cta {
    position: relative; overflow: hidden; text-align: center; color: #fff;
    background: linear-gradient(to bottom, var(--jf-dark) 0%, #16161a 100%);
    border: 1px solid var(--jf-line); border-radius: 28px; padding: 4.5rem 2rem; margin-top: 1.5rem;
  }
  .st-key-jf-cta::before {
    content: ''; position: absolute; top: 0; left: 50%; transform: translateX(-50%);
    width: min(800px, 90%); height: 1px;
    background: linear-gradient(90deg, transparent, rgba(212,175,55,.4), transparent);
  }
  .st-key-jf-cta::after {
    content: ''; position: absolute; bottom: 0; left: 50%; transform: translate(-50%, 50%);
    width: 600px; height: 600px; border-radius: 50%; pointer-events: none;
    background: radial-gradient(circle, rgba(212,175,55,.08) 0%, transparent 70%);
  }
  .st-key-jf-cta > * { position: relative; z-index: 1; }
  .jf-cta h2 { color: #fff; font-size: clamp(2rem, 3.5vw, 3rem); font-weight: 800; letter-spacing: -.02em; margin: 0 0 1rem; padding: 0; }
  .jf-cta p { color: #918e86; font-size: 1.1rem; max-width: 550px; margin: 0 auto .75rem; }

  /* ---- native widgets, keyed ---- */
  [class*="st-key-jf-btn"] button { transition: all .25s var(--jf-ease); }
  [class*="st-key-jf-btn"] button:hover { transform: translateY(-1px); }
  [class*="st-key-jf-btn-"] button { box-shadow: 0 2px 8px rgba(184,150,62,.25); }
  [class*="st-key-jf-btn-"] button:hover { box-shadow: 0 4px 16px rgba(184,150,62,.3); }
  .st-key-jf-btn-hero button, .st-key-jf-btn2-hero button, .st-key-jf-btn-cta button {
    padding: .95rem 2.4rem; min-height: 3.3rem;
  }
  .st-key-jf-btn-hero button p, .st-key-jf-btn2-hero button p, .st-key-jf-btn-cta button p {
    font-size: 1.08rem; font-weight: 600;
  }
  [class*="st-key-jf-card"] { border-radius: 20px !important; transition: box-shadow .25s var(--jf-ease); }
  [class*="st-key-jf-card"]:hover { box-shadow: var(--jf-shadow-md); }

  /* ---- sidebar navigation (Kapsys rail) ---- */
  [data-testid="stSidebarNav"] a {
    padding: .65rem 1rem; border-radius: 8px; border-left: 3px solid transparent;
    transition: all .2s ease;
  }
  [data-testid="stSidebarNav"] a span { font-size: .97rem; font-weight: 500; }
  [data-testid="stSidebarNav"] a[aria-current="page"] { border-left-color: var(--jf-gold); }
  [data-testid="stSidebarNav"] a[aria-current="page"] span { font-weight: 600; }

  /* ---- collapsed sidebar = icon rail (desktop) ----
     Streamlit hides a collapsed sidebar off-screen (data-collapsed="true"); keep a
     narrow rail of page icons instead, so navigation stays one click away. The
     header's logo mark (44px, centred: (72 - 44) / 2) tops the rail and the expand button sits at its foot
     (both header elements only exist while the sidebar is collapsed). */
  @media (min-width: 768px) {
    section[data-testid="stSidebar"][data-collapsed="true"] {
      width: 4.5rem !important; min-width: 4.5rem !important; max-width: 4.5rem !important;
      transform: none !important; visibility: visible !important; overflow: hidden;
      z-index: 999980;               /* under the header, whose monogram overlays the rail */
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarHeader"] {
      visibility: hidden;            /* keeps its height: icons start below the monogram */
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarUserContent"],
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavSeparator"],
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarResizeHandle"] {
      display: none !important;
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavLink"] span[label] {
      /* page names hidden visually only: screen readers still announce them */
      position: absolute !important; width: 1px; height: 1px; overflow: hidden;
      clip-path: inset(50%); white-space: nowrap;
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarContent"] {
      padding-left: 0 !important; padding-right: 0 !important;
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNav"],
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavItems"] {
      width: 100%; padding: 0 !important;
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavLink"] {
      width: 2.75rem; height: 2.75rem; margin: .25rem auto; padding: 0;
      justify-content: center; align-items: center; border-left: 0; border-radius: 12px;
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavLink"]:hover,
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavLink"][aria-current="page"] {
      background: var(--jf-gold-bg);
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavLink"][aria-current="page"] {
      box-shadow: inset 0 0 0 1px var(--jf-gold-border);
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stSidebarNavLink"][aria-current="page"] [data-testid="stIconMaterial"] {
      color: var(--jf-gold) !important;
    }
    section[data-testid="stSidebar"][data-collapsed="true"] [data-testid="stIconMaterial"] {
      font-size: 1.3rem; margin: 0;
    }
    [data-testid="stHeaderLogoContainer"] { position: fixed; top: 8px; left: 14px; margin: 0; }
    [data-testid="stExpandSidebarButton"] { position: fixed; bottom: 1.25rem; left: 22px; margin: 0; }
  }

  /* ---- responsive & reduced motion ---- */
  @media (max-width: 1024px) {
    .jf-features { grid-template-columns: 1fr 1fr; }
    .jf-stats { grid-template-columns: repeat(2, 1fr); }
    .jf-how-grid { grid-template-columns: 1fr; }
    .jf-how-line, .jf-how-fill { display: none; }
  }
  @media (max-width: 640px) {
    .jf-features, .jf-stats { grid-template-columns: 1fr; }
    .jf-hero h1 { font-size: 2.2rem; }
  }
  @media (prefers-reduced-motion: reduce) {
    .jf-anim, .jf-stack, .jf-marquee-track, .jf-pulse, .jf-how-fill, .jf-how-num { animation: none !important; }
  }
</style>
"""


def inject_css() -> None:
    mode = "dark" if st.context.theme.type == "dark" else "light"
    tokens = ";".join(f"--jf-{k}:{v}" for k, v in _THEME_VARS[mode].items())
    st.html(f"<style>:root{{{tokens}}}</style>{_CSS}{_icon_css()}")


# Cached resources are keyed on the identity of their *current* class: when the
# code changes while the server runs, Streamlit re-imports the module, the class
# object changes, and a fresh instance is built instead of serving one of the old
# class (missing new attributes and still running the old code).
def _current_class(module: str, name: str) -> type:
    return getattr(importlib.import_module(module), name)


@st.cache_resource
def _cached_store(db_path: str, impl: int) -> JobStore:
    return _current_class("jobfather.dedup", "JobStore")(db_path)


@st.cache_resource
def _cached_manager(impl: int) -> ScrapeManager:
    return _current_class("jobfather.scrape_runner", "ScrapeManager")()


def get_store(db_path: str) -> JobStore:
    return _cached_store(db_path, id(_current_class("jobfather.dedup", "JobStore")))


def get_scrape_manager() -> ScrapeManager:
    """One background scraper per server, so a run survives page changes."""
    return _cached_manager(id(_current_class("jobfather.scrape_runner", "ScrapeManager")))


def load_config() -> Config:
    """Load config.yaml, or stop the page with a visible error."""
    try:
        return Config.load(CONFIG_PATH)
    except FileNotFoundError as exc:
        st.error(str(exc), title="Configuration introuvable", icon=":material/error:")
        st.stop()


# ---- Kapsys blocks ----------------------------------------------------------
def kicker(text: str) -> None:
    """Small gold uppercase label (Kapsys overline)."""
    st.html(f'<div class="jf-overline small">{escape(text)}</div>')


def section(overline: str, title_html: str, desc: str | None = None, *, left: bool = False) -> None:
    """Section header: overline + big title (+ description). Centered like Kapsys."""
    desc_html = f'<p class="jf-section-desc">{escape(desc)}</p>' if desc else ""
    st.html(
        f'<div class="jf-section{" left" if left else ""} jf-anim">'
        f'<div class="jf-overline">{escape(overline)}</div>'
        f"<h2>{title_html}</h2>{desc_html}</div>"
    )


def page_header(overline: str, title_html: str, desc: str | None = None) -> None:
    """Top of an app page: overline + page title (the page's only h1)."""
    desc_html = f"<p>{escape(desc)}</p>" if desc else ""
    st.html(
        '<div class="jf-page">'
        f'<div class="jf-overline jf-anim">{escape(overline)}</div>'
        f'<h1 class="jf-anim" style="--d:.06s">{title_html}</h1>'
        f'<div class="jf-anim" style="--d:.12s">{desc_html}</div></div>'
    )


def hero_text(overline: str, title_html: str, desc: str, tags: list[str]) -> None:
    tags_html = "".join(f'<span class="jf-tag">{escape(t)}</span>' for t in tags)
    st.html(
        '<div class="jf-hero">'
        f'<div class="jf-overline jf-anim">{escape(overline)}</div>'
        f'<h1 class="jf-anim" style="--d:.08s">{title_html}</h1>'
        f'<p class="jf-hero-desc jf-anim" style="--d:.16s">{escape(desc)}</p>'
        f'<div class="jf-tags jf-anim" style="--d:.24s">{tags_html}</div></div>'
    )


def trust_row(items: list[tuple[str, str]]) -> None:
    """Kapsys hero trust line: (icon-or-'stars', text) items separated by dots."""
    parts = []
    for ic, text in items:
        lead = '<span class="stars">★★★★★</span>' if ic == "stars" else icon(ic)
        parts.append(f'<div class="jf-trust-item">{lead}<span>{text}</span></div>')
    st.html(f'<div class="jf-trust jf-anim" style="--d:.4s">{"<span class=sep>•</span>".join(parts)}</div>')


def hero_visual(offers: list[dict], badge_title: str, badge_sub: str, live: bool) -> None:
    """Floating stack of the best offers + a live status badge (Kapsys hero visual)."""
    rows = []
    for o in offers:
        words = re.findall(r"\w+", str(o["company"]))
        initials = "".join(w[0] for w in words[:2]).upper() or "?"
        score = "" if o.get("score") is None else f'<span class="jf-score">{int(o["score"])}</span>'
        rows.append(
            '<div class="jf-offer">'
            f'<div class="jf-offer-logo">{escape(initials)}</div>'
            '<div class="jf-offer-main">'
            f'<div class="jf-offer-title">{escape(str(o["title"]))}</div>'
            f'<div class="jf-offer-sub">{escape(str(o["company"]))} · {escape(str(o.get("location") or ""))}</div>'
            f"</div>{score}</div>"
        )
    if not rows:
        rows.append('<div class="jf-offer"><div class="jf-offer-main">'
                    '<div class="jf-offer-sub">Lance un premier scraping pour voir tes meilleures '
                    "offres ici.</div></div></div>")
    st.html(
        '<div class="jf-visual jf-anim" style="--d:.2s">'
        '<div class="jf-stack"><div class="ghost far"></div><div class="ghost"></div>'
        '<div class="jf-board"><div class="jf-board-head"><span>Meilleures offres</span>'
        f"<span>Score IA</span></div>{''.join(rows)}</div></div>"
        '<div class="jf-badge-float">'
        f'<div class="jf-pulse{"" if live else " idle"}"></div>'
        f"<div><strong>{escape(badge_title)}</strong><span>{escape(badge_sub)}</span></div>"
        "</div></div>"
    )


def marquee(label: str, names: list[str]) -> None:
    items = "".join(f'<span class="jf-marquee-item">{escape(n)}</span>' for n in names * 2)
    st.html(f'<div class="jf-logos jf-anim"><p>{escape(label)}</p>'
            f'<div class="jf-marquee"><div class="jf-marquee-track">{items}</div></div></div>')


def stats_band(items: list[tuple[str, str]]) -> None:
    cells = "".join(
        f'<div class="jf-anim" style="--d:{i * .08:.2f}s"><div class="jf-stat-value">{escape(v)}</div>'
        f'<div class="jf-stat-label">{escape(label)}</div></div>'
        for i, (v, label) in enumerate(items)
    )
    st.html(f'<div class="jf-stats">{cells}</div>')


def feature_cards(cards: list[tuple[str, str, str, bool]]) -> None:
    """Kapsys feature grid: (icon, title, text, enabled) cards with hover lift."""
    html_cards = "".join(
        f'<div class="jf-feature jf-anim{"" if on else " off"}" style="--d:{i * .08:.2f}s">'
        f'<div class="jf-feature-head"><div class="jf-feature-icon">{icon(ic)}</div>'
        f"<h3>{escape(title)}</h3></div><p>{escape(text)}</p></div>"
        for i, (ic, title, text, on) in enumerate(cards)
    )
    st.html(f'<div class="jf-features">{html_cards}</div>')


def process_band(overline: str, title_html: str, desc: str,
                 steps: list[tuple[str, str, str]]) -> None:
    """Dark "how it works" band: 3 numbered steps joined by a scroll-filled line."""
    html_steps = "".join(
        '<div class="jf-how-step">'
        f'<div class="jf-how-visual">{icon(ic)}</div>'
        f'<div class="jf-how-num">{n}</div>'
        f"<div><h4>{escape(title)}</h4><p>{escape(text)}</p></div></div>"
        for n, (ic, title, text) in enumerate(steps, 1)
    )
    st.html(
        '<div class="jf-how">'
        f'<div class="jf-section"><div class="jf-overline">{escape(overline)}</div>'
        f'<h2>{title_html}</h2><p class="jf-section-desc">{escape(desc)}</p></div>'
        '<div class="jf-how-wrap"><div class="jf-how-line"></div><div class="jf-how-fill"></div>'
        f'<div class="jf-how-grid">{html_steps}</div></div></div>'
    )


def cta_copy(overline: str, title: str, desc: str) -> None:
    """Text of the dark CTA; call inside ``st.container(key="jf-cta")``."""
    st.html(f'<div class="jf-cta"><div class="jf-overline">{escape(overline)}</div>'
            f"<h2>{escape(title)}</h2><p>{escape(desc)}</p></div>")


# ---- data helpers -----------------------------------------------------------
def offers_dataframe(store: JobStore) -> pd.DataFrame:
    return pd.DataFrame(store.list_seen())


def clean(value):
    """pandas turns SQL NULLs into NaN; map them back to None."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return value


def job_from_row(row: dict, default_language: str) -> Job:
    """Rebuild a ``Job`` from a ``seen_jobs`` row (same dedup hash as the stored one)."""
    lang = clean(row.get("language"))
    ext = clean(row.get("external_id"))
    return Job(
        platform=str(clean(row.get("platform")) or "direct"),
        title=str(clean(row.get("title")) or ""),
        company=str(clean(row.get("company")) or ""),
        url=str(clean(row.get("url")) or ""),
        description=str(clean(row.get("description")) or ""),
        location=clean(row.get("location")),
        external_id=None if ext is None else str(ext),
        language=lang if lang in ("fr", "en") else default_language,
    )


def score_of(row: dict) -> int | None:
    s = clean(row.get("score"))
    return None if s is None else int(s)


def track(cfg: Config, job: Job, score: int | None, cv_path: str | None, status: str) -> None:
    """Log an outcome to SQLite (+ Google Sheets when enabled), like the CLI does."""
    from jobfather.cli import _track

    _track(cfg, job, score, cv_path, status)


def refresh_row(cfg: Config, store: JobStore, row: dict) -> tuple[dict, bool | None]:
    """Fetch this offer's description and liveness now; returns (fresh row, open?)."""
    from jobfather.enrich import apply_refresh, refresh_offers

    res = refresh_offers([row], cfg).get(row["job_hash"])
    if res is None:
        return row, None
    apply_refresh(store, {row["job_hash"]: res})
    return store.get_job(row["job_hash"]) or row, res.open


def prepare_offer(cfg: Config, store: JobStore, row: dict) -> None:
    """Tailor a CV + cover letter for a stored offer. Results live in session state
    (see ``render_prepared``) so previews and letter edits survive reruns."""
    from datetime import date

    from jobfather.cover_letter import generate_cover_message
    from jobfather.cv import generate_cv
    from jobfather.cv.generate import _slug, friendly_llm_error

    job_hash = row["job_hash"]
    if len(str(clean(row.get("description")) or "")) < 120:
        with st.spinner("Récupération de la description de l'offre…"):
            row, is_open = refresh_row(cfg, store, row)
        if is_open is False:
            st.error("Cette offre n'est plus en ligne : elle a été marquée « Expirée ».",
                     title="Offre close", icon=":material/event_busy:")
            return
    job = job_from_row(row, cfg.default_language)
    score = score_of(row)
    if len(job.description) < 120:
        st.warning("Description introuvable : le CV sera moins ciblé.", icon=":material/warning:")

    with st.spinner("Génération du CV (tectonic)…"):
        res = generate_cv(job, cfg)
    if not res.ok or res.pdf_path is None:
        st.error(res.message, title="CV non généré", icon=":material/error:")
        track(cfg, job, score, None, "Erreur")
        return
    with st.spinner("Rédaction de la lettre…"):
        try:
            cover = generate_cover_message(job, cfg)
        except Exception as exc:
            cover = ""
            st.warning(f"Lettre non générée : {friendly_llm_error(exc)}", icon=":material/warning:")
    cover_path = Path(cfg.cv.output_dir) / f"cover_{_slug(job.company)}_{date.today().isoformat()}.txt"
    if cover:
        cover_path.write_text(cover, encoding="utf-8")
    st.session_state.setdefault("prepared", {})[job_hash] = {
        "pdf": str(Path(res.pdf_path).resolve()), "pages": res.pages,
        "cover": cover, "cover_path": str(cover_path),
    }
    st.session_state.pop(f"cover_{job_hash}", None)  # a new draft replaces old edits
    track(cfg, job, score, str(res.pdf_path), "Préparée")


def prepared_for(row: dict) -> dict | None:
    return st.session_state.get("prepared", {}).get(row["job_hash"])


def _fill_in_browser(cfg: Config, job: Job, cv_pdf: str, cover: str):
    """Open the offer's form in the user's Chrome, fill it, leave the tab open."""
    from jobfather.apply import form_for
    from jobfather.apply.filler import Candidate, browser_page, fill_form
    from jobfather.profiles import load_profile

    form = form_for(job, cfg)
    if form is None:
        raise ValueError("unsupported form")
    cand = Candidate.from_profile(load_profile(job.language or cfg.default_language))
    with browser_page(cfg, keep_open=True) as page:
        page.bring_to_front()
        page.goto(form[1], wait_until="domcontentloaded", timeout=45000)
        return fill_form(page, form[0], cand, cv_pdf, cover)


def render_apply_actions(cfg: Config, row: dict, cv_pdf: str, cover: str) -> None:
    """Pre-fill the application form (Greenhouse/Lever/Ashby) and log the sending."""
    from concurrent.futures import ThreadPoolExecutor

    from jobfather.apply import form_for
    from jobfather.apply.filler import cdp_available

    job = job_from_row(row, cfg.default_language)
    job_hash = row["job_hash"]
    form = form_for(job, cfg)
    with st.container(horizontal=True):
        if form and st.button("Pré-remplir le formulaire", type="primary",
                              key=f"jf-btn-fill-{job_hash}", icon=":material/edit_note:"):
            if not cdp_available(cfg):
                st.session_state[f"fill_{job_hash}"] = "no-cdp"
            else:
                # Playwright's sync API needs a thread without an event loop.
                with (st.spinner(f"Remplissage du formulaire {form[0]} dans ton Chrome…"),
                      ThreadPoolExecutor(1) as pool):
                    try:
                        st.session_state[f"fill_{job_hash}"] = pool.submit(
                            _fill_in_browser, cfg, job, cv_pdf, cover).result(timeout=180)
                    except Exception as exc:
                        st.session_state[f"fill_{job_hash}"] = f"{type(exc).__name__}: {exc}"
        if st.button("J'ai envoyé ma candidature", key=f"sent-{job_hash}", icon=":material/send:"):
            track(cfg, job, score_of(row), cv_pdf, "Envoyée")
            st.toast("Candidature enregistrée — relance prévue dans "
                     f"{cfg.notifications.follow_up_days} jours.", icon=":material/check:")

    outcome = st.session_state.get(f"fill_{job_hash}")
    if not form:
        st.caption("Formulaire non pris en charge (LinkedIn, Indeed, site maison) : postule via "
                   "le lien de l'offre, puis clique « J'ai envoyé ma candidature ».")
    elif outcome == "no-cdp":
        st.warning("Lance Chrome avec le port de debug puis réessaie :\n\n"
                   "`google-chrome-stable --remote-debugging-port=9222 "
                   "--user-data-dir=$HOME/.jobfather-chrome`\n\n"
                   "et mets `browser.cdp_url: http://localhost:9222` dans config.yaml.",
                   title="Chrome n'est pas joignable", icon=":material/web:")
    elif isinstance(outcome, str):
        st.error(outcome, title="Remplissage interrompu", icon=":material/error:")
    elif outcome is not None:
        st.success("Rempli : " + (", ".join(outcome.filled) or "rien"),
                   title="Formulaire pré-rempli dans ton Chrome", icon=":material/check_circle:")
        if outcome.missing_required:
            st.warning("À compléter toi-même : " + " · ".join(outcome.missing_required),
                       icon=":material/edit:")
        st.caption("Vérifie l'onglet, réponds aux questions restantes et envoie depuis Chrome.")


def render_prepared(cfg: Config, row: dict) -> None:
    """CV preview + editable cover letter for an offer prepared in this session."""
    data = prepared_for(row)
    if not data:
        return
    pdf = Path(data["pdf"])
    st.success(f"CV prêt ({data['pages']} page) : {pdf.name}", icon=":material/check_circle:")
    cover = st.text_area("Lettre de motivation (modifiable)", value=data["cover"], height=260,
                         key=f"cover_{row['job_hash']}")
    data["cover"] = cover  # the form filler pastes the edited version
    render_apply_actions(cfg, row, str(pdf), cover)
    with st.container(horizontal=True):
        # on_click="ignore": downloading must not rerun and wipe the results.
        st.download_button("CV (PDF)", pdf.read_bytes(), file_name=pdf.name,
                           mime="application/pdf", icon=":material/download:", on_click="ignore")
        st.download_button("Lettre (.txt)", cover, file_name=Path(data["cover_path"]).name,
                           icon=":material/download:", on_click="ignore")
        if st.button("Enregistrer la lettre", icon=":material/save:"):
            Path(data["cover_path"]).write_text(cover, encoding="utf-8")
            st.toast(f"Lettre enregistrée : {data['cover_path']}", icon=":material/check:")
    with st.expander("Aperçu du CV", icon=":material/picture_as_pdf:", expanded=True):
        st.pdf(str(pdf), height=560, alt=f"CV adapté pour {row.get('title')} chez {row.get('company')}")
