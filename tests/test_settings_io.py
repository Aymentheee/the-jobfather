"""Settings round-trip: comments kept, boards stay one-liners, invalid edits write nothing."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jobfather.config import Config
from jobfather.settings_io import flow_boards, load_raw, save, set_path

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
