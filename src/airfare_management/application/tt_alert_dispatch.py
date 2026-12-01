"""Dispatch attendance WhatsApp as plain-text reports (manager team first, then HR)."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.application.tt_attendance_report import (
    build_full_wa_grouped_pdf,
    full_wa_report_row,
)
from airfare_management.application.tt_wa_text_report import (
    FULL_GROUP_BY,
    ReportLine,
    build_manager_index,
    format_hr_report,
    format_manager_report,
    split_lines_by_group,
)
from airfare_management.domain.time_attendance import (
    DEFAULT_WA_ALERT_BUFFER_MINUTES,
    NON_WORK_STATUSES,
    late_after_setting,
    should_enqueue_late_wa,
    should_enqueue_no_show_escalation,
    wa_alert_fire_at,
    wa_shift_end_fire_at,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import CompanyRow, LookupRow, new_id
from airfare_management.infrastructure.time_tracking_schema import (
    TtAlertLogRow,
    TtAlertQueueRow,
    TtAlertRuleRow,
    TtAttendanceDayRow,
    TtCompanyAlertSettingsRow,
    TtShiftRow,
)

LOGGER = logging.getLogger("airfare.tt_alert_dispatch")

# Never include these employment statuses in WhatsApp attendance digests.
_WA_EXCLUDED_EMPLOYMENT = frozenset(
    {"inactive", "terminated", "cancelled", "canceled", "exit", "resigned"}
)


def _digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _employee_eligible_for_wa(emp: EmployeeRow | None) -> bool:
    """Active, non-deleted, non-cancelled/terminated employees only."""
    if emp is None or emp.deleted_at is not None:
        return False
    if not bool(getattr(emp, "active", True)):
        return False
    status = (getattr(emp, "employment_status", None) or "active").strip().lower()
    if status in _WA_EXCLUDED_EMPLOYMENT:
        return False
    return True


def _csv_filter_parts(selected: str) -> list[str]:
    """Split Travel-Summary-style multi-select (comma / semicolon)."""
    return [p.strip() for p in (selected or "").replace(";", ",").split(",") if p.strip()]


def _master_aliases(session: Session, lookup_type: str, selected: str) -> set[str]:
    """Resolve filter value(s) from Lookups master to {code, name} (lowercased).

    Empty selected → empty set (caller treats as All).
    Comma-separated multi-select (same as Travel Summary) expands each part.
    """
    parts = _csv_filter_parts(selected)
    if not parts:
        return set()
    aliases: set[str] = set()
    for raw in parts:
        aliases.add(raw.lower())
        row = session.scalar(
            select(LookupRow).where(
                LookupRow.lookup_type == lookup_type,
                LookupRow.deleted_at.is_(None),
                (LookupRow.name == raw) | (LookupRow.code == raw),
            )
        )
        if row is not None:
            if row.name:
                aliases.add(row.name.strip().lower())
            if row.code:
                aliases.add(row.code.strip().lower())
    return aliases


def _emp_field_matches(stored: str | None, aliases: set[str]) -> bool:
    """True when no filter (empty aliases) or employee value matches master aliases."""
    if not aliases:
        return True
    return (stored or "").strip().lower() in aliases


def _local_now(timezone_name: str) -> datetime:
    from zoneinfo import ZoneInfo

    name = (timezone_name or "Asia/Bahrain").strip() or "Asia/Bahrain"
    try:
        z = ZoneInfo(name)
    except Exception:  # noqa: BLE001
        z = ZoneInfo("Asia/Bahrain")
    return datetime.now(z).replace(tzinfo=None)


def resolve_manager_whatsapp(session: Session, emp: EmployeeRow) -> tuple[str, bool]:
    """Return (number, used_hr_fallback); manager matched by employee code or full name."""
    settings = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == emp.company_id)
    )
    hr = _digits(settings.hr_whatsapp if settings else "")
    _, mgr = build_manager_index(session, emp.company_id).lookup(emp)
    mobile = _digits(getattr(mgr, "whatsapp_mobile", "") or "") if mgr is not None else ""
    if mobile:
        return mobile, False
    return hr, True


NO_PUNCH_TAG = ":no_punch"
RESOLVE_AFTER = ("not_reported_1h_member", "escalation_2h_member")


def evaluate_alerts_text_reports(session: Session, *, company_id: str, work_date: date) -> int:
    """Queue plain-text WhatsApp reports for each due rule.

    Order per wave: one message per reporting manager (own team only), then one HR
    summary grouped by manager. Each employee is reported once per alert type per day,
    so later shifts get their own wave instead of being swallowed by an earlier one.
    """
    rules = list(
        session.scalars(
            select(TtAlertRuleRow).where(
                TtAlertRuleRow.company_id == company_id,
                TtAlertRuleRow.is_active == True,  # noqa: E712
            )
        )
    )
    if not rules:
        return 0
    settings = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id)
    )
    # Product rule: no WA buffer — fire at late-after only.
    buffer_min = DEFAULT_WA_ALERT_BUFFER_MINUTES
    late_after = late_after_setting(getattr(settings, "late_after_minutes", None))
    now_local = _local_now((settings.timezone if settings else None) or "Asia/Bahrain")
    now_utc = datetime.now(UTC)
    company = session.get(CompanyRow, company_id)
    company_name = company.name if company else ""
    hr_num = _digits(settings.hr_whatsapp if settings else "")
    esc_num = _digits(settings.escalation_whatsapp if settings else "") or hr_num
    days = list(
        session.scalars(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company_id,
                TtAttendanceDayRow.work_date == work_date,
            )
        )
    )
    if not days:
        return 0
    index = build_manager_index(session, company_id)
    shifts: dict[str, TtShiftRow | None] = {}

    def shift_of(day: TtAttendanceDayRow) -> TtShiftRow | None:
        if not day.shift_id:
            return None
        if day.shift_id not in shifts:
            shifts[day.shift_id] = session.get(TtShiftRow, day.shift_id)
        return shifts[day.shift_id]

    reported: set[tuple[str, str]] = set()
    no_punch_reported: set[str] = set()
    resolved_done: set[str] = set()
    for eid, a_type, body in session.execute(
        select(
            TtAlertLogRow.employee_id, TtAlertLogRow.alert_type, TtAlertLogRow.message_body
        ).where(
            TtAlertLogRow.company_id == company_id,
            TtAlertLogRow.work_date == work_date,
            TtAlertLogRow.employee_id.is_not(None),
        )
    ):
        a_type = str(a_type or "")
        if a_type.endswith("_member"):
            reported.add((str(eid), a_type))
            if a_type in RESOLVE_AFTER or str(body or "").endswith(NO_PUNCH_TAG):
                no_punch_reported.add(str(eid))
        if a_type in ("resolved", "resolved_pdf", "resolved_member"):
            resolved_done.add(str(eid))

    def due_for(rule: TtAlertRuleRow, day: TtAttendanceDayRow, shift: TtShiftRow | None) -> bool:
        if shift is None or shift.deleted_at:
            return False
        if (day.status or "") in NON_WORK_STATUSES:
            return False
        fire_at = wa_alert_fire_at(
            work_date,
            shift.start_time,
            grace_minutes=late_after,
            alert_buffer_minutes=buffer_min,
        )
        shift_over = now_local >= wa_shift_end_fire_at(
            work_date, shift.end_time, is_overnight=bool(shift.is_overnight), offset_minutes=0
        )
        if rule.alert_type != "missing_out" and shift_over:
            return False
        if rule.alert_type == "late":
            return should_enqueue_late_wa(
                now_local=now_local,
                fire_at=fire_at,
                status=day.status,
                late_minutes=int(day.late_minutes or 0),
                first_in=day.first_in,
            )
        if rule.alert_type in ("not_reported_1h", "escalation_2h"):
            default = 60 if rule.alert_type == "not_reported_1h" else 120
            return should_enqueue_no_show_escalation(
                now_local=now_local,
                fire_at=fire_at,
                offset_minutes=int(rule.offset_minutes or default),
                first_in=day.first_in,
                status=day.status,
            )
        if rule.alert_type == "missing_out":
            if not (day.status == "Missing Punch" and day.first_in is not None):
                return False
            end_fire = wa_shift_end_fire_at(
                work_date,
                shift.end_time,
                is_overnight=bool(shift.is_overnight),
                offset_minutes=int(rule.offset_minutes or 60),
            )
            return now_local >= end_fire
        return False

    def line_for(emp: EmployeeRow, day: TtAttendanceDayRow, kind: str) -> ReportLine:
        shift = shift_of(day)
        manager, mgr_row = index.lookup(emp)
        return ReportLine(
            employee_id=emp.id,
            name=emp.full_name,
            code=emp.code,
            kind=kind,
            shift_start=(shift.start_time or "")[:5] if shift else "",
            shift_end=(shift.end_time or "")[:5] if shift else "",
            first_in=day.first_in,
            last_out=day.last_out,
            late_minutes=int(day.late_minutes or 0),
            manager=manager,
            manager_code=(mgr_row.code if mgr_row is not None else "") or "",
            sub_section=(emp.sub_section or "").strip(),
            status=(day.status or "").strip(),
        )

    seq = 0

    def enqueue(
        *,
        alert_type: str,
        role: str,
        number: str,
        text: str,
        lines: list[ReportLine],
        fallback: bool,
    ) -> int:
        nonlocal seq
        if not number or not lines:
            return 0
        seq += 1
        stamp = now_utc + timedelta(milliseconds=seq)
        log = TtAlertLogRow(
            id=new_id(),
            company_id=company_id,
            employee_id=lines[0].employee_id,
            work_date=work_date,
            alert_type=f"{alert_type}_text",
            recipient=number,
            recipient_role=role,
            message_body=text[:4000],
            status="queued",
            fallback_used=fallback,
            created_at=stamp,
        )
        session.add(log)
        session.add(
            TtAlertQueueRow(
                id=new_id(),
                company_id=company_id,
                payload_json=json.dumps(
                    {
                        "alert_log_id": log.id,
                        "to": number,
                        "text": text,
                        "provider": "evolution",
                        "template_key": f"tt_{alert_type}_text",
                    }
                ),
                attempts=0,
                next_attempt_at=now_utc,
                status="pending",
                created_at=stamp,
            )
        )
        return 1

    def mark_members(alert_type: str, lines: list[ReportLine]) -> None:
        for ln in lines:
            tag = NO_PUNCH_TAG if ln.kind == "no_punch" else ""
            session.add(
                TtAlertLogRow(
                    id=new_id(),
                    company_id=company_id,
                    employee_id=ln.employee_id,
                    work_date=work_date,
                    alert_type=f"{alert_type}_member",
                    recipient="",
                    recipient_role="digest",
                    message_body=f"included_in_{alert_type}_text{tag}",
                    status="sent",
                    fallback_used=False,
                    created_at=now_utc,
                )
            )
            reported.add((str(ln.employee_id), f"{alert_type}_member"))

    def send_wave(alert_type: str, mode: str, lines: list[ReportLine]) -> int:
        """Managers first (own team), then HR summary; escalation mode = one summary only."""
        if not lines:
            return 0
        count = 0
        teams: dict[str, tuple[str, list[ReportLine]]] = {}
        for ln in lines:
            _, mgr = index.lookup(employees[ln.employee_id])
            num = _digits(getattr(mgr, "whatsapp_mobile", "") or "") if mgr is not None else ""
            if num:
                teams.setdefault(num, (ln.manager, []))[1].append(ln)
        managers_sent: set[str] = set()
        covered: set[str] = set()
        if mode in ("rm", "reporting_manager", "both"):
            for num, (mgr_name, team) in teams.items():
                if num == hr_num and mode == "both":
                    continue
                count += enqueue(
                    alert_type=alert_type,
                    role="rm",
                    number=num,
                    text=format_manager_report(
                        alert_type=alert_type,
                        work_date=work_date,
                        manager_name=mgr_name,
                        lines=team,
                        late_after=late_after,
                        company_name=company_name,
                    ),
                    lines=team,
                    fallback=False,
                )
                managers_sent.add(mgr_name)
                covered.update(ln.employee_id for ln in team)
        if mode == "escalation":
            hr_lines, target, role = lines, esc_num, "escalation"
        elif mode in ("rm", "reporting_manager"):
            hr_lines = [ln for ln in lines if ln.employee_id not in covered]
            target, role = hr_num, "hr"
        else:
            hr_lines, target, role = lines, hr_num, "hr"
        if hr_lines and target:
            count += enqueue(
                alert_type=alert_type,
                role=role,
                number=target,
                text=format_hr_report(
                    alert_type=alert_type,
                    work_date=work_date,
                    lines=hr_lines,
                    managers_sent=managers_sent,
                    late_after=late_after,
                    company_name=company_name,
                ),
                lines=hr_lines,
                fallback=mode in ("rm", "reporting_manager"),
            )
        mark_members(alert_type, lines)
        return count

    employees: dict[str, EmployeeRow] = {}
    for day in days:
        emp = session.get(EmployeeRow, day.employee_id)
        if _employee_eligible_for_wa(emp):
            employees[emp.id] = emp

    queued = 0
    for rule in rules:
        if rule.alert_type not in ("late", "not_reported_1h", "escalation_2h", "missing_out"):
            continue
        key = f"{rule.alert_type}_member"
        lines: list[ReportLine] = []
        for day in days:
            emp = employees.get(day.employee_id)
            if emp is None or (str(emp.id), key) in reported:
                continue
            if not due_for(rule, day, shift_of(day)):
                continue
            if rule.alert_type == "missing_out":
                kind = "no_out"
            elif day.first_in is None:
                kind = "no_punch"
            else:
                kind = "late"
            lines.append(line_for(emp, day, kind))
        queued += send_wave(rule.alert_type, (rule.recipients or "both").lower(), lines)

    resolved = [
        line_for(employees[day.employee_id], day, "in_now")
        for day in days
        if day.employee_id in employees
        and day.first_in is not None
        and str(day.employee_id) in no_punch_reported
        and str(day.employee_id) not in resolved_done
    ]
    if resolved:
        queued += send_wave("resolved", "both", resolved)
    return queued


evaluate_alerts_pdf_digests = evaluate_alerts_text_reports


DIGEST_REPORT_KINDS = ("late", "absent", "present", "full")
# One status family per report. Full = entire roster (any status).
# ``normal`` is accepted as an alias of ``present`` for older clients.
DIGEST_STATUS_MAP: dict[str, tuple[str, ...] | None] = {
    "late": ("Late",),
    "absent": ("Absent",),
    "present": ("Present",),
    "full": None,
}
DIGEST_LINE_KIND = {
    "late": "late",
    "absent": "absent",
    "present": "normal",
    "full": "normal",
}
# Full-roster delivery: PDF attachment, text chat, or both.
FULL_SEND_BY = frozenset({"pdf", "chat", "chat_pdf"})
# WhatsApp PDF caption — keep short; no other digest wording on the media message.
WA_PDF_CAPTION = "Auto message send by HR"


def attendance_pdf_filename(date_from: date, date_to: date | None = None) -> str:
    """WhatsApp/download PDF name: ``attendance from DD-MM-YYYY to DD-MM-YYYY.pdf``."""
    end = date_to or date_from
    a = date_from.strftime("%d-%m-%Y")
    b = end.strftime("%d-%m-%Y")
    return f"attendance from {a} to {b}.pdf"


def _normalize_digest_kind(kind: str) -> str:
    """Map legacy ``normal`` → ``present``; unknown kinds unchanged."""
    raw = (kind or "").strip().lower()
    if raw == "normal":
        return "present"
    return raw


def _wanted_digest_kinds(reports: list[str] | None) -> list[str]:
    """Deduped, ordered digest kinds from the request (legacy normal → present)."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in reports or list(DIGEST_REPORT_KINDS):
        kind = _normalize_digest_kind(raw)
        if kind not in DIGEST_REPORT_KINDS or kind in seen:
            continue
        seen.add(kind)
        out.append(kind)
    return out


DIGEST_RECIPIENTS = frozenset({"hr", "managers", "extra", "employees"})


def _resolve_digest_recipients(
    *,
    send_to: str,
    include_managers: bool,
    recipients: list[str] | None,
) -> set[str]:
    """Normalize recipient flags. ``recipients`` wins when non-empty."""
    if recipients:
        out = {
            str(r).strip().lower()
            for r in recipients
            if str(r).strip().lower() in DIGEST_RECIPIENTS
        }
        if out:
            return out
    target = (send_to or "").strip().lower()
    if target == "managers":
        return {"managers"}
    if target == "both":
        return {"hr", "extra", "managers"}
    if target == "hr":
        return {"hr", "extra"}
    return {"hr", "extra", "managers"} if include_managers else {"hr", "extra"}


def send_manual_digest_reports(
    session: Session,
    *,
    company_id: str,
    work_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    reports: list[str] | None = None,
    include_managers: bool = True,
    only_new: bool = False,
    extra_whatsapp: str | None = None,
    sub_section: str = "",
    department: str = "",
    emp_department: str = "",
    company_ids: str = "",
    employee_id: str = "",
    status: str = "",
    send_by: str = "pdf",
    group_by: str = "subsection",
    send_to: str = "hr",
    recipients: list[str] | None = None,
) -> dict[str, Any]:
    """Queue Late / Absent / Present / Full digests for a day or date range (max 31 days).

    ``recipients``: hr | managers | extra | employees (multi-select).
    Legacy ``send_to`` / ``include_managers`` used when ``recipients`` is empty.
    """
    from airfare_management.domain.models import DomainError

    start = date_from or work_date or date.today()
    end = date_to or start
    if end < start:
        start, end = end, start
    span = (end - start).days + 1
    if span > 31:
        raise DomainError("range_too_long", "WhatsApp report range cannot exceed 31 days.")
    mode = (send_by or "pdf").strip().lower()
    if mode not in FULL_SEND_BY:
        mode = "pdf"
    grouping = (group_by or "subsection").strip().lower()
    if grouping not in FULL_GROUP_BY:
        grouping = "subsection"
    wanted_recips = _resolve_digest_recipients(
        send_to=send_to,
        include_managers=include_managers,
        recipients=recipients,
    )

    common = dict(
        reports=reports,
        include_managers="managers" in wanted_recips,
        only_new=only_new,
        extra_whatsapp=extra_whatsapp,
        sub_section=sub_section,
        department=department,
        emp_department=emp_department,
        company_ids=company_ids,
        employee_id=employee_id,
        status=status,
        send_by=mode,
        group_by=grouping,
        send_to=",".join(sorted(wanted_recips)),
        recipients=sorted(wanted_recips),
    )

    if span == 1:
        result = _send_manual_digest_one_day(
            session,
            company_id=company_id,
            work_date=start,
            **common,
        )
        result["date_from"] = start.isoformat()
        result["date_to"] = end.isoformat()
        result["days"] = 1
        return result

    totals: dict[str, Any] = {
        "ok": True,
        "queued": 0,
        "skipped_already_sent": 0,
        "by_report": {k: {"candidates": 0, "new": 0, "queued": 0} for k in DIGEST_REPORT_KINDS},
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "days": span,
        "per_day": [],
        "recipients": {},
    }
    day = start
    while day <= end:
        part = _send_manual_digest_one_day(
            session,
            company_id=company_id,
            work_date=day,
            **common,
        )
        totals["queued"] += int(part.get("queued") or 0)
        totals["skipped_already_sent"] += int(part.get("skipped_already_sent") or 0)
        for kind in DIGEST_REPORT_KINDS:
            src = part.get("by_report", {}).get(kind) or {}
            dst = totals["by_report"][kind]
            dst["candidates"] += int(src.get("candidates") or 0)
            dst["new"] += int(src.get("new") or 0)
            dst["queued"] += int(src.get("queued") or 0)
        totals["per_day"].append(
            {"work_date": day.isoformat(), "queued": part.get("queued"), "by_report": part.get("by_report")}
        )
        if part.get("recipients"):
            totals["recipients"] = part["recipients"]
        day += timedelta(days=1)
    return totals


def build_manual_digest_download_pdf(
    session: Session,
    *,
    company_id: str,
    work_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    reports: list[str] | None = None,
    group_by: str = "subsection",
    sub_section: str = "",
    department: str = "",
    emp_department: str = "",
    company_ids: str = "",
    employee_id: str = "",
    status: str = "",
) -> tuple[bytes, str]:
    """Build the same grouped PDF as WhatsApp Late/Absent/Full (no send).

    Returns ``(pdf_bytes, filename)``.
    """
    from airfare_management.domain.models import DomainError

    start = date_from or work_date or date.today()
    end = date_to or start
    if end < start:
        start, end = end, start
    if (end - start).days + 1 > 31:
        raise DomainError("range_too_long", "Download report range cannot exceed 31 days.")

    grouping = (group_by or "subsection").strip().lower()
    if grouping not in FULL_GROUP_BY:
        grouping = "subsection"
    wanted = _wanted_digest_kinds(reports) or ["full"]

    # Prefer Full when selected; else union selected status sets (Present/Late/Absent only).
    if "full" in wanted:
        allowed_statuses: set[str] | None = None
        title = "Full Attendance Report"
        kind_tag = "full"
    else:
        allowed_statuses = set()
        for kind in wanted:
            part = DIGEST_STATUS_MAP.get(kind)
            if part is None:
                allowed_statuses = None
                break
            allowed_statuses.update(part)
        labels = {
            "late": "Late",
            "absent": "Absent",
            "present": "Present",
        }
        if len(wanted) == 1:
            title = f"{labels.get(wanted[0], 'Attendance')} Attendance Report"
            kind_tag = wanted[0]
        else:
            title = " / ".join(labels[k] for k in wanted if k in labels) + " Attendance Report"
            kind_tag = "-".join(wanted)

    sub_aliases = _master_aliases(session, "sub_sections", sub_section)
    dept_aliases = _master_aliases(session, "departments", department)
    emp_dept_aliases = _master_aliases(session, "emp_departments", emp_department)
    home_company_ids = set(_csv_filter_parts(company_ids))
    emp_id_f = (employee_id or "").strip()
    status_parts = set(_csv_filter_parts(status))

    company = session.get(CompanyRow, company_id)
    company_name = company.name if company else "ATLAS HCM"
    index = build_manager_index(session, company_id)
    company_name_cache: dict[str, str] = {}

    def company_label_for(ln: ReportLine) -> str:
        emp = session.get(EmployeeRow, ln.employee_id)
        cid = str(getattr(emp, "company_id", "") or "") if emp is not None else ""
        if not cid:
            return "No company"
        if cid not in company_name_cache:
            co = session.get(CompanyRow, cid)
            company_name_cache[cid] = (co.name if co is not None else "") or cid
        return company_name_cache[cid]

    collected: list[tuple[ReportLine, date]] = []
    day = start
    while day <= end:
        day_rows = list(
            session.scalars(
                select(TtAttendanceDayRow).where(
                    TtAttendanceDayRow.company_id == company_id,
                    TtAttendanceDayRow.work_date == day,
                )
            )
        )
        for att in day_rows:
            emp = session.get(EmployeeRow, att.employee_id)
            if not _employee_eligible_for_wa(emp):
                continue
            assert emp is not None
            if emp_id_f and str(emp.id) != emp_id_f:
                continue
            if home_company_ids and str(emp.company_id or "") not in home_company_ids:
                continue
            if not _emp_field_matches(emp.sub_section, sub_aliases):
                continue
            if not _emp_field_matches(emp.department, dept_aliases):
                continue
            if not _emp_field_matches(emp.emp_department, emp_dept_aliases):
                continue
            day_status = (att.status or "").strip()
            if status_parts and day_status not in status_parts:
                continue
            if allowed_statuses is not None and day_status not in allowed_statuses:
                continue
            manager, mgr_row = index.lookup(emp)
            shift = session.get(TtShiftRow, att.shift_id) if att.shift_id else None
            kind = "late" if day_status == "Late" else (
                "absent"
                if day_status in ("Absent", "Absent (Pending)", "Missing Punch")
                else "normal"
            )
            ln = ReportLine(
                employee_id=emp.id,
                name=emp.full_name,
                code=emp.code,
                kind=kind,
                shift_start=(shift.start_time or "")[:5] if shift else "",
                shift_end=(shift.end_time or "")[:5] if shift else "",
                first_in=att.first_in,
                last_out=att.last_out,
                late_minutes=int(att.late_minutes or 0),
                manager=manager,
                manager_code=(mgr_row.code if mgr_row is not None else "") or "",
                sub_section=(emp.sub_section or "").strip(),
                status=day_status,
            )
            collected.append((ln, day))
        day += timedelta(days=1)

    from collections import defaultdict

    buckets: dict[str, list[tuple[ReportLine, date]]] = defaultdict(list)
    if grouping == "employee":
        for ln, wd in sorted(
            collected,
            key=lambda t: ((t[0].code or "").upper(), t[1], (t[0].name or "").upper()),
        ):
            buckets[""].append((ln, wd))
        ordered_groups = [("", buckets[""])]
    elif grouping == "company":
        for ln, wd in collected:
            buckets[company_label_for(ln)].append((ln, wd))
        ordered_groups = [
            (k, buckets[k])
            for k in sorted(buckets, key=lambda s: (s == "No company", s.lower()))
        ]
    elif grouping == "reporting_manager":
        for ln, wd in collected:
            key = (ln.manager or "").strip() or "No reporting manager"
            buckets[key].append((ln, wd))
        ordered_groups = [
            (k, buckets[k])
            for k in sorted(buckets, key=lambda s: (s == "No reporting manager", s.lower()))
        ]
    else:
        for ln, wd in collected:
            key = (ln.sub_section or "").strip() or "No sub section"
            buckets[key].append((ln, wd))
        ordered_groups = [
            (k, buckets[k])
            for k in sorted(buckets, key=lambda s: (s == "No sub section", s.lower()))
        ]

    pdf_groups: list[tuple[str, list[list[str]]]] = []
    for label, items in ordered_groups:
        rows: list[list[str]] = []
        ordered_items = sorted(
            items,
            key=lambda t: ((t[0].code or "").upper(), t[1], (t[0].name or "").upper()),
        )
        for ln, wd in ordered_items:
            rows.append(
                full_wa_report_row(
                    employee_code=ln.code,
                    employee_name=ln.name,
                    work_date=wd,
                    first_in=ln.first_in,
                    last_out=ln.last_out,
                    late_minutes=int(ln.late_minutes or 0),
                    status=ln.status,
                    reporting_to=ln.manager,
                )
            )
        pdf_groups.append((label, rows))

    pdf_bytes = build_full_wa_grouped_pdf(
        title=title,
        company_name=company_name or "ATLAS HCM",
        groups=pdf_groups,
        date_from=start,
        date_to=end,
    )
    return pdf_bytes, attendance_pdf_filename(start, end)


def _send_manual_digest_one_day(
    session: Session,
    *,
    company_id: str,
    work_date: date,
    reports: list[str] | None = None,
    include_managers: bool = True,
    only_new: bool = False,
    extra_whatsapp: str | None = None,
    sub_section: str = "",
    department: str = "",
    emp_department: str = "",
    company_ids: str = "",
    employee_id: str = "",
    status: str = "",
    send_by: str = "pdf",
    group_by: str = "subsection",
    send_to: str = "hr",
    recipients: list[str] | None = None,
) -> dict[str, Any]:
    """Queue digests for a single work date (internal)."""
    from airfare_management.application.time_tracking_service import (
        late_after_minutes as company_late_after,
        parse_extra_whatsapp_numbers,
    )

    full_send_by = (send_by or "pdf").strip().lower()
    if full_send_by not in FULL_SEND_BY:
        full_send_by = "pdf"
    full_group_by = (group_by or "subsection").strip().lower()
    if full_group_by not in FULL_GROUP_BY:
        full_group_by = "subsection"
    wanted_recips = _resolve_digest_recipients(
        send_to=send_to,
        include_managers=include_managers,
        recipients=recipients,
    )
    send_hr = "hr" in wanted_recips
    send_extra = "extra" in wanted_recips
    include_managers = "managers" in wanted_recips
    send_employees = "employees" in wanted_recips
    wanted = _wanted_digest_kinds(reports)
    if not wanted:
        return {
            "ok": True,
            "queued": 0,
            "skipped_already_sent": 0,
            "by_report": {k: {"candidates": 0, "new": 0, "queued": 0} for k in DIGEST_REPORT_KINDS},
            "work_date": work_date.isoformat(),
        }

    sub_aliases = _master_aliases(session, "sub_sections", sub_section)
    dept_aliases = _master_aliases(session, "departments", department)
    emp_dept_aliases = _master_aliases(session, "emp_departments", emp_department)
    home_company_ids = set(_csv_filter_parts(company_ids))
    emp_id_f = (employee_id or "").strip()
    status_parts = set(_csv_filter_parts(status))

    settings = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id)
    )
    late_after = company_late_after(settings)
    now_utc = datetime.now(UTC)
    company = session.get(CompanyRow, company_id)
    company_name = company.name if company else ""
    hr_num = _digits(settings.hr_whatsapp if settings else "")
    esc_num = _digits(settings.escalation_whatsapp if settings else "")
    extras = parse_extra_whatsapp_numbers(
        extra_whatsapp if extra_whatsapp is not None else getattr(settings, "extra_whatsapp", "")
    )
    fixed_targets: list[tuple[str, str]] = []
    seen_nums: set[str] = set()
    if send_hr:
        for role, num in (("hr", hr_num), ("escalation", esc_num)):
            if num and num not in seen_nums:
                fixed_targets.append((role, num))
                seen_nums.add(num)
    if send_extra:
        for num in extras:
            if num and num not in seen_nums:
                fixed_targets.append(("extra", num))
                seen_nums.add(num)

    days = list(
        session.scalars(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company_id,
                TtAttendanceDayRow.work_date == work_date,
            )
        )
    )
    index = build_manager_index(session, company_id)
    shifts: dict[str, TtShiftRow | None] = {}

    def shift_of(day: TtAttendanceDayRow) -> TtShiftRow | None:
        if not day.shift_id:
            return None
        if day.shift_id not in shifts:
            shifts[day.shift_id] = session.get(TtShiftRow, day.shift_id)
        return shifts[day.shift_id]

    already: set[tuple[str, str]] = set()
    if only_new:
        for eid, a_type in session.execute(
            select(TtAlertLogRow.employee_id, TtAlertLogRow.alert_type).where(
                TtAlertLogRow.company_id == company_id,
                TtAlertLogRow.work_date == work_date,
                TtAlertLogRow.employee_id.is_not(None),
                TtAlertLogRow.alert_type.in_(
                    [f"digest_{k}_member" for k in DIGEST_REPORT_KINDS]
                ),
            )
        ):
            already.add((str(eid), str(a_type or "")))

    employees: dict[str, EmployeeRow] = {}
    for day in days:
        emp = session.get(EmployeeRow, day.employee_id)
        if _employee_eligible_for_wa(emp):
            employees[emp.id] = emp

    def line_for(emp: EmployeeRow, day: TtAttendanceDayRow, kind: str) -> ReportLine:
        shift = shift_of(day)
        manager, mgr_row = index.lookup(emp)
        return ReportLine(
            employee_id=emp.id,
            name=emp.full_name,
            code=emp.code,
            kind=kind,
            shift_start=(shift.start_time or "")[:5] if shift else "",
            shift_end=(shift.end_time or "")[:5] if shift else "",
            first_in=day.first_in,
            last_out=day.last_out,
            late_minutes=int(day.late_minutes or 0),
            manager=manager,
            manager_code=(mgr_row.code if mgr_row is not None else "") or "",
            sub_section=(emp.sub_section or "").strip(),
            status=(day.status or "").strip(),
        )

    seq = 0

    day_by_emp = {d.employee_id: d for d in days}

    def enqueue(
        *,
        alert_type: str,
        role: str,
        number: str,
        text: str,
        lines: list[ReportLine],
        fallback: bool,
        dedupe_key: str | None = None,
        media_path: str | None = None,
        file_name: str | None = None,
    ) -> int:
        """Queue one digest WhatsApp. Resend-safe against uq_tt_alert_dedupe."""
        nonlocal seq
        if not number or not lines:
            return 0
        seq += 1
        stamp = now_utc + timedelta(milliseconds=seq)
        kind_suffix = "pdf" if media_path else "text"
        # Prefer explicit dedupe_key (already includes _pdf / chunk id); else alert_type + kind.
        atype = (dedupe_key or f"{alert_type}_{kind_suffix}")[:40]
        # Prior envelope for same day/type/recipient would violate unique dedupe on resend.
        for old in session.scalars(
            select(TtAlertLogRow).where(
                TtAlertLogRow.company_id == company_id,
                TtAlertLogRow.work_date == work_date,
                TtAlertLogRow.alert_type == atype,
                TtAlertLogRow.recipient == number,
            )
        ).all():
            session.delete(old)
        session.flush()
        log = TtAlertLogRow(
            id=new_id(),
            company_id=company_id,
            employee_id=lines[0].employee_id,
            work_date=work_date,
            alert_type=atype,
            recipient=number,
            recipient_role=role,
            message_body=text[:4000],
            status="queued",
            fallback_used=fallback,
            created_at=stamp,
        )
        session.add(log)
        payload: dict[str, Any] = {
            "alert_log_id": log.id,
            "to": number,
            "text": text,
            "provider": "evolution",
            "template_key": f"tt_{alert_type}_{kind_suffix}",
        }
        if media_path:
            payload["media_path"] = media_path
            payload["file_name"] = file_name or "hcm-attendance.pdf"
            payload["mimetype"] = "application/pdf"
            payload["mediatype"] = "document"
        session.add(
            TtAlertQueueRow(
                id=new_id(),
                company_id=company_id,
                payload_json=json.dumps(payload),
                attempts=0,
                next_attempt_at=now_utc,
                status="pending",
                created_at=stamp,
            )
        )
        return 1

    _company_name_cache: dict[str, str] = {}

    def _company_label_for_line(ln: ReportLine) -> str:
        emp = employees.get(ln.employee_id)
        cid = str(getattr(emp, "company_id", "") or "") if emp is not None else ""
        if not cid:
            return "No company"
        if cid not in _company_name_cache:
            co = session.get(CompanyRow, cid)
            _company_name_cache[cid] = (co.name if co is not None else "") or cid
        return _company_name_cache[cid]

    def _grouped_full_lines(pdf_lines: list[ReportLine]) -> list[tuple[str, list[ReportLine]]]:
        return split_lines_by_group(
            pdf_lines,
            group_by=full_group_by,
            company_label=_company_label_for_line,
        )

    def build_grouped_report_pdf(
        pdf_lines: list[ReportLine],
        *,
        role: str,
        alert_type: str,
    ) -> tuple[str, str]:
        """Write grouped attendance PDF (Full / Late / Absent); return (path, file_name)."""
        from airfare_management.application.tt_wa_pdf_artifacts import (
            assert_v3_pdf,
            register_wa_pdf_artifact,
        )
        from airfare_management.config import get_settings

        title = {
            "digest_full": "Full Attendance Report",
            "digest_late": "Late Attendance Report",
            "digest_absent": "Absent Attendance Report",
            "digest_present": "Present Attendance Report",
            "digest_normal": "Present Attendance Report",
        }.get(alert_type, "Attendance Report")
        kind_tag = alert_type.replace("digest_", "") or "report"
        groups: list[tuple[str, list[list[str]]]] = []
        for label, chunk in _grouped_full_lines(pdf_lines):
            rows: list[list[str]] = []
            for ln in chunk:
                rows.append(
                    full_wa_report_row(
                        employee_code=ln.code,
                        employee_name=ln.name,
                        work_date=work_date,
                        first_in=ln.first_in,
                        last_out=ln.last_out,
                        late_minutes=int(ln.late_minutes or 0),
                        status=ln.status,
                        reporting_to=ln.manager,
                    )
                )
            groups.append((label, rows))
        pdf_bytes = build_full_wa_grouped_pdf(
            title=title,
            company_name=company_name or "ATLAS HCM",
            groups=groups,
            date_from=work_date,
            date_to=work_date,
        )
        assert_v3_pdf(pdf_bytes)
        root = Path(get_settings().attachment_root).resolve() / "wa_pdf" / company_id
        root.mkdir(parents=True, exist_ok=True)
        fname = attendance_pdf_filename(work_date, work_date)
        # Unique on-disk name when RM + HR share the same display filename.
        disk_name = f"{work_date.isoformat()}-{role}-{kind_tag}.pdf"
        path = root / disk_name
        path.write_bytes(pdf_bytes)
        register_wa_pdf_artifact(
            session,
            company_id=company_id,
            work_date=work_date,
            role=role,
            alert_type=alert_type,
            file_path=path,
            pdf_bytes=pdf_bytes,
        )
        return str(path), fname

    def mark_members(alert_type: str, lines: list[ReportLine]) -> None:
        """Fingerprint employees for delta mode — never re-insert the same dedupe key."""
        member_type = f"{alert_type}_member"
        for ln in lines:
            key = (str(ln.employee_id), member_type)
            if key in already:
                continue
            exists = session.scalar(
                select(TtAlertLogRow.id).where(
                    TtAlertLogRow.company_id == company_id,
                    TtAlertLogRow.employee_id == ln.employee_id,
                    TtAlertLogRow.work_date == work_date,
                    TtAlertLogRow.alert_type == member_type,
                    TtAlertLogRow.recipient == "",
                )
            )
            if exists is not None:
                already.add(key)
                continue
            session.add(
                TtAlertLogRow(
                    id=new_id(),
                    company_id=company_id,
                    employee_id=ln.employee_id,
                    work_date=work_date,
                    alert_type=member_type,
                    recipient="",
                    recipient_role="digest",
                    message_body=f"included_in_{alert_type}_text",
                    status="sent",
                    fallback_used=False,
                    created_at=now_utc,
                )
            )
            already.add(key)

    def _line_kind_for_status(day_status: str, default: str) -> str:
        if day_status == "Late":
            return "late"
        if day_status in ("Absent", "Absent (Pending)", "Missing Punch"):
            return "absent"
        if day_status in ("Present", "Half Day", "On Leave"):
            return "normal"
        return default

    def send_wave(alert_type: str, lines: list[ReportLine]) -> int:
        if not lines:
            return 0
        count = 0
        managers_sent: set[str] = set()
        covered: set[str] = set()
        # Late / Absent / Present / Full: same Send by (pdf|chat|chat_pdf) + Group by banding.
        if alert_type in (
            "digest_full",
            "digest_late",
            "digest_absent",
            "digest_present",
            "digest_normal",
        ):
            want_pdf = full_send_by in ("pdf", "chat_pdf")
            want_chat = full_send_by in ("chat", "chat_pdf")
            if include_managers:
                teams: dict[str, tuple[str, list[ReportLine]]] = {}
                for ln in lines:
                    emp = employees.get(ln.employee_id)
                    if emp is None:
                        continue
                    _, mgr = index.lookup(emp)
                    num = _digits(getattr(mgr, "whatsapp_mobile", "") or "") if mgr is not None else ""
                    if num:
                        teams.setdefault(num, (ln.manager, []))[1].append(ln)
                for num, (mgr_name, team) in teams.items():
                    if want_chat:
                        count += enqueue(
                            alert_type=alert_type,
                            role="rm",
                            number=num,
                            text=format_manager_report(
                                alert_type=alert_type,
                                work_date=work_date,
                                manager_name=mgr_name,
                                lines=team,
                                late_after=late_after,
                                company_name=company_name,
                                group_by=full_group_by,
                            ),
                            lines=team,
                            fallback=False,
                            dedupe_key=f"{alert_type}_chat_rm",
                        )
                    if want_pdf:
                        media_path, file_name = build_grouped_report_pdf(
                            team,
                            role=f"rm-{num[-6:] or 'team'}",
                            alert_type=alert_type,
                        )
                        count += enqueue(
                            alert_type=alert_type,
                            role="rm",
                            number=num,
                            text=WA_PDF_CAPTION,
                            lines=team,
                            fallback=False,
                            media_path=media_path,
                            file_name=file_name,
                            dedupe_key=f"{alert_type}_pdf_rm",
                        )
                    managers_sent.add(mgr_name)
                    covered.update(ln.employee_id for ln in team)
            if fixed_targets:
                if want_chat:
                    hr_chunks = _grouped_full_lines(lines)
                    for role, target in fixed_targets:
                        for idx, (group_label, chunk) in enumerate(hr_chunks):
                            safe = (
                                "".join(c if c.isalnum() else "_" for c in (group_label or "all"))[:36]
                                or "all"
                            )
                            body = format_hr_report(
                                alert_type=alert_type,
                                work_date=work_date,
                                lines=chunk,
                                managers_sent=managers_sent,
                                late_after=late_after,
                                company_name=company_name,
                                group_by=full_group_by,
                            )
                            # By employee: no band prefix — serial by code in the body.
                            text = (
                                f"*{group_label}*\n{body}"
                                if (group_label or "").strip()
                                else body
                            )
                            count += enqueue(
                                alert_type=alert_type,
                                role=role,
                                number=target,
                                text=text,
                                lines=chunk,
                                fallback=False,
                                dedupe_key=f"{alert_type}_chat_{idx}_{safe or 'by_code'}",
                            )
                if want_pdf:
                    media_path, file_name = build_grouped_report_pdf(
                        lines, role="hr", alert_type=alert_type
                    )
                    for role, target in fixed_targets:
                        count += enqueue(
                            alert_type=alert_type,
                            role=role,
                            number=target,
                            text=WA_PDF_CAPTION,
                            lines=lines,
                            fallback=False,
                            media_path=media_path,
                            file_name=file_name,
                            dedupe_key=f"{alert_type}_pdf",
                        )
            if send_employees:
                for ln in lines:
                    emp = employees.get(ln.employee_id)
                    if emp is None:
                        continue
                    num = _digits(getattr(emp, "whatsapp_mobile", "") or "")
                    if not num:
                        continue
                    if want_chat:
                        count += enqueue(
                            alert_type=alert_type,
                            role="employee",
                            number=num,
                            text=format_manager_report(
                                alert_type=alert_type,
                                work_date=work_date,
                                manager_name=ln.name,
                                lines=[ln],
                                late_after=late_after,
                                company_name=company_name,
                                group_by="employee",
                            ),
                            lines=[ln],
                            fallback=False,
                            dedupe_key=f"{alert_type}_chat_emp",
                        )
                    if want_pdf:
                        media_path, file_name = build_grouped_report_pdf(
                            [ln],
                            role=f"emp-{ln.code or ln.employee_id[-6:]}",
                            alert_type=alert_type,
                        )
                        count += enqueue(
                            alert_type=alert_type,
                            role="employee",
                            number=num,
                            text=WA_PDF_CAPTION,
                            lines=[ln],
                            fallback=False,
                            media_path=media_path,
                            file_name=file_name,
                            dedupe_key=f"{alert_type}_pdf_emp",
                        )
            if count:
                mark_members(alert_type, lines)
            return count

        if include_managers:
            teams: dict[str, tuple[str, list[ReportLine]]] = {}
            for ln in lines:
                emp = employees.get(ln.employee_id)
                if emp is None:
                    continue
                _, mgr = index.lookup(emp)
                num = _digits(getattr(mgr, "whatsapp_mobile", "") or "") if mgr is not None else ""
                if num:
                    teams.setdefault(num, (ln.manager, []))[1].append(ln)
            for num, (mgr_name, team) in teams.items():
                if num in seen_nums and num == hr_num:
                    # still send manager copy; HR gets full digest below
                    pass
                count += enqueue(
                    alert_type=alert_type,
                    role="rm",
                    number=num,
                    text=format_manager_report(
                        alert_type=alert_type,
                        work_date=work_date,
                        manager_name=mgr_name,
                        lines=team,
                        late_after=late_after,
                        company_name=company_name,
                    ),
                    lines=team,
                    fallback=False,
                )
                managers_sent.add(mgr_name)
                covered.update(ln.employee_id for ln in team)
        for role, target in fixed_targets:
            count += enqueue(
                alert_type=alert_type,
                role=role,
                number=target,
                text=format_hr_report(
                    alert_type=alert_type,
                    work_date=work_date,
                    lines=lines,
                    managers_sent=managers_sent,
                    late_after=late_after,
                    company_name=company_name,
                ),
                lines=lines,
                fallback=False,
            )
        # Only fingerprint employees when at least one WhatsApp message was queued.
        if count:
            mark_members(alert_type, lines)
        return count

    by_report: dict[str, dict[str, int]] = {}
    queued = 0
    skipped = 0
    for kind in DIGEST_REPORT_KINDS:
        by_report[kind] = {"candidates": 0, "new": 0, "queued": 0}
    for kind in wanted:
        statuses = DIGEST_STATUS_MAP[kind]
        line_kind = DIGEST_LINE_KIND[kind]
        alert_type = f"digest_{kind}"
        member_key = f"{alert_type}_member"
        candidates: list[ReportLine] = []
        new_lines: list[ReportLine] = []
        for day in days:
            emp = employees.get(day.employee_id)
            if emp is None:
                continue
            if emp_id_f and str(emp.id) != emp_id_f:
                continue
            if home_company_ids and str(emp.company_id or "") not in home_company_ids:
                continue
            if not _emp_field_matches(emp.sub_section, sub_aliases):
                continue
            if not _emp_field_matches(emp.department, dept_aliases):
                continue
            if not _emp_field_matches(emp.emp_department, emp_dept_aliases):
                continue
            day_status = day.status or ""
            if status_parts and day_status not in status_parts:
                continue
            if statuses is not None and day_status not in statuses:
                continue
            ln = line_for(emp, day, _line_kind_for_status(day_status, line_kind))
            candidates.append(ln)
            if only_new and (str(emp.id), member_key) in already:
                skipped += 1
                continue
            new_lines.append(ln)
        wave_q = send_wave(alert_type, new_lines)
        queued += wave_q
        by_report[kind] = {
            "candidates": len(candidates),
            "new": len(new_lines),
            "queued": wave_q,
        }

    return {
        "ok": True,
        "queued": queued,
        "skipped_already_sent": skipped,
        "by_report": by_report,
        "send_by": full_send_by,
        "group_by": full_group_by,
        "send_to": ",".join(sorted(wanted_recips)),
        "recipients": {
            "hr": hr_num if send_hr else "",
            "escalation": esc_num if send_hr else "",
            "extra": extras if send_extra else [],
            "include_managers": include_managers,
            "send_employees": send_employees,
            "flags": sorted(wanted_recips),
        },
        "work_date": work_date.isoformat(),
    }


def send_queue_item_media_or_text(
    client: Any,
    *,
    instance: str,
    to: str,
    text: str,
    payload: dict[str, Any],
    max_bytes: int,
) -> None:
    """Send PDF attachment when media_path present; else plain text.

    Uses resilient send helpers so a flapping Baileys socket (Connection Closed)
    reconnects once instead of failing the HR test with a bare HTTP 500.
    """
    from airfare_management.whatsapp.gates import validate_attachment_bytes

    media_path = str(payload.get("media_path") or "")
    if media_path:
        raw = Path(media_path).read_bytes()
        gate = validate_attachment_bytes(
            raw,
            filename=str(payload.get("file_name") or "late.pdf"),
            declared_mime=str(payload.get("mimetype") or "application/pdf"),
            max_bytes=max_bytes,
        )
        kwargs = {
            "number": to,
            "mediatype": str(payload.get("mediatype") or gate.mediatype),
            "mimetype": gate.mime,
            "media": base64.b64encode(raw).decode("ascii"),
            "file_name": str(payload.get("file_name") or f"late.{gate.extension}"),
            "caption": text,
        }
        if hasattr(client, "send_media_resilient"):
            client.send_media_resilient(instance, **kwargs)
        else:
            client.send_media(instance_name=instance, **kwargs)
    elif hasattr(client, "send_text_resilient"):
        client.send_text_resilient(instance, to, text)
    else:
        client.send_text(instance_name=instance, number=to, text=text)
