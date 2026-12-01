"""Red-team V&V: Atlas letterhead print layout (lifecycle PDFs).

Contracts (sample letterhead + research):
  R1  No Focus chrome "Page number : N of M"
  R2  No fallback "Company · Title · Voucher" footer junk
  R3  Footer line1 = Address | CR when provided
  R4  Footer line2 = P.O.Box | Showroom | Email when provided
  R5  No watermark / background art markers
  R6  Header brand + document title present
  R7  letterhead-footer-meta mode routes away from Focus stamp
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from airfare_management.application.documents import (
    _extract_letterhead_footer_meta,
    render_pdf,
)
from airfare_management.application.hr_lifecycle import build_lifecycle_context, render_lifecycle_html


class _FileTpl:
    template_file = "documents/lifecycle/warning.html"


@pytest.fixture()
def letterhead_html(tmp_path: Path) -> str:
    # Minimal 1x1 PNG so Chromium/xhtml2pdf can resolve a logo path.
    logo = tmp_path / "logo.png"
    logo.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
        )
    )
    company = {
        "name": "Atlas Aluminum W.L.L.",
        "brand_primary": "Atlas",
        "brand_secondary": "Aluminum W.L.L.",
        "address": "Building 329T, Road 1204, Block 1012 Al Hamala, Kingdom of Bahrain",
        "cr_no": "111487-1",
        "po_box": "21808, Manama, Kingdom of Bahrain",
        "phone": "+973 1776 0579",
        "email": "reception@atlas-aluminum.com",
        "code": "ATLAS",
        "currency": "BHD",
    }
    employee = {
        "full_name": "Sample Employee",
        "code": "0010",
        "designation": "Driver",
        "department": "Operations",
    }
    params = {
        "document_date": "2026-09-23",
        "document_date_long": "23 September 2026",
        "incident_date": "2026-09-01",
        "incident_date_long": "01 September 2026",
        "incident_summary": "Late attendance",
        "warning_level": "1st Notice",
        "signatory_name": "Authorized Signatory",
        "signatory_title": "Human Resources",
        "final_notice": "false",
    }
    ctx = build_lifecycle_context(
        company=company,
        employee=employee,
        kind="warning_letter",
        params=params,
        voucher_no="WRN-26-001",
        doc_number=1,
        logo_src=str(logo),
    )
    # File-backed Jinja (no DB session needed when source=file)
    from airfare_management.application import hr_lifecycle as hl

    return hl._file_jinja.get_template(_FileTpl.template_file).render(**ctx)


def test_letterhead_meta_extracted(letterhead_html: str) -> None:
    meta = _extract_letterhead_footer_meta(letterhead_html)
    assert meta is not None
    assert "Address:" in meta["line1"]
    assert "CR: 111487-1" in meta["line1"]
    assert "P.O.Box:" in meta["line2"]
    assert "Showroom:" in meta["line2"]
    assert "Email:" in meta["line2"]
    assert "Official Warning Letter" not in meta["line2"]


def test_letterhead_pdf_red_team_vv(letterhead_html: str) -> None:
    pdf = render_pdf(letterhead_html)
    assert len(pdf) > 1000
    assert pdf[:4] == b"%PDF"

    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    # Normalize PDF text extraction quirks (soft hyphen, NBSP from TTF stamp)
    norm = (
        text.replace("\xa0", " ")
        .replace("\u00a0", " ")
        .replace("\xad", "-")
        .replace("\u00ad", "-")
    )
    norm = re.sub(r"-{2,}", "-", norm)

    # R1 — no Focus page chrome
    assert "Page number" not in norm

    # R2 — no junk fallback footer
    assert "Atlas Aluminum · Official Warning Letter · WRN-26-001" not in norm

    # R3 / R4 — sample-accurate contact band
    assert "Address:" in norm
    assert "111487-1" in norm
    assert "P.O.Box:" in norm
    assert "+973 1776 0579" in norm
    assert "reception@atlas-aluminum.com" in norm
    assert " | " in norm  # pipe separators like the sample

    # R5 — no watermark cues
    assert "watermark" not in norm.lower()

    # R6 — brand + title + ref
    assert "Atlas" in norm
    assert "Official Warning Letter" in norm or "WARNING" in norm.upper()
    assert "WRN-26-001" in norm

    # R7 — Address line must not be duplicated into mid-body junk (at most 2 Address hits)
    assert norm.count("Address:") <= 2