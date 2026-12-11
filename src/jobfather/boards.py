"""Find a company's career board on the supported ATS and add it to config.yaml.

``discover("Funding Societies")`` tries the usual board-id spellings (fundingsocieties,
funding-societies, FundingSocieties, ...Group, ...) on Greenhouse, Lever,
SmartRecruiters, Ashby and Workable, and reports each live board with how many of
its postings match the configured countries and target domains. A Workday board is
found from its careers-page URL (``discover("https://nvidia.wd5.myworkdayjobs.com/...")``).
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import BoardCompany, CompanyBoardsCfg, Config
from .scraping import workday
from .scraping.ats_boards import AtsBoardSource, _get_json

ATS = ("greenhouse", "lever", "smartrecruiters", "ashby", "workable", "workday")
# Workday addresses (server number, site name) can't be guessed without hammering a
# rate-limited API: a Workday board is added from its careers-page URL instead.
_GUESSED = ATS[:-1]


def is_workday_url(text: str) -> bool:
    return bool(re.search(r"myworkday(jobs|site)\.com/", text))


def company_name(query: str) -> str:
    """Display name for what was searched: the tenant for a Workday URL ("Nvidia")."""
    if is_workday_url(query):
        return workday.parse_token(query)[1].capitalize()
    return query.strip()


@dataclass
class FoundBoard:
    ats: str
    token: str
    total: int        # postings on the board
    matches: int      # postings matching countries + target domains


def token_variants(name: str) -> list[str]:
    words = re.sub(r"[^A-Za-z0-9 ]+", " ", name).split()
    if not words:
        return []
    lower, camel = "".join(words).lower(), "".join(w[:1].upper() + w[1:] for w in words)
    out = [lower, "-".join(words).lower(), camel, words[0].lower()]
    out += [lower + s for s in ("group", "careers", "jobs", "inc", "hq")]
    out += [camel + s for s in ("Group", "Careers", "1", "2")]
    return list(dict.fromkeys(out))


def _total(ats: str, token: str) -> int:
    if ats == "greenhouse":
        return len(_get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs")["jobs"])
    if ats == "lever":
        return len(_get_json(f"https://api.lever.co/v0/postings/{token}?mode=json"))
    if ats == "smartrecruiters":
        return int(_get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
                             "?limit=1").get("totalFound", 0))
    if ats == "ashby":
        return len(_get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}")["jobs"])
    if ats == "workable":
        return len(_get_json(f"https://apply.workable.com/api/v1/widget/accounts/{token}")["jobs"])
    if ats == "workday":
        data = workday.list_jobs(workday.site_api(token), {}, 0, workday.Pacer(interval=0))
        return int(data.get("total") or 0)
    return 0


def discover(name: str, cfg: Config) -> list[FoundBoard]:
    """Live boards for ``name`` (a company name, or a Workday careers-page URL), most
    matching postings first."""
    if is_workday_url(name):
        host, tenant, site = workday.parse_token(name)
        probes = [("workday", f"{host}/{site}" if host.endswith("myworkdayjobs.com")
                   else f"{host}/recruiting/{tenant}/{site}")]
    else:
        probes = [(ats, tok) for ats in _GUESSED for tok in token_variants(name)]

    def probe(item: tuple[str, str]) -> FoundBoard | None:
        ats, token = item
        try:
            total = _total(ats, token)
        except Exception:
            return None
        if not total:
            return None
        src = AtsBoardSource(CompanyBoardsCfg(), cfg.search.keywords, cfg.location.countries,
                             domains=cfg.search.target_domains,
                             contract_types=cfg.search.contract_types)
        lister = getattr(src, f"_{ats}")
        try:
            matches = len(lister(BoardCompany(name=name, ats=ats, token=token)))
        except Exception:
            matches = 0
        return FoundBoard(ats, token, total, matches)

    with ThreadPoolExecutor(max_workers=16) as pool:
        found = [f for f in pool.map(probe, probes) if f]
    # The same board can answer to several spellings (APIs are case-insensitive).
    unique: dict[tuple[str, int], FoundBoard] = {}
    for f in found:
        unique.setdefault((f.ats, f.total), f)
    return sorted(unique.values(), key=lambda f: (-f.matches, -f.total))


_ENTRY = re.compile(r"^(\s*)- \{.*\bname:.*\}\s*$")


def add_board(config_path: str | Path, name: str, ats: str, token: str) -> bool:
    """Append ``{name, ats, token}`` to sources.company_boards.companies, editing the
    file in place (one new line, comments and alignment untouched). Returns False if
    the board is already configured. The result is validated; on error the original
    file is restored."""
    path = Path(config_path)
    original = path.read_text(encoding="utf-8")
    current = Config.model_validate(yaml.safe_load(original) or {})
    if any(c.ats.lower() == ats and c.token.lower() == token.lower()
           for c in current.sources.company_boards.companies):
        return False

    lines = original.splitlines(keepends=True)
    start = next((i for i, ln in enumerate(lines) if re.match(r"^\s*company_boards:", ln)), None)
    if start is None:
        raise ValueError("sources.company_boards section not found in config.yaml")
    base = len(lines[start]) - len(lines[start].lstrip())
    end = start + 1
    while end < len(lines) and (not lines[end].strip()
                                or len(lines[end]) - len(lines[end].lstrip()) > base):
        end += 1
    entries = [(i, m) for i in range(start, end) if (m := _ENTRY.match(lines[i]))]
    entry = f'- {{ name: {json.dumps(name)}, ats: "{ats}", token: {json.dumps(token)} }}\n'
    if entries:
        last, match = entries[-1]
        lines.insert(last + 1, match.group(1) + entry)
    else:
        comp = next(i for i in range(start, end) if re.match(r"^\s*companies:", lines[i]))
        indent = " " * (len(lines[comp]) - len(lines[comp].lstrip()) + 2)
        lines[comp] = re.sub(r"companies:.*", "companies:", lines[comp].rstrip("\n")) + "\n"
        lines.insert(comp + 1, indent + entry)

    path.write_text("".join(lines), encoding="utf-8")
    try:
        Config.load(path)
    except Exception:
        path.write_text(original, encoding="utf-8")
        raise
    return True
