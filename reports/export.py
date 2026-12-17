from __future__ import annotations

import io

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

from agent.narrator import SIGNAL_LABEL, key_facts
from analytics.config import SYNTHETIC_BANNER

LIMITATIONS = [
    "Synthetic data for demonstration only; no real taxpayer is represented.",
    "Invoice value is a proxy for demand and supply; it is not output, capacity or profit.",
    "Growth in invoice value can reflect price changes or circular invoicing; compare invoice counts and buyer "
    "numbers before drawing conclusions.",
    "Seller presence counts sellers that issued invoices, not firms able to supply.",
    "Cells with too few buyers or sellers, or dominated by a few sellers, are suppressed and never shown as zero.",
    "Findings are screening hypotheses for human review, not policy, investment or enforcement decisions.",
]


def brief_context(run, review: dict) -> dict:
    status = review.get("status", "Draft")
    outcome_title = {"ANSWERED": "Screening brief", "NO_CANDIDATES": "Screening brief: no qualifying segment",
                     "REFUSED": "Request declined", "CLARIFY": "Clarification needed", "ERROR": "Run failed"}
    narrative = run.narrative or {}
    return {"title": outcome_title.get(run.outcome, "Screening brief"), "status": status,
            "opinion": review.get("opinion", ""), "reviewer": review.get("reviewer", ""),
            "reviewed_at": review.get("updated_at", ""), "limitations": LIMITATIONS, "banner": SYNTHETIC_BANNER,
            "summary": narrative.get("summary", run.message), "next_steps": narrative.get("next_steps", []),
            "narrative_findings": narrative.get("findings", [])}


def _heading(doc, text: str, size: int, color=(0x01, 0x52, 0x93), center: bool = False) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(size)
    r.font.color.rgb = RGBColor(*color)
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER


def brief_docx(run, review: dict) -> bytes:
    b = brief_context(run, review)
    doc = Document()
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    sec.top_margin, sec.bottom_margin, sec.left_margin, sec.right_margin = Cm(3.7), Cm(3.5), Cm(2.8), Cm(2.6)
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    _heading(doc, b["banner"], 9, (0xB4, 0x5F, 0x06), center=True)
    _heading(doc, "VATOpportunity Agent", 20, center=True)
    _heading(doc, b["title"], 14, (0x33, 0x33, 0x33), center=True)
    meta = doc.add_table(rows=0, cols=2)
    meta.style = "Table Grid"
    for k, v in [("Run ID", run.run_id), ("Created", run.created_at), ("Question", run.question),
                 ("Dataset version", run.dataset_version), ("Metric version", run.metric_version),
                 ("Planner", run.plan_source or "policy guard"), ("Model", run.model),
                 ("Review status", b["status"])]:
        cells = meta.add_row().cells
        cells[0].text, cells[1].text = k, str(v)
    _heading(doc, "1. Conclusion", 13)
    doc.add_paragraph(b["summary"])
    if run.findings:
        _heading(doc, "2. Findings (values computed by code from evidence)", 13)
        table = doc.add_table(rows=1, cols=3)
        table.style = "Table Grid"
        hdr = table.rows[0].cells
        hdr[0].text, hdr[1].text, hdr[2].text = "Segment", "Signals and verified values", "Evidence IDs"
        for f in run.findings:
            row = table.add_row().cells
            row[0].text = f["label"]
            row[1].text = "\n".join(f"{SIGNAL_LABEL.get(e.tool, e.tool)}: " + "; ".join(key_facts(e))
                                    for e in f["evidence"])
            row[2].text = "\n".join(e.evidence_id for e in f["evidence"])
    if b["next_steps"]:
        _heading(doc, "3. Suggested corroboration", 13)
        for s in b["next_steps"]:
            doc.add_paragraph(s, style="List Bullet")
    _heading(doc, "4. Limitations", 13)
    for s in b["limitations"]:
        doc.add_paragraph(s, style="List Bullet")
    _heading(doc, "5. Provenance", 13)
    for step in run.trace:
        doc.add_paragraph(f"{step['state']} [{step['status']}] {step['detail']}", style="List Number")
    ver = run.verification or {}
    if ver:
        doc.add_paragraph(f"Verification: {ver.get('checked_metrics', 0)} metrics recomputed, "
                          f"{ver.get('independent_checks', 0)} independent checks, "
                          f"{len(ver.get('issues', []))} issue(s)."
                          + (f" The local model's explanation failed the claim check "
                             f"({len(ver['narrative_issues'])} issue(s)) and was replaced by code-generated text."
                             if ver.get("narrative_issues") else ""))
    _heading(doc, "6. Reviewer opinion", 13)
    doc.add_paragraph(b["opinion"] or "(no opinion recorded)")
    if b["reviewer"]:
        doc.add_paragraph(f"Status: {b['status']} · {b['reviewer']} · {b['reviewed_at']}")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
