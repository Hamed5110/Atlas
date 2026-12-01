"""HCM attendance report columns + WA PDF gates (no Emp Department)."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO

import pytest

from airfare_management.application.tt_attendance_report import (
    FORBIDDEN_COLUMNS,
    HCM_ATTENDANCE_COLUMNS,
    LATE_PDF_COLUMNS,
    attendance_report_row,
    build_hcm_attendance_pdf,
    build_late_alert_pdf,
    caption_for_digest,
    late_report_row,
    repair_attendance_report_contract,
)
from airfare_management.whatsapp.gates import AttachmentGateError, validate_attachment_bytes


def test_no_emp_department_in_contracts():
    assert "Emp Department" not in LATE_PDF_COLUMNS
    assert "Emp Department" not in HCM_ATTENDANCE_COLUMNS
    for c in list(LATE_PDF_COLUMNS) + list(HCM_ATTENDANCE_COLUMNS):
        assert c not in FORBIDDEN_COLUMNS


def test_late_report_row_layout():
    row = late_report_row(
        employee_name="Ali",
        employee_code="1001",
        work_date=date(2026, 9, 14),
        first_in=datetime(2026, 9, 14, 7, 42),
        late_minutes=32,
        reporting_to="Manager One",
        department="Production",
        sub_section="Casting",
        nationality="Bahraini",
        status="Late",
        emp_department="SHOULD_IGNORE",
    )
    assert row[0] == "Ali"
    assert "SHOULD_IGNORE" not in row
    assert len(row) == len(LATE_PDF_COLUMNS)
    assert "Sub section" in LATE_PDF_COLUMNS
    assert "Sub section" in HCM_ATTENDANCE_COLUMNS
    assert row[6] == "Late"
    assert row[8] == "Production"
    assert row[9] == "Casting"
    assert row[10] == "Bahraini"
    assert row[2] == "14/09/2026"


def test_hcm_attendance_row_and_pdf():
    rows = [
        attendance_report_row(
            employee_name="A",
            employee_code="1",
            work_date=date(2026, 9, 14),
            shift_code="001",
            first_in=datetime(2026, 9, 14, 7, 50),
            last_out=datetime(2026, 9, 14, 16, 5),
            late_minutes=20,
            status="Late",
            reporting_to="RM",
            department="Ops",
            nationality="IN",
        )
    ]
    assert len(rows[0]) == len(HCM_ATTENDANCE_COLUMNS)
    pdf = build_hcm_attendance_pdf(
        title="HCM Attendance Date-Wise Report",
        company_name="Atlas Aluminum",
        rows=rows,
        date_from=date(2026, 9, 14),
    )
    assert pdf.startswith(b"%PDF")
    gate = validate_attachment_bytes(
        pdf, filename="hcm-attendance.pdf", declared_mime="application/pdf", max_bytes=5_000_000
    )
    assert gate.mediatype == "document"


def test_late_pdf_gate():
    pdf = build_late_alert_pdf(
        title="Late",
        company_name="Atlas",
        rows=[
            late_report_row(
                employee_name="B",
                employee_code="2",
                work_date=date(2026, 9, 14),
                first_in=None,
                late_minutes=0,
                reporting_to="RM",
                department="Ops",
                status="Absent",
            )
        ],
        work_date=date(2026, 9, 14),
    )
    assert pdf.startswith(b"%PDF")


def test_xlsx_blocked_on_whatsapp_gate():
    fake = b"PK\x03\x04fake-xlsx"
    with pytest.raises(AttachmentGateError):
        validate_attachment_bytes(
            fake,
            filename="late.xlsx",
            declared_mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            max_bytes=5_000_000,
        )


def test_caption_and_self_repair():
    cap = caption_for_digest(
        role="hr", alert_type="late", work_date=date(2026, 9, 14), count=2, company_name="Atlas"
    )
    assert "2 record" in cap
    resolved = caption_for_digest(
        role="hr",
        alert_type="resolved",
        work_date=date(2026, 9, 14),
        count=12,
        company_name="Atlas",
    )
    assert "Resolved" in resolved
    assert "12 record" in resolved
    assert repair_attendance_report_contract()["ok"] is True


def test_dispatch_source_no_per_employee_resolved_text():
    """Guard: resolved is one digest per recipient (manager team / HR), never N per-employee bodies."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src/airfare_management/application/tt_alert_dispatch.py"
    text = src.read_text(encoding="utf-8")
    assert 'template_key": "tt_resolved"' not in text
    assert 'send_wave("resolved", "both", resolved)' in text
    assert "no_punch_reported" in text
    assert "recipient_role.in_((\"rm\", \"hr\"))" not in text


def test_pdf_date_column_does_not_wrap_redteam():
    """Red-team: date must stay one line (operator: 15-09-202 / 6)."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import Paragraph, Preformatted, Table
    from pypdf import PdfReader

    from airfare_management.infrastructure.documents import (
        PDF_CREATOR,
        PDF_LAYOUT_VERSION,
        _pdf_date_cell_text,
        _pdf_fit_col_widths,
        _pdf_min_col_width,
        _pdf_nowrap_col,
        build_pdf_report,
    )

    assert _pdf_nowrap_col("Date") is True
    assert _pdf_date_cell_text("15-09-2026") == "15/09/2026"
    assert "-" not in _pdf_date_cell_text("15-09-2026")
    assert PDF_LAYOUT_VERSION == "V3-ONELINE-DATE"

    min_w = _pdf_min_col_width("Date", 9)
    need = stringWidth("00/00/0000", "Helvetica", 9) + 32
    assert min_w >= need - 0.01

    cols = list(LATE_PDF_COLUMNS)
    date_idx = cols.index("Date")
    page_w, _ = landscape(A4)
    usable = page_w - 20 * mm
    widths = _pdf_fit_col_widths(cols, usable, 9)
    assert widths[date_idx] + 0.01 >= min_w, f"Date crushed: {widths[date_idx]} < {min_w}"
    date_text_w = stringWidth("15/09/2026", "Helvetica", 9)
    assert widths[date_idx] - 8.0 + 0.01 >= date_text_w

    styles = getSampleStyleSheet()
    sty = ParagraphStyle(
        "t", parent=styles["Normal"], fontName="Helvetica", fontSize=9, leading=11, splitLongWords=1
    )
    tight = stringWidth("15-09-2026", "Helvetica", 9) - 2
    ascii_p = Paragraph("15-09-2026", sty)
    _aw, ah = ascii_p.wrap(tight, 200)
    assert ah > 14, "sanity: Paragraph must wrap when forced tight"

    pre_sty = ParagraphStyle(
        "pre", parent=styles["Normal"], fontName="Helvetica", fontSize=9, leading=11
    )
    pre = Preformatted("15/09/2026", pre_sty)
    _pw, ph = pre.wrap(tight, 200)
    assert ph <= 14, f"Preformatted grew (wrapped): {ph}"

    rows = [
        late_report_row(
            employee_name="Very Long Employee Name That Would Steal Width",
            employee_code="0111",
            work_date=date(2026, 9, 15),
            first_in=datetime(2026, 9, 15, 6, 56),
            late_minutes=0,
            reporting_to="Very Long Reporting Manager Name Here",
            department="Production Department Extra",
            nationality="IN",
            status="Missing Punch",
        )
        for _ in range(8)
    ]
    assert rows[0][date_idx] == "15/09/2026"

    body = []
    for row in rows:
        cells = list(row)
        cells[date_idx] = Preformatted(_pdf_date_cell_text(cells[date_idx]), pre_sty)
        body.append(cells)
    data = [list(cols)] + body
    table = Table(data, colWidths=widths, repeatRows=1)
    table.wrap(usable, 2000)
    for i, rh in enumerate(table._rowHeights[1:], start=1):
        assert rh <= 22.0, f"row {i} height {rh} suggests Date wrapped"

    pdf = build_late_alert_pdf(
        title="TEST Late Attendance (HR)",
        company_name="Atlas Aluminum",
        rows=rows,
        work_date=date(2026, 9, 15),
    )
    assert pdf.startswith(b"%PDF")
    assert PDF_CREATOR.encode() in pdf
    text = "\n".join((p.extract_text() or "") for p in PdfReader(BytesIO(pdf)).pages)
    assert "15/09/2026" in text, f"expected slash date: {text[:500]!r}"
    assert "15-09-202\n6" not in text
    assert "15/09/202\n6" not in text

    hcm_rows = [
        attendance_report_row(
            employee_name="A",
            employee_code="1",
            work_date=date(2026, 9, 15),
            shift_code="001",
            first_in=datetime(2026, 9, 15, 7, 50),
            last_out=datetime(2026, 9, 15, 16, 5),
            late_minutes=20,
            status="Late",
            reporting_to="RM",
            department="Ops",
            nationality="IN",
        )
    ]
    hcm_pdf = build_hcm_attendance_pdf(
        title="HCM Attendance Date-Wise Report",
        company_name="Atlas Aluminum",
        rows=hcm_rows,
        date_from=date(2026, 9, 15),
    )
    assert hcm_pdf.startswith(b"%PDF")
    generic = build_pdf_report("T", cols, rows, company_name="Atlas")
    assert generic.startswith(b"%PDF")
    assert PDF_CREATOR.encode() in generic


def test_subprocess_late_pdf_fresh_is_v3():
    """Red-team: subprocess renderer always yields V3 fingerprint + slash date."""
    from pypdf import PdfReader

    from airfare_management.application.tt_wa_pdf_artifacts import (
        PdfLayoutError,
        assert_v3_pdf,
        render_late_alert_pdf_fresh,
    )
    from airfare_management.infrastructure.documents import PDF_CREATOR

    rows = [
        late_report_row(
            employee_name="HASAN ABDULLA MAHMOOD",
            employee_code="0001",
            work_date=date(2026, 9, 15),
            first_in=datetime(2026, 9, 15, 7, 42),
            late_minutes=32,
            reporting_to="",
            department="Atlas Transfer 1",
            nationality="BAHRAINI",
            status="Late",
        )
    ]
    pdf = render_late_alert_pdf_fresh(
        title="TEST Late Attendance (HR)",
        company_name="Atlas Aluminum",
        rows=rows,
        work_date=date(2026, 9, 15),
    )
    assert_v3_pdf(pdf)
    assert PDF_CREATOR.encode() in pdf
    text = "\n".join((p.extract_text() or "") for p in PdfReader(BytesIO(pdf)).pages)
    assert "15/09/2026" in text
    assert "15-09-202\n6" not in text

    with pytest.raises(PdfLayoutError):
        assert_v3_pdf(b"%PDF-1.4 fake without fingerprint")
