"""Settings round-trip: comments kept, boards stay one-liners, invalid edits write nothing."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jobfather.config import Config
from jobfather.settings_io import flow_boards, load_raw, save, set_background, set_boards, set_path

EXAMPLE = Path(__file__).parent.parent / "config.example.yaml"


@pytest.fixture
def cfg_file(tmp_path) -> Path:
    p = tmp_path / "config.yaml"
    shutil.copy(EXAMPLE, p)
    return p


def test_round_trip_keeps_comments(cfg_file):
    data = load_raw(cfg_file)
    set_path(data, ["filters", "min_score"], 42)
    set_path(data, ["location", "countries"], ["Japan", "Singapore"])
    set_path(data, ["sources", "company_boards", "companies"],
             flow_boards([{"name": "Grab", "ats": "smartrecruiters", "token": "Grab"}]))
    cfg = save(cfg_file, data)

    text = cfg_file.read_text()
    assert "# The Jobfather — Example configuration" in text      # header comment kept
    assert "keep offers with LLM score >= this" in text            # inline comment kept
    assert "{name: Grab, ats: smartrecruiters, token: Grab}" in text.replace('"', "")
    assert cfg.filters.min_score == 42 and cfg.location.countries == ["Japan", "Singapore"]
    assert Config.load(cfg_file).filters.min_score == 42


def test_new_section_is_created(cfg_file):
    data = load_raw(cfg_file)
    set_path(data, ["notifications", "enabled"], True)
    assert save(cfg_file, data).notifications.enabled is True


def test_invalid_change_writes_nothing(cfg_file):
    before = cfg_file.read_text()
    data = load_raw(cfg_file)
    set_path(data, ["filters", "min_score"], "not a number")
    with pytest.raises(ValueError):
        save(cfg_file, data)
    assert cfg_file.read_text() == before


def test_board_table_save_keeps_the_comment_blocks(cfg_file):
    rows = [c.model_dump() for c in Config.load(cfg_file).sources.company_boards.companies]
    data = load_raw(cfg_file)
    assert set_boards(data, rows) is False                      # unchanged: untouched
    rows[0]["token"] = "agoda2"
    rows.append({"name": "NVIDIA", "ats": "workday",
                 "token": "nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"})
    assert set_boards(data, rows) is True
    save(cfg_file, data)
    text = cfg_file.read_text()
    assert text.count("# Asian groups") == 3 and "# --- Lever ---" in text
    assert "agoda2" in text and "nvidia.wd5.myworkdayjobs.com" in text
    data = load_raw(cfg_file)                                    # the page reloads each save
    assert set_boards(data, rows[1:]) is True                   # a deletion rebuilds the list
    assert [c.token for c in save(cfg_file, data).sources.company_boards.companies] == [
        r["token"] for r in rows[1:]]


def test_background_save_touches_only_what_changed(cfg_file):
    cfg_file.write_text(cfg_file.read_text().replace("background: []\n", """background:
  - name: "Kapsys"
    summary: >-
      A FinTech prototype,
      folded on two lines.
    keywords: [fintech, payments]
    bonus: 10                     # points (0-50)
""", 1))
    rows = [b.model_dump() for b in Config.load(cfg_file).background]
    data = load_raw(cfg_file)
    assert set_background(data, rows) is False
    rows[0]["keywords"] = ["fintech", "payments", "crypto"]
    rows.append({"name": "Tiger", "keywords": ["llvm"], "bonus": 5})
    assert set_background(data, rows) is True
    cfg = save(cfg_file, data)
    text = cfg_file.read_text()
    assert "keywords: [fintech, payments, crypto]" in text and "# points (0-50)" in text
    assert "folded on two lines" in text
    assert [(b.name, b.bonus) for b in cfg.background] == [("Kapsys", 10), ("Tiger", 5)]


def test_saving_unchanged_values_rewrites_nothing(cfg_file):
    before = cfg_file.read_text()
    cfg = Config.load(cfg_file)
    data = load_raw(cfg_file)
    set_path(data, ["search", "keywords"], list(cfg.search.keywords))
    set_path(data, ["filters", "min_score"], cfg.filters.min_score)
    save(cfg_file, data)
    after = cfg_file.read_text()
    assert [ln for ln in after.splitlines() if "keywords" in ln] == [
        ln for ln in before.splitlines() if "keywords" in ln]
    assert after.count("#") == before.count("#")                 # no comment lost
