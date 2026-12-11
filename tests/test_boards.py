"""Board-id spellings and in-place config edits."""

from __future__ import annotations

import pytest

from jobfather.boards import add_board, token_variants
from jobfather.config import Config

CONFIG = """\
# my config
sources:
  company_boards:
    enabled: true
    companies:
      # hand-aligned on purpose
      - { name: "Grab",     ats: "smartrecruiters", token: "Grab" }
  wttj:
    enabled: false
"""


def test_token_variants():
    v = token_variants("Funding Societies")
    assert {"fundingsocieties", "funding-societies", "FundingSocieties",
            "fundingsocietiesgroup"} <= set(v)
    assert token_variants("!!!") == []


def test_add_board_inserts_one_line(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(CONFIG)
    assert add_board(p, "Canva", "smartrecruiters", "canva") is True
    text = p.read_text()
    assert "# hand-aligned on purpose" in text and '"Grab",     ats' in text  # untouched
    assert text.count("\n") == CONFIG.count("\n") + 1
    names = [c.name for c in Config.load(p).sources.company_boards.companies]
    assert names == ["Grab", "Canva"]
    assert add_board(p, "Canva again", "smartrecruiters", "CANVA") is False  # duplicate


def test_add_board_to_empty_list(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("sources:\n  company_boards:\n    enabled: true\n    companies: []\n")
    add_board(p, 'Weird "Name"', "lever", "weird")
    assert Config.load(p).sources.company_boards.companies[0].name == 'Weird "Name"'


def test_add_board_requires_section(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("default_language: fr\n")
    with pytest.raises(ValueError):
        add_board(p, "X", "lever", "x")
    assert p.read_text() == "default_language: fr\n"
