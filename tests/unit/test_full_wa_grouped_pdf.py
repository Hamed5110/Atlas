"""Full WhatsApp PDF: group bands + Code/Name/Date/…/Report to columns."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO

from pypdf import PdfReader

from airfare_management.application.tt_attendance_report import (
    FULL_WA_PDF_COLUMNS,
    build_full_wa_grouped_pdf,
    full_wa_report_row,
)
from airfare_management.application.tt_wa_text_report import ReportLine, split_lines_by_group
from airfare_management.infrastructure.documents import PDF_CREATOR


def test_full_wa_columns_match_operator_layout():
    assert FULL_WA_PDF_COLUMNS == (
        "Code",
        "Employee name",
        "Date",
        "Day",
        "Time in",
        "Time out",
        "Late",
        "Status",
        "Report to",
    )


def test_grouped_pdf_has_subsection_bands_and_columns():
    work = date(2026, 11, 30)
    groups = [
        (
            "ATLAS FACTORY",
            [
                full_wa_report_row(
                    employee_code="0001",
                    employee_name="Ali",
                    work_date=work,
                    first_in=datetime(2026, 11, 30, 7, 55),
                    last_out=datetime(2026, 11, 30, 16, 5),
                    late_minutes=0,
                    status="Present",
                    reporting_to="Boss A",
                )
            ],
        ),
        (
            "COTTING",
            [
                full_wa_report_row(
                    employee_code="0004",
                    employee_name="HARNEK SINGH",
                    work_date=work,
                    status="On Leave",
                    reporting_to="Boss B",
                )
            ],
        ),
    ]
    pdf = build_full_wa_grouped_pdf(
        title="Full Attendance Report",
        company_name="Atlas",
        groups=groups,
        date_from=work,
    )
    assert pdf.startswith(b"%PDF")
    assert PDF_CREATOR.encode() in pdf
    text = "\n".join((p.extract_text() or "") for p in PdfReader(BytesIO(pdf)).pages)
    assert "ATLAS FACTORY" in text
    assert "COTTING" in text
    assert "0004" in text
    assert "HARNEK" in text or "SINGH" in text
    assert "Code" in text
    assert "Employee name" in text or "Employee" in text
    assert "Report to" in text or "Report" in text


def test_split_lines_by_group_subsection_and_manager():
    lines = [
        ReportLine(
            employee_id="1",
            name="A",
            code="0001",
            kind="normal",
            sub_section="FACTORY",
            manager="Boss A",
            status="Present",
        ),
        ReportLine(
            employee_id="2",
            name="B",
            code="0002",
            kind="normal",
            sub_section="COTTING",
            manager="Boss A",
            status="Present",
        ),
        ReportLine(
            employee_id="3",
            name="C",
            code="0003",
            kind="late",
            sub_section="FACTORY",
            manager="Boss B",
            status="Late",
        ),
    ]
    by_sub = split_lines_by_group(lines, group_by="subsection")
    assert [g for g, _ in by_sub] == ["COTTING", "FACTORY"]
    by_rm = split_lines_by_group(lines, group_by="reporting_manager")
    assert [g for g, _ in by_rm] == ["Boss A", "Boss B"]
    by_emp = split_lines_by_group(lines, group_by="employee")
    assert len(by_emp) == 1 and by_emp[0][0] == ""
    assert [ln.code for ln in by_emp[0][1]] == ["0001", "0002", "0003"]
