"""Read-modify-write config.yaml from the UI, keeping its comments and layout.

ruamel.yaml round-trips the file (comments, key order, quotes); every change is
validated against the Config model before anything is written.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .config import Config


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def load_raw(path: str | Path) -> CommentedMap:
    return _yaml().load(Path(path).read_text(encoding="utf-8")) or CommentedMap()


def set_path(data: CommentedMap, keys: list[str], value: Any) -> None:
    node = data
    for k in keys[:-1]:
        if k not in node or not isinstance(node[k], dict):
            node[k] = CommentedMap()
        node = node[k]
    # An unchanged value is left as loaded: replacing it, even by an equal one, drops
    # its quotes and the comments attached to it (e.g. the block after a list).
    if keys[-1] in node and node[keys[-1]] == value:
        return
    node[keys[-1]] = value


def flow_boards(rows: list[dict]) -> CommentedSeq:
    """Company boards as one-line ``{ name, ats, token }`` entries, like the template."""
    seq = CommentedSeq()
    for r in rows:
        item = CommentedMap(name=str(r["name"]), ats=str(r["ats"]), token=str(r["token"]))
        item.fa.set_flow_style()
        seq.append(item)
    return seq


def set_boards(data: CommentedMap, rows: list[dict]) -> bool:
    """Make sources.company_boards.companies hold ``rows`` without losing the comment
    blocks inside the list: edited rows change in place, rows added at the end are
    appended; only a deletion or a reorder rebuilds the list. Returns False, touching
    nothing, when ``rows`` already match the file."""
    fields = ("name", "ats", "token")
    wanted = [{k: str(r[k]) for k in fields} for r in rows]
    boards = data.get("sources", {}).get("company_boards", {})
    seq = boards.get("companies") if isinstance(boards, dict) else None
    items = list(seq) if isinstance(seq, CommentedSeq) else []
    current = [{k: str(item.get(k)) for k in fields} for item in items]
    if current == wanted:
        return False
    if isinstance(seq, CommentedSeq) and len(wanted) >= len(items):
        for item, want in zip(items, wanted, strict=False):
            for k in fields:
                if str(item.get(k)) != want[k]:
                    item[k] = want[k]
        seq.extend(flow_boards(wanted[len(items):]))
    else:
        set_path(data, ["sources", "company_boards", "companies"], flow_boards(wanted))
    return True


_BACKGROUND_FIELDS = ("name", "role", "summary", "keywords", "bonus")


def set_background(data: CommentedMap, rows: list[dict]) -> bool:
    """Make ``background`` hold ``rows``, editing it in place: a project kept (same name)
    keeps its comments and layout, and only changed fields are rewritten. Returns
    False, touching nothing, when ``rows`` already match the file."""
    old = data.get("background")
    items = list(old) if isinstance(old, list) else []
    current = [{k: item.get(k) for k in _BACKGROUND_FIELDS} for item in items
               if isinstance(item, dict)]
    wanted = [{k: r.get(k) for k in _BACKGROUND_FIELDS} for r in rows]
    if [{k: v for k, v in c.items() if v not in (None, "", [])} for c in current] == [
            {k: v for k, v in w.items() if v not in (None, "", [])} for w in wanted]:
        return False
    by_name = {str(item.get("name")): item for item in items if isinstance(item, dict)}
    seq = old if isinstance(old, CommentedSeq) else CommentedSeq()
    new_items = []
    for r in wanted:
        item = by_name.get(str(r["name"])) or CommentedMap()
        for k in _BACKGROUND_FIELDS:
            value = r.get(k)
            if value in (None, "", []):
                item.pop(k, None)
            elif k == "keywords" and isinstance(item.get(k), CommentedSeq):
                if list(item[k]) != list(value):
                    item[k][:] = list(value)       # keeps the one-line [a, b] style
            elif item.get(k) != value:
                item[k] = value
        new_items.append(item)
    seq[:] = new_items
    data["background"] = seq
    return True


def save(path: str | Path, data: CommentedMap) -> Config:
    """Validate then write. Raises (and writes nothing) if the result is invalid."""
    buf = io.StringIO()
    _yaml().dump(data, buf)
    text = buf.getvalue()
    cfg = Config.model_validate(YAML(typ="safe").load(text) or {})
    Path(path).write_text(text, encoding="utf-8")
    return cfg
