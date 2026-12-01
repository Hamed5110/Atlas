"""One-shot PDF layout probe for start-service.ps1 (exit 0=V3 OK, 1=stale)."""
from __future__ import annotations

from datetime import date

from airfare_management.application.tt_attendance_report import build_late_alert_pdf, late_report_row
from airfare_management.infrastructure.documents import PDF_CREATOR


def main() -> int:
    pdf = build_late_alert_pdf(
        title="PROBE",
        company_name="Atlas",
        rows=[
            late_report_row(
                employee_name="A",
                employee_code="1",
                work_date=date(2026, 9, 15),
                first_in=None,
                late_minutes=0,
                reporting_to="",
                department="",
                status="Late",
            )
        ],
        work_date=date(2026, 9, 15),
    )
    ok = PDF_CREATOR.encode() in pdf and b"15/09/2026" in pdf
    print("OK" if ok else "STALE")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
