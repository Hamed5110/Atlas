"""Manual Late / Absent / Normal WhatsApp digests + extra number parsing."""

from __future__ import annotations

from datetime import date, datetime

from airfare_management.application.time_tracking_service import (
    parse_extra_whatsapp_numbers,
    serialize_extra_whatsapp_numbers,
)
from airfare_management.application.tt_wa_text_report import ReportLine, format_line, format_hr_report


def test_parse_extra_whatsapp_numbers_unique_digits():
    raw = "97311111111\n+973 22-222-222\n97311111111\n,97333333333;"
    assert parse_extra_whatsapp_numbers(raw) == [
        "97311111111",
        "97322222222",
        "97333333333",
    ]
    assert serialize_extra_whatsapp_numbers(raw) == "97311111111\n97322222222\n97333333333"


def test_format_line_absent_and_normal():
    absent = ReportLine(
        employee_id="1",
        name="Ali",
        code="1001",
        kind="absent",
        shift_start="08:00",
    )
    assert "absent" in format_line(absent).lower() or "no punch" in format_line(absent).lower()
    normal = ReportLine(
        employee_id="2",
        name="Sara",
        code="1002",
        kind="normal",
        shift_start="08:00",
        first_in=datetime(2026, 11, 29, 8, 5),
    )
    assert "present" in format_line(normal).lower() or "08:05" in format_line(normal)


def test_hr_digest_titles():
    lines = [
        ReportLine(
            employee_id="1",
            name="Ali",
            code="1001",
            kind="late",
            shift_start="08:00",
            first_in=datetime(2026, 11, 29, 8, 30),
            late_minutes=30,
            manager="Boss",
        )
    ]
    text = format_hr_report(
        alert_type="digest_late",
        work_date=date(2026, 11, 29),
        lines=lines,
        managers_sent={"Boss"},
        late_after=15,
        company_name="Atlas",
    )
    assert "Late report" in text
    assert "Ali" in text


def test_attendance_pdf_filename_from_to():
    from datetime import date

    from airfare_management.application.tt_alert_dispatch import (
        WA_PDF_CAPTION,
        attendance_pdf_filename,
    )

    assert (
        attendance_pdf_filename(date(2026, 11, 28), date(2026, 11, 30))
        == "attendance from 28-11-2026 to 30-11-2026.pdf"
    )
    assert (
        attendance_pdf_filename(date(2026, 11, 30))
        == "attendance from 30-11-2026 to 30-11-2026.pdf"
    )
    assert WA_PDF_CAPTION == "Auto message send by HR"


def test_digest_status_map_is_exclusive_per_report():
    from airfare_management.application.tt_alert_dispatch import (
        DIGEST_REPORT_KINDS,
        DIGEST_STATUS_MAP,
        _normalize_digest_kind,
        _wanted_digest_kinds,
    )

    assert DIGEST_REPORT_KINDS == ("late", "absent", "present", "full")
    assert DIGEST_STATUS_MAP["late"] == ("Late",)
    assert DIGEST_STATUS_MAP["absent"] == ("Absent",)
    assert DIGEST_STATUS_MAP["present"] == ("Present",)
    assert DIGEST_STATUS_MAP["full"] is None
    assert _normalize_digest_kind("normal") == "present"
    assert _wanted_digest_kinds(["late", "normal", "present"]) == ["late", "present"]


def test_full_report_serial_starts_at_0001_by_sub_section():
    from airfare_management.application.tt_alert_dispatch import DIGEST_REPORT_KINDS as kinds

    assert "full" in kinds
    assert "present" in kinds
    lines = [
        ReportLine(
            employee_id="1",
            name="Zed",
            code="0099",
            kind="absent",
            status="Absent",
            sub_section="MAIN OFFICE",
            manager="Boss",
            manager_code="0001",
        ),
        ReportLine(
            employee_id="2",
            name="Ann",
            code="0002",
            kind="normal",
            status="Present",
            first_in=datetime(2026, 11, 30, 8, 0),
            sub_section="MAIN OFFICE",
            manager="Boss",
            manager_code="0001",
        ),
        ReportLine(
            employee_id="3",
            name="Bob",
            code="0010",
            kind="late",
            status="Late",
            first_in=datetime(2026, 11, 30, 8, 40),
            late_minutes=40,
            sub_section="FACTORY",
            manager="Boss",
            manager_code="0001",
        ),
    ]
    text = format_hr_report(
        alert_type="digest_full",
        work_date=date(2026, 11, 30),
        lines=lines,
        managers_sent={"Boss"},
        late_after=15,
        company_name="Atlas",
    )
    assert "Full attendance report" in text
    assert "0001." in text
    assert "Sub section: FACTORY" in text
    assert "Sub section: MAIN OFFICE" in text
    # Each sub section restarts serial at 0001
    assert text.count("0001.") >= 2
    # Line manager header once per sub section (not once per employee).
    assert text.count("Line manager /") == 2


def test_full_report_caption_is_pdf_attachment():
    from airfare_management.application.tt_attendance_report import caption_for_digest

    cap = caption_for_digest(
        role="hr",
        alert_type="digest_full",
        work_date=date(2026, 11, 30),
        count=12,
        company_name="Atlas",
    )
    assert "Full attendance report" in cap
    assert "PDF attachment" in cap
    assert "12 record" in cap


def test_lm_header_once_per_sub_section_even_with_two_managers():
    lines = [
        ReportLine(
            employee_id="1",
            name="Ali",
            code="0001",
            kind="late",
            status="Late",
            first_in=datetime(2026, 11, 30, 8, 30),
            late_minutes=20,
            sub_section="MAIN OFFICE",
            manager="Boss A",
            manager_code="0100",
            shift_start="08:00",
        ),
        ReportLine(
            employee_id="2",
            name="Sara",
            code="0002",
            kind="normal",
            status="Present",
            first_in=datetime(2026, 11, 30, 8, 0),
            sub_section="MAIN OFFICE",
            manager="Boss B",
            manager_code="0200",
            shift_start="08:00",
        ),
    ]
    text = format_hr_report(
        alert_type="digest_late",
        work_date=date(2026, 11, 30),
        lines=lines,
        managers_sent={"Boss A", "Boss B"},
        late_after=15,
        company_name="Atlas",
    )
    assert text.count("*Sub section: MAIN OFFICE*") == 1
    assert text.count("Line manager /") == 1
