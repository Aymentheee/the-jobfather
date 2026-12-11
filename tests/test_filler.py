"""Form filler on local copies of the Greenhouse / Lever / Ashby forms."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobfather.apply.filler import Candidate, application_url, fill_form, submit

FORMS = Path(__file__).parent / "fixtures" / "forms"
CAND = Candidate(first_name="Jane", last_name="DOE", email="jane@example.com",
                 phone="+33 6 00 00 00 00", linkedin="https://linkedin.com/in/jane",
                 github="https://github.com/jane", location="Paris, France")


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as exc:  # browsers not installed
            pytest.skip(f"chromium unavailable: {exc}")
        yield b
        b.close()


@pytest.fixture
def cv(tmp_path) -> str:
    p = tmp_path / "cv.pdf"
    p.write_bytes(b"%PDF-1.4 test")
    return str(p)


def _open(browser, name):
    page = browser.new_page()
    page.goto((FORMS / f"{name}.html").as_uri())
    return page


def _val(page, selector):
    return page.locator(selector).input_value()


def _files(page, selector):
    return page.locator(selector).evaluate("e => e.files.length")


def test_greenhouse(browser, cv):
    page = _open(browser, "greenhouse")
    rep = fill_form(page, "greenhouse", CAND, cv, cover="Dear team")
    assert (_val(page, "#first_name"), _val(page, "#last_name")) == ("Jane", "DOE")
    assert _val(page, "#email") == "jane@example.com"
    assert _val(page, "#question_1") == "https://linkedin.com/in/jane"
    assert _val(page, "#preferred_name") == "" and _val(page, "#country") == ""
    assert _files(page, "#resume") == 1 and _files(page, "#cover_letter") == 1
    assert any("legally authorized" in m for m in rep.missing_required)
    assert not page.evaluate("!!window.submitted")          # never submits by itself


def test_lever(browser, cv):
    page = _open(browser, "lever")
    rep = fill_form(page, "lever", CAND, cv, cover="Dear team")
    assert _val(page, "input[name=name]") == "Jane DOE"
    assert _val(page, "input[name=location]") == "Paris, France"
    assert _val(page, "input[name='urls[GitHub]']") == "https://github.com/jane"
    assert _val(page, "input[name=org]") == ""              # company: left to the human
    assert _val(page, "textarea[name=comments]") == "Dear team"
    assert _files(page, "input[name=resume]") == 1
    assert any("Current company" in m for m in rep.missing_required)
    assert any("data will be processed" in m for m in rep.missing_required)  # consent
    assert not page.evaluate("!!window.submitted")
    assert submit(page) and page.evaluate("window.submitted")


def test_ashby(browser, cv):
    page = _open(browser, "ashby")
    rep = fill_form(page, "ashby", CAND, cv)
    assert _val(page, "#_systemfield_name") == "Jane DOE"
    assert (_val(page, "#f1"), _val(page, "#f2")) == ("Jane", "DOE")
    assert _val(page, "#f3") == "+33 6 00 00 00 00" and _val(page, "#f4").endswith("/jane")
    assert _files(page, "#_systemfield_resume") == 1
    assert rep.missing_required == ["Salary Expectations"]
    assert not page.evaluate("!!window.submitted")


def test_filled_tab_stays_open_in_users_chrome(cv, tmp_path):
    """Through CDP (the user's Chrome), the filled tab must survive our disconnect."""
    import socket
    import subprocess
    import time
    from concurrent.futures import ThreadPoolExecutor

    from jobfather.apply.filler import browser_page, cdp_available
    from jobfather.config import Config

    sync_api = pytest.importorskip("playwright.sync_api")
    url = (FORMS / "lever.html").as_uri()

    def scenario() -> str:
        # Own thread, like the UI: the module's sync Playwright owns the main loop.
        with sync_api.sync_playwright() as pw:
            exe = pw.chromium.executable_path
        if not Path(exe).exists():
            return "skip"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # --no-sandbox: Ubuntu 24.04 CI runners block Chrome's user-namespace sandbox
        # (Playwright adds it itself; this browser is launched by hand).
        chrome = subprocess.Popen([exe, "--headless=new", "--no-sandbox",
                                   f"--remote-debugging-port={port}",
                                   f"--user-data-dir={tmp_path / 'profile'}", "about:blank"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            cfg = Config.model_validate({"browser": {"cdp_url": f"http://127.0.0.1:{port}"}})
            for _ in range(50):
                if cdp_available(cfg):
                    break
                time.sleep(0.2)
            with browser_page(cfg, keep_open=True) as page:
                page.goto(url)
                fill_form(page, "lever", CAND, cv)
            with sync_api.sync_playwright() as pw:  # reconnect, as the user would see it
                browser = pw.chromium.connect_over_cdp(cfg.browser.cdp_url)
                tabs = [p for ctx in browser.contexts for p in ctx.pages if p.url == url]
                return tabs[0].locator("input[name=name]").input_value() if tabs else ""
        finally:
            chrome.terminate()
            chrome.wait(timeout=10)

    with ThreadPoolExecutor(1) as pool:
        outcome = pool.submit(scenario).result(timeout=90)
    if outcome == "skip":
        pytest.skip("chromium unavailable")
    assert outcome == "Jane DOE"


def test_candidate_from_profile():
    c = Candidate.from_profile({"personal_info": {"name": "Jane Marie DOE", "email": "x@y.z"}})
    assert (c.first_name, c.last_name, c.full_name) == ("Jane Marie", "DOE", "Jane Marie DOE")
    assert Candidate.from_profile({"personal_info": {"name": "John Smith"}}).last_name == "Smith"


def test_application_url():
    assert application_url("https://jobs.lever.co/acme/123") == (
        "lever", "https://jobs.lever.co/acme/123/apply")
    assert application_url("https://jobs.ashbyhq.com/acme/9") == (
        "ashby", "https://jobs.ashbyhq.com/acme/9/application")
    # Greenhouse posting embedded on a company site -> hosted board form.
    assert application_url("https://careers.acme.com/job?gh_jid=42", "greenhouse", "42",
                           "acme") == ("greenhouse", "https://job-boards.greenhouse.io/acme/jobs/42")
    assert application_url("https://www.linkedin.com/jobs/view/1", "linkedin") is None
