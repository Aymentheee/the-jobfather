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
    node[keys[-1]] = value


def flow_boards(rows: list[dict]) -> CommentedSeq:
    """Company boards as one-line ``{ name, ats, token }`` entries, like the template."""
    seq = CommentedSeq()
    for r in rows:
        item = CommentedMap(name=str(r["name"]), ats=str(r["ats"]), token=str(r["token"]))
        item.fa.set_flow_style()
        seq.append(item)
    return seq


def save(path: str | Path, data: CommentedMap) -> Config:
    """Validate then write. Raises (and writes nothing) if the result is invalid."""
    buf = io.StringIO()
    _yaml().dump(data, buf)
    text = buf.getvalue()
    cfg = Config.model_validate(YAML(typ="safe").load(text) or {})
    Path(path).write_text(text, encoding="utf-8")
    return cfg
