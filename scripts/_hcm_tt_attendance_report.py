"""HCM Attendance Date-Wise report — canonical columns + PDF/xlsx row builders.

Research (2025–2026)
--------------------
- Operator sample late.xlsx (Attendance_DateWise_Report): identity + TimeIn + Late +
  Reporting To + Department + Nationality. **Emp Department removed** (duplicate of Department).
- ChecadorCumbres / PravahERP / Clockify: employee #, name, department, date, IN/OUT, late, status.
- Odoo / OCA hr_attendance_report: check-in, check-out, worked hours, department, company.
- Blogarama HCM guide: scheduled vs actual, late, status, team/department for payroll review.

Canonical algorithm
-------------------
1. Source rows from MSSQL ``tt_attendance_days`` JOIN ``employees`` (+ optional ``tt_shifts``).
2. Resolve Reporting To via ``employees.reporting_officer_id`` → manager ``full_name``.
3. Late display = minutes → ``HH:MM`` wall clock (payroll-friendly).
4. Sort: Department → Code → Date.
5. PDF for distribution / WhatsApp; XLSX for analysis (XLSX never on WhatsApp — gates).
6. Single column contract: never emit ``Emp Department``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Sequence

from airfare_management.domain.time_attendance import format_punch_hhmm
from airfare_management.infrastructure.documents import build_pdf_report

# Forbidden duplicate column (operator feedback 2026-09-14)
FORBIDDEN_COLUMNS = frozenset({"Emp Department", "EmpDepartment", "emp_department"})

# Full HCM date-wise attendance register (UI PDF / Excel / analytics)
HCM_ATTENDANCE_COLUMNS: tuple[str, ...] = (
    "Name",
    "Code",
    "Date",
    "Day",
    "Shift",
    "TimeIn",
    "TimeOut",
    "Late",
    "Status",
    "Reporting To",
    "Department",
    "Nationality",
)

# WhatsApp late digest — late.xlsx minus Emp Department (+ Status for clarity)
LATE_PDF_COLUMNS: tuple[str, ...] = (
    "Name",
    "Code",
    "Date",
    "Day",
    "TimeIn",
    "Late",
    "Status",
    "Reporting To",
    "Department",
    "Nationality",
)


def assert_no_emp_department(columns: Sequence[str]) -> None:
    bad = [c for c in columns if c in FORBIDDEN_COLUMNS or c.lower().replace(" ", "") == "empdepartment"]
    if bad:
        raise ValueError(f"Forbidden attendance column(s): {bad}")


def late_as_clock(late_minutes: int) -> str:
    m = max(0, int(late_minutes or 0))
    return f"{m // 60:02d}:{m % 60:02d}"


def attendance_report_row(
    *,
    employee_name: str,
    employee_code: str,
    work_date: date,
    shift_code: str = "",
    first_in: datetime | None = None,
    last_out: datetime | None = None,
    late_minutes: int = 0,
    status: str = "",
    reporting_to: str = "",
    department: str = "",
    nationality: str = "",
) -> list[str]:
    """One HCM date-wise row (full register)."""
    assert_no_emp_department(HCM_ATTENDANCE_COLUMNS)
    return [
        employee_name or "",
        employee_code or "",
        work_date.strftime("%d-%m-%Y"),
        work_date.strftime("%a"),
        shift_code or "",
        format_punch_hhmm(first_in) if first_in else "",
        format_punch_hhmm(last_out) if last_out else "",
        late_as_clock(late_minutes),
        status or "",
        reporting_to or "",
        department or "",
        nationality or "",
    ]


def late_report_row(
    *,
    employee_name: str,
    employee_code: str,
    work_date: date,
    first_in: datetime | None,
    late_minutes: int,
    reporting_to: str,
    department: str,
    nationality: str = "",
    status: str = "",
    emp_department: str = "",  # accepted then ignored (compat; never emitted)
    **_extra: Any,
) -> list[str]:
    """WhatsApp late digest row — Emp Department intentionally omitted."""
    _ = emp_department
    assert_no_emp_department(LATE_PDF_COLUMNS)
    return [
        employee_name or "",
        employee_code or "",
        work_date.strftime("%d-%m-%Y"),
        work_date.strftime("%a"),
        format_punch_hhmm(first_in) if first_in else "",
        late_as_clock(late_minutes),
        status or "",
        reporting_to or "",
        department or "",
        nationality or "",
    ]


def build_hcm_attendance_pdf(
    *,
    title: str,
    company_name: str,
    rows: Sequence[Sequence[Any]],
    date_from: date,
    date_to: date | None = None,
) -> bytes:
    assert_no_emp_department(HCM_ATTENDANCE_COLUMNS)
    end = date_to or date_from
    if end == date_from:
        subtitle = f"{title} · {date_from.strftime('%d-%m-%Y')}"
    else:
        subtitle = f"{title} · {date_from.strftime('%d-%m-%Y')} → {end.strftime('%d-%m-%Y')}"
    return build_pdf_report(
        subtitle,
        HCM_ATTENDANCE_COLUMNS,
        rows,
        company_name=company_name or "ATLAS HCM",
    )


def build_late_alert_pdf(
    *,
    title: str,
    company_name: str,
    rows: Sequence[Sequence[Any]],
    work_date: date,
) -> bytes:
    """Landscape PDF for WhatsApp document attachment (late digest)."""
    assert_no_emp_department(LATE_PDF_COLUMNS)
    subtitle = f"{title} · {work_date.strftime('%d-%m-%Y')}"
    return build_pdf_report(
        subtitle,
        LATE_PDF_COLUMNS,
        rows,
        company_name=company_name or "ATLAS HCM",
    )


def caption_for_digest(
    *,
    role: str,
    alert_type: str,
    work_date: date,
    count: int,
    company_name: str,
) -> str:
    scope = "your team" if role == "rm" else "all employees"
    label = {
        "late": "Late / not punched",
        "not_reported_1h": "Still not reported",
        "escalation_2h": "Escalation — no punch",
        "missing_out": "Missing clock-out",
        "test": "TEST late sample",
    }.get(alert_type, alert_type)
    who = "Reporting Manager" if role == "rm" else ("HR" if role == "hr" else role)
    return (
        f"ATLAS Attendance — {label}\n"
        f"{company_name}\n"
        f"Date: {work_date.strftime('%d/%m/%Y')}\n"
        f"To: {who} · {count} record(s) ({scope})\n"
        f"PDF attachment (HCM attendance date-wise format)."
    )


def repair_attendance_report_contract() -> dict[str, Any]:
    """Local-AI self-repair probe: fail closed if Emp Department reappears."""
    issues: list[str] = []
    for label, cols in (("HCM", HCM_ATTENDANCE_COLUMNS), ("LATE", LATE_PDF_COLUMNS)):
        try:
            assert_no_emp_department(cols)
        except ValueError as exc:
            issues.append(f"{label}: {exc}")
    if "Emp Department" in LATE_PDF_COLUMNS or "Emp Department" in HCM_ATTENDANCE_COLUMNS:
        issues.append("Emp Department present in column tuple")
    ok = not issues
    return {
        "ok": ok,
        "fix_key": "attendance_report_columns",
        "hcm_columns": list(HCM_ATTENDANCE_COLUMNS),
        "late_columns": list(LATE_PDF_COLUMNS),
        "issues": issues,
        "auto_apply": False,
        "resolution": "remove_emp_department_column" if not ok else "contract_ok",
    }
