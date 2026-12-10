"""Render CV sources (datagen/cv_src/*.yaml) to PDF/DOCX files in data/cvs/ (Phase 3).

The format and layout of each CV come from eval/gold/assignment.csv:
  pdf_single_column · pdf_two_column · pdf_table · docx_single_column · docx_table

Output is deterministic: fixed PDF/DOCX timestamps and IDs, so re-rendering unchanged sources
gives byte-identical files. File metadata never carries anything from the hidden specs.

Usage:
    uv run datagen/render.py            # all CVs
    uv run datagen/render.py C043 C011  # selected CVs
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import yaml
from docx import Document
from docx.shared import Pt, RGBColor
from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, FrameBreak, KeepTogether, ListFlowable,
                                ListItem, NextPageTemplate, PageTemplate, Paragraph, Spacer, Table,
                                TableStyle)

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "datagen" / "cv_src"
OUT_DIR = ROOT / "data" / "cvs"
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"
MANIFEST = ROOT / "data" / "MANIFEST.csv"

# Calibration (practice) CVs: never part of the benchmark, so they live outside data/.
PRACTICE_SRC = ROOT / "datagen" / "practice_src"
PRACTICE_OUT = ROOT / "eval" / "labels" / "calibration"
PRACTICE_FORMATS = {"P001": "pdf_single_column", "P002": "docx_single_column", "P003": "pdf_two_column"}

FONT_DIR = Path("/System/Library/Fonts/Supplemental")
FIXED_TIME = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
DOC_TITLE = "Curriculum Vitae"
ACCENT = "#1F4E79"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
EMPLOYMENT_LABEL = {"internship": "Internship", "part_time": "Part-time", "freelance": "Freelance"}

log = logging.getLogger("render")


# ---------------------------------------------------------------- shared text helpers

def fmt_date(value: str) -> str:
    if value == "present":
        return "Present"
    if len(value) == 7:  # YYYY-MM
        year, month = value.split("-")
        return f"{MONTHS[int(month) - 1]} {year}"
    return value  # YYYY


def date_range(item: dict[str, Any]) -> str:
    start, end = fmt_date(str(item["start"])), fmt_date(str(item["end"]))
    return start if start == end else f"{start} – {end}"


def role_title(job: dict[str, Any]) -> str:
    label = EMPLOYMENT_LABEL.get(job.get("employment_type", ""))
    return f"{job['title']} ({label})" if label else job["title"]


def contact_line(cv: dict[str, Any]) -> str:
    c = cv["contact"]
    return " · ".join([c["location"], c["email"], c["phone"], *c.get("links", [])])


def personal_lines(cv: dict[str, Any]) -> list[str]:
    p = cv.get("personal_details") or {}
    labels = {"date_of_birth": "Date of birth", "nationality": "Nationality", "marital_status": "Marital status"}
    return [f"{labels[k]}: {p[k]}" for k in labels if k in p]


def skill_lines(cv: dict[str, Any]) -> list[tuple[str, str]]:
    return [(group, ", ".join(items)) for group, items in (cv.get("skills") or {}).items()]


def edu_line(e: dict[str, Any]) -> str:
    return f"{e['degree']}, {e['institution']} ({date_range(e)})"


# ---------------------------------------------------------------- PDF

# Arial on macOS renders the benchmark files. Liberation Sans has the same metrics, so Linux (CI)
# gets the same line breaks and text, but not the same bytes.
FONT_CANDIDATES = [
    (FONT_DIR / "Arial.ttf", FONT_DIR / "Arial Bold.ttf"),
    (Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
     Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")),
]


def register_fonts() -> None:
    fonts = next((pair for pair in FONT_CANDIDATES if all(p.is_file() for p in pair)), None)
    if fonts is None:
        raise FileNotFoundError("no CV font found: needs Arial (macOS) or Liberation Sans (apt install fonts-liberation)")
    pdfmetrics.registerFont(TTFont("CV", str(fonts[0])))
    pdfmetrics.registerFont(TTFont("CV-Bold", str(fonts[1])))
    pdfmetrics.registerFontFamily("CV", normal="CV", bold="CV-Bold", italic="CV", boldItalic="CV-Bold")


STYLES = {
    "name": ParagraphStyle("name", fontName="CV-Bold", fontSize=17, leading=21, textColor=colors.HexColor(ACCENT)),
    "headline": ParagraphStyle("headline", fontName="CV", fontSize=10.5, leading=14),
    "contact": ParagraphStyle("contact", fontName="CV", fontSize=8.5, leading=11, textColor=colors.HexColor("#444444")),
    "h": ParagraphStyle("h", fontName="CV-Bold", fontSize=11, leading=14, spaceBefore=8, spaceAfter=3,
                        textColor=colors.HexColor(ACCENT)),
    "role": ParagraphStyle("role", fontName="CV-Bold", fontSize=9.8, leading=12.5, spaceBefore=4),
    "meta": ParagraphStyle("meta", fontName="CV", fontSize=8.5, leading=11, textColor=colors.HexColor("#555555")),
    "body": ParagraphStyle("body", fontName="CV", fontSize=9.3, leading=12.2),
    "small": ParagraphStyle("small", fontName="CV", fontSize=8.6, leading=11.2),
}


def P(text: str, style: str = "body") -> Paragraph:
    return Paragraph(escape(text), STYLES[style])


def bullets(items: list[str], style: str = "body") -> ListFlowable:
    return ListFlowable([ListItem(P(t, style), leftIndent=10) for t in items],
                        bulletType="bullet", start="•", leftIndent=10, bulletFontName="CV")


def header_flow(cv: dict[str, Any], with_contact: bool = True) -> list[Any]:
    flow: list[Any] = [P(cv["name"], "name"), P(cv["headline"], "headline")]
    if with_contact:
        flow.append(P(contact_line(cv), "contact"))
    return flow + [Spacer(1, 4)]


def experience_flow(cv: dict[str, Any]) -> list[Any]:
    flow: list[Any] = [P("Experience", "h")]
    for job in cv.get("experience", []):
        flow.append(KeepTogether([
            P(f"{role_title(job)} — {job['company']}", "role"),
            P(f"{job['location']} · {date_range(job)}", "meta"),
            bullets(job["bullets"]),
        ]))
    return flow


def projects_flow(cv: dict[str, Any]) -> list[Any]:
    if not cv.get("projects"):
        return []
    return [P("Projects", "h"), bullets([f"{p['name']}: {p['description']}" for p in cv["projects"]])]


def education_flow(cv: dict[str, Any], style: str = "body") -> list[Any]:
    flow: list[Any] = [P("Education", "h")]
    for e in cv.get("education", []):
        flow.append(P(edu_line(e), style))
        if e.get("details"):
            flow.append(P(e["details"], "meta"))
    return flow


def misc_flow(cv: dict[str, Any], style: str = "body") -> list[Any]:
    flow: list[Any] = []
    if cv.get("certifications"):
        flow += [P("Certifications", "h"), bullets(cv["certifications"], style)]
    flow += [P("Skills", "h")] + [P(f"{g}: {items}", style) for g, items in skill_lines(cv)]
    if cv.get("languages"):
        flow += [P("Languages", "h"), P(", ".join(cv["languages"]), style)]
    if personal_lines(cv):
        flow += [P("Personal details", "h")] + [P(line, style) for line in personal_lines(cv)]
    return flow


def pdf_single_column(cv: dict[str, Any]) -> list[Any]:
    return (header_flow(cv) + [P("Summary", "h"), P(cv["summary"].strip())] + experience_flow(cv)
            + projects_flow(cv) + education_flow(cv) + misc_flow(cv))


def pdf_two_column(cv: dict[str, Any]) -> list[Any]:
    c = cv["contact"]
    sidebar: list[Any] = [P("Contact", "h"),
                          *[P(v, "small") for v in (c["location"], c["email"], c["phone"], *c.get("links", []))]]
    sidebar += education_flow(cv, "small") + misc_flow(cv, "small")
    main = ([P("Summary", "h"), P(cv["summary"].strip())] + experience_flow(cv) + projects_flow(cv))
    return (header_flow(cv, with_contact=False) + [FrameBreak()] + sidebar + [FrameBreak(), NextPageTemplate("later")]
            + main)


def pdf_table(cv: dict[str, Any]) -> list[Any]:
    grid = TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                       ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#CCCCCC")),
                       ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 2)])

    def table(rows: list[list[Any]]) -> Table:
        t = Table(rows, colWidths=[38 * mm, 136 * mm])
        t.setStyle(grid)
        return t

    flow = header_flow(cv) + [P("Summary", "h"), P(cv["summary"].strip()), P("Experience", "h")]
    flow.append(table([[P(date_range(j), "meta"),
                        [P(f"{role_title(j)} — {j['company']}", "role"), P(j["location"], "meta"), bullets(j["bullets"])]]
                       for j in cv.get("experience", [])]))
    if cv.get("projects"):
        flow += [P("Projects", "h"), table([[P(p["name"], "role"), P(p["description"])] for p in cv["projects"]])]
    flow += [P("Education", "h"),
             table([[P(date_range(e), "meta"),
                     [P(f"{e['degree']}, {e['institution']}")] + ([P(e["details"], "meta")] if e.get("details") else [])]
                    for e in cv.get("education", [])])]
    if cv.get("certifications"):
        flow += [P("Certifications", "h"), bullets(cv["certifications"])]
    flow += [P("Skills", "h"), table([[P(g, "role"), P(items)] for g, items in skill_lines(cv)])]
    if cv.get("languages"):
        flow += [P("Languages", "h"), P(", ".join(cv["languages"]))]
    if personal_lines(cv):
        flow += [P("Personal details", "h")] + [P(line) for line in personal_lines(cv)]
    return flow


def build_pdf(cv: dict[str, Any], layout: str, out: Path) -> None:
    margin = 16 * mm
    width, height = A4
    full = Frame(margin, margin, width - 2 * margin, height - 2 * margin, id="full")
    doc = BaseDocTemplate(str(out), pagesize=A4, title=DOC_TITLE, author="", subject="", creator="",
                          keywords="", leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin)
    if layout == "two_column":
        header_h = 26 * mm
        side_w = 58 * mm
        body_h = height - 2 * margin - header_h
        first = PageTemplate(id="first", frames=[
            Frame(margin, height - margin - header_h, width - 2 * margin, header_h, id="header"),
            Frame(margin, margin, side_w, body_h, id="sidebar"),
            Frame(margin + side_w + 6 * mm, margin, width - 2 * margin - side_w - 6 * mm, body_h, id="main"),
        ])
        doc.addPageTemplates([first, PageTemplate(id="later", frames=[full])])
        story = pdf_two_column(cv)
    else:
        doc.addPageTemplates([PageTemplate(id="later", frames=[full])])
        story = pdf_single_column(cv) if layout == "single_column" else pdf_table(cv)
    doc.build(story)


# ---------------------------------------------------------------- DOCX

def docx_base() -> Document:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)
    props = doc.core_properties
    props.title, props.author, props.last_modified_by = DOC_TITLE, "", ""
    props.comments, props.subject, props.keywords, props.category = "", "", "", ""
    props.created = props.modified = FIXED_TIME.replace(tzinfo=None)
    props.revision = 1
    return doc


def docx_heading(container: Any, text: str, size: float = 12) -> None:
    run = container.add_paragraph().add_run(text)
    run.bold = True
    run.font.size = Pt(size)
    run.font.color.rgb = RGBColor.from_string(ACCENT.lstrip("#"))


def docx_text(container: Any, text: str, bold: bool = False, size: float | None = None) -> None:
    run = container.add_paragraph().add_run(text)
    run.bold = bold
    if size:
        run.font.size = Pt(size)


def docx_bullets(container: Any, items: list[str]) -> None:
    for item in items:
        container.add_paragraph(item, style="List Bullet")


def docx_sections(cv: dict[str, Any]) -> list[tuple[str, list[tuple[str, Any]]]]:
    """Content as (section, [(kind, payload)]) so both DOCX layouts share it."""
    exp: list[tuple[str, Any]] = []
    for j in cv.get("experience", []):
        exp += [("bold", f"{role_title(j)} — {j['company']}"), ("text", f"{j['location']} · {date_range(j)}"),
                ("bullets", j["bullets"])]
    edu: list[tuple[str, Any]] = []
    for e in cv.get("education", []):
        edu.append(("text", edu_line(e)))
        if e.get("details"):
            edu.append(("text", e["details"]))
    sections = [("Summary", [("text", cv["summary"].strip())]), ("Experience", exp)]
    if cv.get("projects"):
        sections.append(("Projects", [("bullets", [f"{p['name']}: {p['description']}" for p in cv["projects"]])]))
    sections.append(("Education", edu))
    if cv.get("certifications"):
        sections.append(("Certifications", [("bullets", cv["certifications"])]))
    sections.append(("Skills", [("text", f"{g}: {items}") for g, items in skill_lines(cv)]))
    if cv.get("languages"):
        sections.append(("Languages", [("text", ", ".join(cv["languages"]))]))
    if personal_lines(cv):
        sections.append(("Personal details", [("text", line) for line in personal_lines(cv)]))
    return sections


def docx_fill(container: Any, blocks: list[tuple[str, Any]]) -> None:
    for kind, payload in blocks:
        if kind == "bullets":
            docx_bullets(container, payload)
        else:
            docx_text(container, payload, bold=(kind == "bold"))


def build_docx(cv: dict[str, Any], layout: str, out: Path) -> None:
    doc = docx_base()
    docx_heading(doc, cv["name"], 18)
    docx_text(doc, cv["headline"], size=11)
    docx_text(doc, contact_line(cv), size=9)
    if layout == "single_column":
        for title, blocks in docx_sections(cv):
            docx_heading(doc, title)
            docx_fill(doc, blocks)
    else:  # table: section label | content
        sections = docx_sections(cv)
        table = doc.add_table(rows=len(sections), cols=2)
        table.style = "Table Grid"
        for row, (title, blocks) in zip(table.rows, sections):
            label, body = row.cells
            label.paragraphs[0].add_run(title).bold = True
            body._tc.remove(body.paragraphs[0]._p)  # drop the empty default paragraph
            docx_fill(body, blocks)
    buf = io.BytesIO()
    doc.save(buf)
    out.write_bytes(normalise_zip(buf.getvalue()))


def normalise_zip(data: bytes) -> bytes:
    """Rewrite a DOCX zip with fixed entry timestamps so output is byte-for-byte reproducible."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in sorted(src.namelist()):
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME.timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            dst.writestr(info, src.read(name))
    return out.getvalue()


# ---------------------------------------------------------------- main

def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    rl_config.invariant = 1  # fixed PDF IDs and timestamps
    register_fonts()

    practice = "--practice" in argv
    argv = [a for a in argv if a != "--practice"]
    if practice:  # calibration CVs: files and manifest paths relative to the calibration folder
        formats = PRACTICE_FORMATS
        src_dir, out_dir, manifest, prefix = PRACTICE_SRC, PRACTICE_OUT, PRACTICE_OUT / "MANIFEST.csv", ""
    else:
        with ASSIGNMENT.open() as f:
            formats = {r["cv_id"]: r["format"] for r in csv.DictReader(f)}
        src_dir, out_dir, manifest, prefix = SRC_DIR, OUT_DIR, MANIFEST, "cvs/"
    out_dir.mkdir(parents=True, exist_ok=True)

    wanted = set(argv) or set(formats)
    rendered: list[dict[str, str]] = []
    failed = 0

    for cv_id in sorted(formats):
        fmt, layout = formats[cv_id].split("_", 1)
        out = out_dir / f"{cv_id}.{fmt}"
        row = {"cv_id": cv_id, "file": f"{prefix}{out.name}", "format": fmt, "layout": layout}
        if cv_id not in wanted:
            # Not rebuilt this run: keep it listed only if its file is actually there.
            if out.is_file():
                rendered.append(row)
            else:
                log.warning("⚠️  %s has no file and was not rendered; left out of the manifest", cv_id)
            continue
        try:
            cv = yaml.safe_load((src_dir / f"{cv_id}.yaml").read_text(encoding="utf-8"))
            for stale in out_dir.glob(f"{cv_id}.*"):
                if stale != out:
                    stale.unlink()
            (build_pdf if fmt == "pdf" else build_docx)(cv, layout, out)
            log.info("✅ %s -> %s (%s)", cv_id, out.relative_to(ROOT), layout)
            rendered.append(row)  # only CVs with a real file go into the manifest
        except Exception:  # noqa: BLE001 - report and continue with the next CV
            log.exception("❌ %s failed; left out of the manifest", cv_id)
            out.unlink(missing_ok=True)  # never leave a half-written file behind
            failed += 1

    with manifest.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["cv_id", "file", "format", "layout"])
        w.writeheader()
        w.writerows(rendered)
    log.info("\n%d rendered, %d failed; manifest: %s", len(wanted) - failed, failed, manifest.relative_to(ROOT))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
