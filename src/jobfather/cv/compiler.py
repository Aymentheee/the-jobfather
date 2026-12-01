"""Compile LaTeX with tectonic (XeTeX) and report page count.

Kept deliberately small: write the .tex next to the target PDF, run tectonic,
count pages with pypdf. tectonic fetches any missing LaTeX packages itself.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CompileResult:
    ok: bool
    pages: int
    pdf_path: Path | None
    tex_path: Path
    log: str


def count_pages(pdf_path: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(str(pdf_path)).pages)


def compile_tex(
    tex: str,
    out_stem: str,
    output_dir: str | Path = "output",
    timeout: int = 180,
) -> CompileResult:
    """Write ``tex`` to ``<output_dir>/<out_stem>.tex`` and compile it.

    Returns a :class:`CompileResult`; ``ok`` is False on any tectonic error or
    missing PDF, with the (truncated) tectonic log for the correction loop.
    """
    outdir = Path(output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    tex_path = outdir / f"{out_stem}.tex"
    pdf_path = outdir / f"{out_stem}.pdf"
    tex_path.write_text(tex, encoding="utf-8")

    try:
        proc = subprocess.run(
            ["tectonic", "-o", str(outdir), str(tex_path)],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return CompileResult(False, 0, None, tex_path, "tectonic not found on PATH")
    except subprocess.TimeoutExpired:
        return CompileResult(False, 0, None, tex_path, f"tectonic timed out ({timeout}s)")

    log = (proc.stderr or "")[-4000:]
    if proc.returncode != 0 or not pdf_path.exists():
        return CompileResult(False, 0, None, tex_path, log or "unknown tectonic error")

    try:
        pages = count_pages(pdf_path)
    except Exception as exc:  # corrupt/unexpected PDF
        return CompileResult(False, 0, pdf_path, tex_path, f"page count failed: {exc}")

    return CompileResult(True, pages, pdf_path, tex_path, log)
