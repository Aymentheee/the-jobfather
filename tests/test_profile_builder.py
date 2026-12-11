"""Profile growth: CV reading, additions-only diff, safe writes with backups."""

from __future__ import annotations

import io
import zipfile

import pytest
import yaml

from jobfather.profile_builder import (
    Addition,
    apply_additions,
    diff_additions,
    extract_profile,
    read_cv_file,
    save_raw,
)

PROFILE = """\
# my profile — this comment must survive
personal_info:
  name: "Jane DOE"
  email: "jane@example.com"
skills:
  languages:
    - "Python"
experiences:
  - organization: "Acme"
    role: "Data Analyst"
    dates: "2025"
    tags: ["Data"]
    bullets:
      - "Built dashboards."
projects: []
"""


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objs) + 1, xref)


def _docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="x"><w:body><w:p><w:r><w:t>'
                                        f"{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def test_read_cv_formats():
    assert "Data Analyst at Grab" in read_cv_file("cv.pdf", _pdf("Data Analyst at Grab"))
    assert read_cv_file("cv.docx", _docx("SOC Intern")) == "SOC Intern"
    assert read_cv_file("cv.tex", br"\section{Projects}") == r"\section{Projects}"


EXTRACTED = {
    "personal_info": {"name": "Jane Doe", "phone": "+33 6 00 00 00 00"},
    "skills": {"languages": ["python", "SQL"], "tools": ["Docker"]},
    "experiences": [
        {"organization": "ACME ", "role": "Data analyst", "bullets": ["Built dashboards", "Automated reports."]},
        {"organization": "Grab", "role": "Intern", "dates": "2026", "bullets": ["ETL in Spark."]},
    ],
    "projects": [{"name": "42sh", "bullets": ["POSIX shell."]}],
}


def test_diff_only_proposes_what_is_new():
    adds = diff_additions(yaml.safe_load(PROFILE), EXTRACTED)
    by = {(a.section, a.label) for a in adds}
    assert ("experiences", "Intern — Grab (2026)") in by
    assert ("projects", "42sh") in by
    bullets = [a for a in adds if a.section == "bullets"]
    assert len(bullets) == 1 and bullets[0].item == ["Automated reports."]  # dashboards known
    skills = sorted(a.item[1] for a in adds if a.section == "skills")
    assert skills == ["Docker", "SQL"]                                      # "python" known
    assert [a.item for a in adds if a.section == "personal_info"] == [("phone", "+33 6 00 00 00 00")]


def test_bullet_from_another_entry_is_never_proposed():
    existing = yaml.safe_load(PROFILE)
    existing["projects"] = [{"name": "C workshops", "bullets": ["Solved 100+ exercises in C."]}]
    extracted = {"experiences": [{"organization": "Acme", "role": "Data Analyst",
                                  "bullets": ["Solved 100+ exercises in C"]}]}
    assert diff_additions(existing, extracted) == []      # known fact, wrong place: dropped


def test_extraction_shares_names_not_facts():
    seen = {}

    class LLM:
        def complete_json(self, system, user):
            seen["user"] = user
            return {}

    extract_profile(["cv"], "fr", llm=LLM(), existing=yaml.safe_load(PROFILE))
    assert "experience: Acme | Data Analyst" in seen["user"]
    assert "Built dashboards" not in seen["user"]          # bullets are never shared


def test_apply_keeps_existing_and_backs_up(tmp_path):
    p = tmp_path / "profile_fr.yaml"
    p.write_text(PROFILE)
    adds = diff_additions(yaml.safe_load(PROFILE), EXTRACTED)
    saved = apply_additions(p, adds, backup_dir=tmp_path / "bk")
    assert saved and saved.read_text() == PROFILE                           # backup = original
    text = p.read_text()
    assert "this comment must survive" in text
    prof = yaml.safe_load(text)
    acme = prof["experiences"][0]
    assert acme["bullets"] == ["Built dashboards.", "Automated reports."]
    assert [e["organization"] for e in prof["experiences"]] == ["Acme", "Grab"]
    assert prof["skills"]["tools"] == ["Docker"] and "SQL" in prof["skills"]["languages"]
    assert prof["personal_info"]["name"] == "Jane DOE"                      # never overwritten
    assert diff_additions(prof, EXTRACTED) == []                            # idempotent


def test_manual_addition_to_missing_file(tmp_path):
    p = tmp_path / "profile_en.yaml"
    p.write_text("")
    apply_additions(p, [Addition("projects", {"name": "Tiger compiler", "bullets": ["x"]}, "")],
                    backup_dir=tmp_path / "bk")
    assert yaml.safe_load(p.read_text())["projects"][0]["name"] == "Tiger compiler"


def test_save_raw_validates(tmp_path):
    p = tmp_path / "profile_fr.yaml"
    p.write_text(PROFILE)
    for bad in ("- just a list", "experiences: {not: a list}", "key: [unclosed"):
        with pytest.raises((ValueError, yaml.YAMLError)):
            save_raw(p, bad, backup_dir=tmp_path / "bk")
    assert p.read_text() == PROFILE
    save_raw(p, PROFILE.replace("Acme", "Acme Corp"), backup_dir=tmp_path / "bk")
    assert "Acme Corp" in p.read_text() and len(list((tmp_path / "bk").iterdir())) == 1


def test_extract_profile_prompt(monkeypatch):
    seen = {}

    class LLM:
        def complete_json(self, system, user):
            seen["system"], seen["user"] = system, user
            return {"projects": [{"name": "X"}]}

    out = extract_profile(["CV one text", "CV two text"], "fr", llm=LLM())
    assert out == {"projects": [{"name": "X"}]}
    assert "French" in seen["system"] and "Never invent" in seen["system"]
    assert "===== CV 2 =====" in seen["user"]
