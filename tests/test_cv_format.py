"""CV fidelity: bold kept in the markup, and rendered as bold under XeTeX."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from jobfather.cv.compiler import xetex_font_fixes
from jobfather.cv.generate import restore_bold

MASTER = r"""\documentclass{article}
\usepackage{CormorantGaramond}
\usepackage{charter}
\newcommand{\heading}[2]{#1 #2}
\newcommand{\headingBf}[2]{\heading{\textbf{#1}}{\textbf{#2}}}
\newcommand{\headingIt}[2]{\heading{\textit{#1}}{\textit{#2}}}
\begin{document}
\headingBf{CEVA Logistics -- Courbevoie}{2025}
\headingIt{Data Analyst}{}
\begin{description}\item[\textbf{Languages}] SQL\end{description}
\end{document}
"""


def test_restore_bold_puts_back_dropped_markup():
    llm_output = (MASTER
                  .replace(r"\headingBf{CEVA Logistics -- Courbevoie}", r"\heading{CEVA Logistics -- Courbevoie}")
                  .replace(r"\item[\textbf{Languages}]", r"\item[Languages]")
                  + r"\item[Tools] Git")
    fixed = restore_bold(MASTER, llm_output)
    assert r"\headingBf{CEVA Logistics -- Courbevoie}" in fixed
    assert r"\item[\textbf{Languages}]" in fixed and r"\item[\textbf{Tools}]" in fixed
    assert r"\headingIt{Data Analyst}" in fixed                       # italic stays italic
    assert r"\newcommand{\headingBf}[2]{\heading{\textbf{#1}}" in fixed  # macros untouched
    assert restore_bold(MASTER, MASTER) == MASTER                     # idempotent


def test_xetex_fonts_use_last_loaded_package():
    out = xetex_font_fixes(MASTER)
    assert r"\usepackage{fontspec}" in out
    assert r"\setmainfont{XCharter}" in out and "BoldFont=*-Bold" in out
    assert out.index("fontspec") < out.index(r"\begin{document}")
    both = MASTER.replace(r"\usepackage{charter}", r"\usepackage{charter,mathpazo}")
    assert r"\setmainfont{texgyrepagella}" in xetex_font_fixes(both)


def test_xetex_fonts_leave_fontspec_documents_alone():
    doc = MASTER.replace(r"\usepackage{charter}", "\\usepackage{fontspec}\n\\setmainfont{Inter}")
    assert xetex_font_fixes(doc) == doc
    plain = "\\documentclass{article}\\begin{document}x\\end{document}"
    assert xetex_font_fixes(plain) == plain


@pytest.mark.skipif(shutil.which("tectonic") is None, reason="tectonic not installed")
def test_bold_is_really_rendered(tmp_path):
    from pypdf import PdfReader

    tex = tmp_path / "cv.tex"
    tex.write_text(xetex_font_fixes(MASTER), encoding="utf-8")
    subprocess.run(["tectonic", "-o", str(tmp_path), str(tex)], check=True,
                   capture_output=True, timeout=300)
    fonts = {str(f.get_object().get("/BaseFont"))
             for f in PdfReader(str(tmp_path / "cv.pdf")).pages[0]["/Resources"]["/Font"].values()}
    assert any("XCharter-Bold" in f for f in fonts), fonts
