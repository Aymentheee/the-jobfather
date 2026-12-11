"""Compile LaTeX with tectonic (XeTeX) and report page count.

Kept deliberately small: write the .tex next to the target PDF, run tectonic,
count pages with pypdf. tectonic fetches any missing LaTeX packages itself.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

# pdfLaTeX-only font packages (Type 1 fonts) are silently replaced by Latin Modern
# *Regular* under XeTeX/tectonic: the document compiles, but bold and italics
# vanish. Map them to the OpenType version of the same design shipped with TeX Live.
# (package names, "main" | "sans", font family, face suffixes)
_FONT_MAP = [
    ({"charter", "xcharter"}, "main", "XCharter", ("Roman", "Bold", "Italic", "BoldItalic")),
    ({"mathpazo", "palatino", "newpxtext", "tgpagella"}, "main", "texgyrepagella",
     ("regular", "bold", "italic", "bolditalic")),
    ({"mathptmx", "times", "newtxtext", "tgtermes"}, "main", "texgyretermes",
     ("regular", "bold", "italic", "bolditalic")),
    ({"helvet", "tgheros"}, "sans", "texgyreheros", ("regular", "bold", "italic", "bolditalic")),
]
_USEPACKAGE = re.compile(r"\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}")


def xetex_font_fixes(tex: str) -> str:
    """Make pdfLaTeX font packages render with real bold/italic under XeTeX.

    Leaves documents that already configure fonts for XeTeX (fontspec) untouched.
    Like pdfLaTeX, the last loaded package decides the main (or sans) font.
    """
    if re.search(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\bfontspec\b|\\setmainfont", tex):
        return tex
    begin = tex.find(r"\begin{document}")
    if begin < 0:
        return tex
    chosen: dict[str, str] = {}
    for m in _USEPACKAGE.finditer(tex[:begin]):
        for pkg in (p.strip() for p in m.group(1).split(",")):
            for names, role, family, faces in _FONT_MAP:
                if pkg in names:
                    up, bold, it, boldit = faces
                    cmd = "\\setmainfont" if role == "main" else "\\setsansfont"
                    chosen[role] = (f"{cmd}{{{family}}}[Extension=.otf, UprightFont=*-{up}, "
                                    f"BoldFont=*-{bold}, ItalicFont=*-{it}, "
                                    f"BoldItalicFont=*-{boldit}]")
    if not chosen:
        return tex
    block = ("% Added by The Jobfather for XeTeX: pdfLaTeX font packages fall back to\n"
             "% Latin Modern Regular here (no bold); load the same design as OpenType.\n"
             "\\usepackage{fontspec}\n" + "\n".join(chosen.values()) + "\n")
    return tex[:begin] + block + tex[begin:]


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
    tex_path.write_text(xetex_font_fixes(tex), encoding="utf-8")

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
