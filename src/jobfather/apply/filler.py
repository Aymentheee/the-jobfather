"""Deterministic application-form filler for Greenhouse, Lever and Ashby.

These ATS render standard forms, so no LLM is needed: fields are matched by their
label (and the ATS' fixed ids/names), filled from profile_<lang>.yaml, the CV PDF
is uploaded and the cover letter attached or pasted. Custom questions, consents
and captchas are left to the human, and nothing is submitted unless asked.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from ..config import Config

# (candidate field, label regex) — first match wins, so specific rules come first.
_RULES = [
    ("first_name", r"^\s*(legal\s+)?first\s*name|^\s*given\s*name|^\s*pr[ée]nom"),
    ("last_name", r"^\s*(legal\s+)?last\s*name|surname|family\s*name|^\s*nom\s+de\s+famille"),
    ("full_name", r"^\s*(full\s*)?name\s*[*✱]?\s*$|^\s*nom\s+complet|^\s*your\s+name"),
    ("email", r"e-?mail"),
    ("phone", r"phone|mobile|t[ée]l[ée]phone"),
    ("linkedin", r"linked\s*in"),
    ("github", r"github"),
    ("location", r"^\s*(current\s+)?location|^\s*city|^\s*ville"),
]
_SKIP_LABEL = re.compile(r"preferred|middle|company|employer|search|start typing", re.I)
_RESUME = re.compile(r"resume|cv|curriculum", re.I)
_COVER = re.compile(r"cover|motivation|additional information|lettre", re.I)
_SUBMIT = re.compile(r"submit|envoyer|send application|postuler", re.I)

# Tags every visible form control with data-jf-idx and returns what the filler needs.
_SCAN_JS = """() => {
  const out = [];
  document.querySelectorAll('input, textarea, select').forEach((e, i) => {
    if (e.type === 'hidden' || e.disabled) return;
    const style = getComputedStyle(e);
    const visible = e.type === 'file' || (e.offsetParent !== null && style.visibility !== 'hidden');
    if (!visible) return;
    e.setAttribute('data-jf-idx', String(i));
    let label = e.labels && e.labels.length ? e.labels[0].innerText
              : (e.getAttribute('aria-label') || e.placeholder || '');
    if (!label) {
      const box = e.closest('[class*=field], [class*=question], li, fieldset');
      const lab = box && box.querySelector('label, legend');
      label = lab ? lab.innerText : '';
    }
    out.push({idx: String(i), tag: e.tagName.toLowerCase(), type: e.type || '',
              id: e.id || '', name: e.name || '', label: label.trim().slice(0, 120),
              value: e.type === 'file' ? String(e.files.length) : (e.value || ''),
              checked: !!e.checked,
              required: e.required || e.getAttribute('aria-required') === 'true'});
  });
  return out;
}"""


@dataclass
class Candidate:
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    linkedin: str = ""
    github: str = ""
    location: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @classmethod
    def from_profile(cls, profile: dict) -> Candidate:
        info = profile.get("personal_info") or {}
        parts = str(info.get("name") or "").split()
        # "Jane DOE": an all-caps trailing word is the family name; else last word.
        split = next((i for i, w in enumerate(parts) if w.isupper() and len(w) > 1), None)
        if split is None or split == 0:
            split = max(len(parts) - 1, 1)
        return cls(first_name=" ".join(parts[:split]), last_name=" ".join(parts[split:]),
                   email=str(info.get("email") or ""), phone=str(info.get("phone") or ""),
                   linkedin=str(info.get("linkedin") or ""), github=str(info.get("github") or ""),
                   location=str(info.get("location") or ""))


@dataclass
class FillReport:
    ats: str
    url: str
    filled: list[str] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)
    submitted: bool = False


# ---- which form, which URL ----------------------------------------------------
def detect_ats(url: str) -> str | None:
    host = urlparse(url).netloc.lower()
    if "greenhouse.io" in host:
        return "greenhouse"
    if host.endswith("lever.co"):
        return "lever"
    if host.endswith("ashbyhq.com"):
        return "ashby"
    return None


def application_url(url: str, platform: str | None = None, external_id: str | None = None,
                    board_token: str | None = None) -> tuple[str, str] | None:
    """(ats, form URL) for a posting, or None if no supported form is known.
    Greenhouse postings embedded on a company site are opened on the hosted board."""
    ats = detect_ats(url) or (platform if platform in ("greenhouse", "lever", "ashby") else None)
    if ats == "greenhouse":
        if detect_ats(url) != "greenhouse" and board_token and external_id:
            url = f"https://job-boards.greenhouse.io/{board_token}/jobs/{external_id}"
        return (ats, url) if detect_ats(url) == "greenhouse" else None
    if ats == "lever" and detect_ats(url) == "lever":
        return ats, url if url.rstrip("/").endswith("/apply") else url.rstrip("/") + "/apply"
    if ats == "ashby" and detect_ats(url) == "ashby":
        return ats, (url if url.rstrip("/").endswith("/application")
                     else url.rstrip("/") + "/application")
    return None


# ---- filling ----------------------------------------------------------------------
def _match(label: str) -> str | None:
    if _SKIP_LABEL.search(label):
        return None
    for key, pattern in _RULES:
        if re.search(pattern, label, re.I):
            return key
    return None


def fill_form(page, ats: str, cand: Candidate, cv_pdf: str, cover: str = "") -> FillReport:
    """Fill the form already loaded in ``page``. Never submits."""
    report = FillReport(ats=ats, url=page.url)
    page.wait_for_selector("input", timeout=30000)
    if ats == "greenhouse" and not page.locator("#first_name").count():
        apply_btn = page.get_by_role("button", name=re.compile(r"^apply", re.I))
        if apply_btn.count():
            apply_btn.first.click()
            page.wait_for_selector("#first_name", timeout=15000)

    fields = page.evaluate(_SCAN_JS)
    values = {**{k: getattr(cand, k) for k in
                 ("first_name", "last_name", "email", "phone", "linkedin", "github", "location")},
              "full_name": cand.full_name}
    resume_done = cover_done = False
    for f in fields:
        loc = page.locator(f'[data-jf-idx="{f["idx"]}"]')
        hint = f"{f['label']} {f['id']} {f['name']}"
        if f["type"] == "file":
            if not resume_done and _RESUME.search(hint) and not _COVER.search(hint):
                loc.set_input_files(cv_pdf)
                report.filled.append("CV")
                resume_done = True
            elif cover and not cover_done and _COVER.search(hint):
                path = Path(tempfile.gettempdir()) / "cover_letter.txt"
                path.write_text(cover, encoding="utf-8")
                loc.set_input_files(str(path))
                report.filled.append("Lettre (fichier)")
                cover_done = True
            continue
        if f["tag"] == "textarea" and cover and not cover_done and _COVER.search(hint):
            loc.fill(cover)
            report.filled.append("Lettre (texte)")
            cover_done = True
            continue
        if f["tag"] not in ("input",) or f["type"] not in ("text", "email", "tel", "url", ""):
            continue
        key = _match(f["label"]) or {"_systemfield_name": "full_name",
                                     "_systemfield_email": "email"}.get(f["id"])
        if key and values.get(key) and not f["value"]:
            loc.fill(values[key])
            report.filled.append(f["label"].rstrip(" *✱\n") or key)

    if not resume_done:  # Ashby/Lever-style unnamed file input as last resort
        files = [f for f in fields if f["type"] == "file" and not _COVER.search(f["label"])]
        if files:
            page.locator(f'[data-jf-idx="{files[0]["idx"]}"]').set_input_files(cv_pdf)
            report.filled.append("CV")

    report.missing_required = _missing_required(page)
    return report


def _missing_required(page) -> list[str]:
    groups: dict[str, bool] = {}
    labels: dict[str, str] = {}
    missing = []
    for f in page.evaluate(_SCAN_JS):
        if not f["required"]:
            continue
        name = f["label"].replace("\n", " ").rstrip(" *✱") or f["name"] or f["id"]
        if f["type"] in ("checkbox", "radio"):
            key = f["name"] or f["idx"]
            groups[key] = groups.get(key, False) or f["checked"]
            labels.setdefault(key, name)
        elif f["value"] in ("", "0"):
            missing.append(name)
    missing += [labels[k] or "Case à cocher / choix" for k, ok in groups.items() if not ok]
    return list(dict.fromkeys(missing))


def submit(page) -> bool:
    """Click the form's submit button. True if one was clicked."""
    for selector in ("#btn-submit", "button[type=submit]", "input[type=submit]"):
        for btn in page.locator(selector).all():
            text = (btn.inner_text() if selector != "input[type=submit]"
                    else btn.get_attribute("value")) or ""
            if btn.is_visible() and (_SUBMIT.search(text) or selector == "#btn-submit"):
                btn.click()
                return True
    return False


# ---- browser session ---------------------------------------------------------------
@contextmanager
def browser_page(cfg: Config, keep_open: bool) -> Generator:
    """A page in the user's Chrome (``browser.cdp_url``, so sessions and the filled
    tab stay there) or in a fresh Chromium. With ``keep_open`` and CDP, the tab is
    left open for the user after we disconnect."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        if cfg.browser.cdp_url:
            browser = pw.chromium.connect_over_cdp(cfg.browser.cdp_url)
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            try:
                yield page
            finally:
                if not keep_open:
                    page.close()
        else:
            browser = pw.chromium.launch(headless=cfg.browser.headless)
            page = browser.new_page()
            try:
                yield page
            finally:
                browser.close()


def cdp_available(cfg: Config) -> bool:
    import urllib.request

    if not cfg.browser.cdp_url:
        return False
    try:
        with urllib.request.urlopen(cfg.browser.cdp_url.rstrip("/") + "/json/version",
                                    timeout=3):  # noqa: S310 (local debugging port)
            return True
    except Exception:
        return False
