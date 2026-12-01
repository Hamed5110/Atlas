"""Biometric sync (watermark + lookback), attendance recompute, alert evaluation."""

from __future__ import annotations


import hashlib
import json
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from airfare_management.domain.models import DomainError
from airfare_management.domain.time_attendance import (
    OvertimeRule,
    late_after_setting,
    PunchEvent,
    compose_punch_datetime,
    compute_day,
    normalize_direction,
    shift_from_strings,
    wall_clock,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.secret_box import decrypt_secret
from airfare_management.infrastructure.schema import new_id, utc_now
from airfare_management.infrastructure.time_tracking_schema import (
    TtAlertLogRow,
    TtAlertQueueRow,
    TtAlertRuleRow,
    TtAttendanceDayRow,
    TtBiometricConnectionRow,
    TtCalendarExceptionRow,
    TtCompanyAlertSettingsRow,
    TtEmployeeShiftRow,
    TtPunchRawRow,
    TtShiftRow,
    TtSyncRejectRow,
    TtSyncRunRow,
)

LOGGER = logging.getLogger("airfare.time_tracking")

DEFAULT_ALERT_RULES: list[dict[str, Any]] = [
    # late: fires at shift_start + grace + company alert_buffer (offset unused)
    {"alert_type": "late", "anchor": "grace_plus_buffer", "offset_minutes": 0, "recipients": "both", "template_key": "tt_late"},
    # escalations: minutes AFTER grace+buffer fire point (no punch yet)
    {"alert_type": "not_reported_1h", "anchor": "grace_plus_buffer", "offset_minutes": 60, "recipients": "both", "template_key": "tt_not_reported_1h"},
    {"alert_type": "escalation_2h", "anchor": "grace_plus_buffer", "offset_minutes": 120, "recipients": "escalation", "template_key": "tt_escalation"},
    {"alert_type": "missing_out", "anchor": "shift_end", "offset_minutes": 60, "recipients": "both", "template_key": "tt_missing_out"},
]


def ensure_default_alert_rules(session: Session, company_id: str) -> int:
    existing = {
        r.alert_type
        for r in session.scalars(
            select(TtAlertRuleRow).where(TtAlertRuleRow.company_id == company_id)
        )
    }
    created = 0
    now = utc_now()
    for spec in DEFAULT_ALERT_RULES:
        if spec["alert_type"] in existing:
            continue
        session.add(
            TtAlertRuleRow(
                id=new_id(),
                company_id=company_id,
                alert_type=spec["alert_type"],
                anchor=spec["anchor"],
                offset_minutes=int(spec["offset_minutes"]),
                recipients=spec["recipients"],
                template_key=spec["template_key"],
                batch_mode=True,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )
        created += 1
    return created


def _payload_hash(event_time: datetime, direction: str) -> str:
    raw = f"{event_time.isoformat()}|{normalize_direction(direction)}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _employee_map(session: Session, company_id: str) -> dict[str, UUID]:
    """Map biometric iUserID → employee id (codes like 0001 and device ids like 1).

    Uses the full People master (any home company). One biometric feed serves the
    whole group; company-scoped mapping was rejecting punches for staff whose
    master row lives under another company_id. Prefer the sync company's own
    employees when the same code exists more than once.
    """
    rows = list(
        session.scalars(select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None)))
    )
    # Prefer TT company, then active — process least-preferred first so later writes win.
    rows.sort(
        key=lambda r: (
            0 if str(getattr(r, "company_id", "") or "") == str(company_id) else 1,
            0 if bool(getattr(r, "active", True)) else 1,
            str(getattr(r, "code", "") or ""),
        ),
        reverse=True,
    )
    mapping: dict[str, UUID] = {}
    for r in rows:
        code = str(r.code).strip().upper()
        if not code:
            continue
        aliases = [code]
        if code.isdigit():
            aliases.extend(
                [
                    str(int(code)),
                    code.lstrip("0") or "0",
                    code.zfill(4),
                    code.zfill(5),
                ]
            )
        for alias in aliases:
            mapping[alias] = r.id
    return mapping


def _resolve_employee_id(emp_map: dict[str, UUID], raw_user_id: object) -> UUID | None:
    code = str(raw_user_id or "").strip().upper()
    if not code:
        return None
    if code in emp_map:
        return emp_map[code]
    if code.isdigit():
        return (
            emp_map.get(str(int(code)))
            or emp_map.get(code.zfill(4))
            or emp_map.get(code.zfill(5))
        )
    return None


def upsert_source_rows(
    session: Session,
    *,
    company_id: str,
    rows: list[dict[str, Any]],
) -> tuple[int, int, int, int]:
    """Upsert punches by (company, source punch id). Returns inserted, updated, skipped, rejected."""
    emp_map = _employee_map(session, company_id)
    inserted = updated = skipped = rejected = 0
    now = utc_now()
    punch_ids = [int(r["iAttendanceId"]) for r in rows if r.get("iAttendanceId") is not None]
    existing_by_id: dict[int, TtPunchRawRow] = {}
    if punch_ids:
        # Chunk IN lists for MSSQL parameter limits
        for i in range(0, len(punch_ids), 500):
            chunk = punch_ids[i : i + 500]
            for existing in session.scalars(
                select(TtPunchRawRow).where(
                    TtPunchRawRow.company_id == company_id,
                    TtPunchRawRow.source_punch_id.in_(chunk),
                )
            ):
                existing_by_id[int(existing.source_punch_id)] = existing
    already_rejected: set[int] = set()
    unseen_ids = [pid for pid in punch_ids if pid not in existing_by_id]
    for i in range(0, len(unseen_ids), 500):
        chunk = unseen_ids[i : i + 500]
        already_rejected.update(
            int(pid)
            for pid in session.scalars(
                select(TtSyncRejectRow.source_punch_id).where(
                    TtSyncRejectRow.company_id == company_id,
                    TtSyncRejectRow.source_punch_id.in_(chunk),
                )
            )
            if pid is not None
        )

    reject_budget = 200
    for row in rows:
        punch_id = int(row["iAttendanceId"])
        code = str(row.get("iUserID") or "").strip()
        direction = normalize_direction(str(row.get("Direction") or ""))
        event_dt = row["event_time"]
        if not isinstance(event_dt, datetime):
            continue
        if event_dt.tzinfo is not None:
            event_dt = wall_clock(event_dt)
        event_date = event_dt.date()
        emp_id = _resolve_employee_id(emp_map, code)
        if emp_id is None:
            if rejected < reject_budget and punch_id not in already_rejected:
                already_rejected.add(punch_id)
                session.add(
                    TtSyncRejectRow(
                        id=new_id(),
                        company_id=company_id,
                        source_punch_id=punch_id,
                        employee_code=code or "?",
                        reason="unknown_employee_code",
                        created_at=now,
                    )
                )
            rejected += 1
            continue
        digest = _payload_hash(event_dt, direction)
        existing = existing_by_id.get(punch_id)
        if existing is None:
            session.add(
                TtPunchRawRow(
                    id=new_id(),
                    company_id=company_id,
                    source_punch_id=punch_id,
                    employee_code=code,
                    employee_id=emp_id,
                    event_date=event_date,
                    event_time=event_dt,
                    direction=direction,
                    payload_hash=digest,
                    is_manual=False,
                    created_at=now,
                    updated_at=now,
                )
            )
            inserted += 1
        elif existing.payload_hash != digest:
            existing.event_date = event_date
            existing.event_time = event_dt
            existing.direction = direction
            existing.payload_hash = digest
            existing.employee_code = code
            existing.employee_id = emp_id
            existing.updated_at = now
            updated += 1
        else:
            skipped += 1
    return inserted, updated, skipped, rejected


def fetch_remote_punches(
    conn: TtBiometricConnectionRow,
    *,
    watermark: int,
    lookback_hours: int,
    max_rows: int = 50_000,
) -> list[dict[str, Any]]:
    """Pull new + lookback punches from external MSSQL (pyodbc).

    Watermark is primary. Never use bare ``iAttendanceId > 0`` with OR lookback —
    that scans full history (~400k+ rows) and hangs Sync / leaves Attendance empty.
    """
    import pyodbc

    from airfare_management.application.time_tracking_ops import build_biometric_odbc_cs

    password = decrypt_secret(conn.password_encrypted)
    cs = build_biometric_odbc_cs(
        host=conn.host,
        port=conn.port,
        database_name=conn.database_name,
        username=conn.username,
        password=password,
        trust_server_certificate=conn.trust_server_certificate,
        login_timeout=15,
    )
    table = (conn.table_name or "esslpunchlog").replace("]", "").replace("[", "")
    lookback_start = datetime.now(UTC) - timedelta(hours=max(1, int(lookback_hours or 48)))
    lookback_date = lookback_start.date()
    wm = max(0, int(watermark or 0))
    # Cap hard — Sync Now runs in the API worker; huge batches freeze the UI.
    top_n = min(int(max_rows), 5_000)

    if wm <= 0:
        # First sync: today + yesterday only (fast path for Attendance "time is not coming")
        today = date.today()
        from_day = today - timedelta(days=1)
        sql = f"""
            SELECT TOP ({top_n}) iAttendanceId, iUserID, Direction, dEventDate, sEventTime
            FROM [{table}]
            WHERE dEventDate >= ?
            ORDER BY iAttendanceId DESC
        """
        params: tuple[Any, ...] = (from_day,)
    else:
        id_floor = max(0, wm - 50_000)
        sql = f"""
            SELECT TOP ({top_n}) iAttendanceId, iUserID, Direction, dEventDate, sEventTime
            FROM [{table}]
            WHERE iAttendanceId > ?
               OR (iAttendanceId > ? AND dEventDate >= ?)
            ORDER BY iAttendanceId
        """
        params = (wm, id_floor, lookback_date)

    out: list[dict[str, Any]] = []
    with pyodbc.connect(cs, timeout=30) as cx:
        cur = cx.cursor()
        cur.execute(sql, params)
        while True:
            batch = cur.fetchmany(1000)
            if not batch:
                break
            for r in batch:
                event_time = compose_punch_datetime(
                    r.dEventDate,
                    r.sEventTime,
                    site_tz_name="Asia/Bahrain",
                )
                if event_time is None:
                    continue
                out.append(
                    {
                        "iAttendanceId": int(r.iAttendanceId),
                        "iUserID": r.iUserID,
                        "Direction": r.Direction,
                        "event_time": event_time,
                    }
                )
            if len(out) >= top_n:
                break
    return out


def run_sync(
    session: Session,
    *,
    company_id: str,
    trigger: str = "schedule",
) -> dict[str, Any]:
    conn = session.scalar(
        select(TtBiometricConnectionRow).where(
            TtBiometricConnectionRow.company_id == company_id,
            TtBiometricConnectionRow.is_active == True,  # noqa: E712 — MSSQL rejects IS 1 from .is_(True)
        )
    )
    if conn is None:
        return {"ok": False, "error": "no_active_connection"}

    ensure_default_alert_rules(session, company_id)
    run = TtSyncRunRow(
        id=new_id(),
        company_id=company_id,
        started_at=utc_now(),
        trigger=trigger,
        status="running",
        watermark_before=conn.last_watermark,
        watermark_after=conn.last_watermark,
    )
    session.add(run)
    session.flush()

    try:
        rows = fetch_remote_punches(
            conn,
            watermark=conn.last_watermark,
            lookback_hours=conn.lookback_hours,
        )
        inserted, updated, skipped, rejected = upsert_source_rows(
            session, company_id=company_id, rows=rows
        )
        max_id = conn.last_watermark
        for r in rows:
            max_id = max(max_id, int(r["iAttendanceId"]))
        conn.last_watermark = max_id
        conn.last_success_at = utc_now()
        conn.consecutive_failures = 0
        conn.updated_at = utc_now()
        run.fetched = len(rows)
        run.inserted = inserted
        run.updated = updated
        run.skipped = skipped
        run.rejected = rejected
        run.watermark_after = max_id
        run.status = "success"
        run.finished_at = utc_now()
        touched_dates = {r["event_time"].date() for r in rows}
        for d in touched_dates or {date.today()}:
            recompute_company_day(session, company_id=company_id, work_date=d)
        evaluate_alerts(session, company_id=company_id, work_date=date.today())
        session.commit()
        return {
            "ok": True,
            "run_id": run.id,
            "fetched": len(rows),
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "rejected": rejected,
            "watermark": max_id,
            "last_success_at": conn.last_success_at.isoformat() if conn.last_success_at else None,
        }
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        conn = session.scalar(
            select(TtBiometricConnectionRow).where(TtBiometricConnectionRow.company_id == company_id)
        )
        if conn:
            conn.consecutive_failures = int(conn.consecutive_failures or 0) + 1
            conn.updated_at = utc_now()
        run2 = TtSyncRunRow(
            id=new_id(),
            company_id=company_id,
            started_at=utc_now(),
            finished_at=utc_now(),
            trigger=trigger,
            status="failed",
            error_message=str(exc)[:2000],
            watermark_before=conn.last_watermark if conn else 0,
            watermark_after=conn.last_watermark if conn else 0,
        )
        session.add(run2)
        session.commit()
        LOGGER.exception("time_tracking_sync_failed company=%s", company_id)
        return {"ok": False, "error": str(exc)[:500], "consecutive_failures": conn.consecutive_failures if conn else 0}


def late_after_minutes(settings: TtCompanyAlertSettingsRow | None) -> int:
    return late_after_setting(getattr(settings, "late_after_minutes", None))


def company_late_after_minutes(session: Session, company_id: str) -> int:
    return late_after_minutes(
        session.scalar(select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id))
    )


def company_early_out_grace_minutes(session: Session, company_id: str) -> int:
    """Early-out grace UI removed — always 0 (any leave before shift end counts)."""
    from airfare_management.domain.time_attendance import DEFAULT_EARLY_OUT_GRACE_MINUTES

    _ = (session, company_id)
    return DEFAULT_EARLY_OUT_GRACE_MINUTES


def _minutes_setting(value: Any, default: int) -> int:
    return default if value is None or value == "" else int(value)


def overtime_rule(shift_row: TtShiftRow) -> OvertimeRule:
    return OvertimeRule(
        enabled=bool(shift_row.ot_enabled),
        min_minutes=int(shift_row.ot_min_minutes or 0),
        max_minutes=int(shift_row.ot_max_minutes or 0),
        after_minutes=int(shift_row.ot_after_minutes or 0),
        before_shift=bool(shift_row.ot_before_shift),
    )


def _shift_for_employee(
    session: Session, company_id: str, employee_id: UUID, work_date: date
) -> TtShiftRow | None:
    """Resolve shift for employee — prefer TT company assignment, else any company."""

    def _lookup(cid: str | None) -> TtShiftRow | None:
        q = select(TtEmployeeShiftRow).where(
            TtEmployeeShiftRow.employee_id == employee_id,
            TtEmployeeShiftRow.deleted_at.is_(None),
            TtEmployeeShiftRow.effective_from <= work_date,
            or_(
                TtEmployeeShiftRow.effective_to.is_(None),
                TtEmployeeShiftRow.effective_to >= work_date,
            ),
        )
        if cid:
            q = q.where(TtEmployeeShiftRow.company_id == cid)
        assign = session.scalar(q.order_by(TtEmployeeShiftRow.effective_from.desc()).limit(1))
        if assign is None:
            return None
        return session.get(TtShiftRow, assign.shift_id)

    return _lookup(company_id) or _lookup(None)


_ATT_EXCLUDED_EMPLOYMENT = frozenset(
    {"inactive", "terminated", "cancelled", "canceled", "exit", "resigned"}
)


def _master_employees_for_attendance(session: Session, *, work_date: date) -> list[EmployeeRow]:
    """All active People-master employees (any company) for attendance coverage."""
    rows = list(
        session.scalars(
            select(EmployeeRow).where(
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712 — MSSQL rejects IS 1 from .is_(True)
                EmployeeRow.join_date <= work_date,
            )
        )
    )
    out: list[EmployeeRow] = []
    for emp in rows:
        status = (getattr(emp, "employment_status", None) or "active").strip().lower()
        if status in _ATT_EXCLUDED_EMPLOYMENT:
            continue
        out.append(emp)
    return out


def recompute_company_day(session: Session, *, company_id: str, work_date: date) -> int:
    from airfare_management.application.leave_tracker import employee_ids_on_leave
    from airfare_management.application.tt_workplace import (
        employee_ids_with_approved_absence,
        sync_eval_messages_for_day,
    )

    cal = session.scalar(
        select(TtCalendarExceptionRow).where(
            TtCalendarExceptionRow.company_id == company_id,
            TtCalendarExceptionRow.exception_date == work_date,
        )
    )
    cal_type = cal.exception_type if cal else None
    late_after = company_late_after_minutes(session, company_id)
    early_grace = company_early_out_grace_minutes(session, company_id)
    # Leave / approved absence: union across every home company represented on master.
    employees = _master_employees_for_attendance(session, work_date=work_date)
    home_companies = {str(e.company_id) for e in employees if e.company_id} | {company_id}
    on_leave_ids: set[str] = set()
    for home in home_companies:
        on_leave_ids |= employee_ids_on_leave(session, company_id=home, work_date=work_date)
        on_leave_ids |= employee_ids_with_approved_absence(
            session, company_id=home, work_date=work_date
        )
    # SAP TE20 window: only today's open days stay "pending" before late cutoff.
    today_local = _local_now("Asia/Bahrain").date()
    eval_now = _local_now("Asia/Bahrain") if work_date == today_local else None
    day_rows: list[TtAttendanceDayRow] = []
    count = 0
    now = utc_now()
    for emp in employees:
        punches = list(
            session.scalars(
                select(TtPunchRawRow).where(
                    TtPunchRawRow.company_id == company_id,
                    TtPunchRawRow.employee_id == emp.id,
                    TtPunchRawRow.event_date == work_date,
                )
            )
        )
        shift_row = _shift_for_employee(session, company_id, emp.id, work_date)
        # overnight: also include next-morning OUT punches when overnight
        if shift_row and shift_row.is_overnight:
            nxt = work_date + timedelta(days=1)
            extra = list(
                session.scalars(
                    select(TtPunchRawRow).where(
                        TtPunchRawRow.company_id == company_id,
                        TtPunchRawRow.employee_id == emp.id,
                        TtPunchRawRow.event_date == nxt,
                        TtPunchRawRow.direction == "OUT",
                    )
                )
            )
            punches.extend(extra)

        pending = session.scalar(
            select(TtAlertLogRow.id).where(
                TtAlertLogRow.company_id == company_id,
                TtAlertLogRow.employee_id == emp.id,
                TtAlertLogRow.work_date == work_date,
                TtAlertLogRow.alert_type == "not_reported_1h",
                TtAlertLogRow.status.in_(("sent", "queued")),
            )
        )
        shift = None
        if shift_row and not shift_row.deleted_at:
            # Shift Late Mark wins when set; otherwise company late-after rule.
            shift_late = int(getattr(shift_row, "grace_minutes", 0) or 0)
            shift = shift_from_strings(
                shift_row.start_time,
                shift_row.end_time,
                grace_minutes=shift_late if shift_late > 0 else late_after,
                half_day_minutes=shift_row.half_day_minutes,
                full_day_minutes=int(
                    getattr(shift_row, "full_day_minutes", None) or shift_row.half_day_minutes or 0
                ),
                is_overnight=shift_row.is_overnight,
                weekly_off_days=shift_row.weekly_off_days or "",
                overtime=overtime_rule(shift_row),
            )
        result = compute_day(
            work_date=work_date,
            punches=[PunchEvent(p.direction, p.event_time) for p in punches],
            shift=shift,
            calendar_type=cal_type,
            absent_pending=bool(pending) and not any(
                normalize_direction(p.direction) == "IN" for p in punches
            ),
            evaluation_now=eval_now,
            on_leave=str(emp.id) in on_leave_ids,
            early_out_grace_minutes=early_grace,
        )
        row = session.scalar(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company_id,
                TtAttendanceDayRow.employee_id == emp.id,
                TtAttendanceDayRow.work_date == work_date,
            )
        )
        if row is None:
            row = TtAttendanceDayRow(
                id=new_id(),
                company_id=company_id,
                employee_id=emp.id,
                work_date=work_date,
                status=result.status,
                computed_at=now,
            )
            session.add(row)
        computed = {
            "shift_id": shift_row.id if shift_row else None,
            "first_in": result.first_in,
            "last_out": result.last_out,
            "worked_minutes": result.worked_minutes,
            "late_minutes": result.late_minutes,
            "early_out_minutes": result.early_out_minutes,
            "overtime_minutes": result.overtime_minutes,
            "status": result.status,
        }
        # Recompute runs on every sync; skip unchanged days so audit_log only records real changes.
        if row in session.new or any(
            not _same_stored_value(getattr(row, k), v) for k, v in computed.items()
        ):
            for key, value in computed.items():
                setattr(row, key, value)
            row.computed_at = now
        day_rows.append(row)
        count += 1
    sync_eval_messages_for_day(session, company_id=company_id, work_date=work_date, day_rows=day_rows)
    return count


def _same_stored_value(current: Any, new: Any) -> bool:
    """Equality that survives the DATETIMEOFFSET round-trip.

    compute_day yields naive wall-clock datetimes; MSSQL stores them as +00:00 and
    returns them tz-aware, so a plain ``==`` would report every day as changed.
    """
    if isinstance(current, datetime) and isinstance(new, datetime):
        if current.tzinfo is not None:
            current = current.astimezone(UTC).replace(tzinfo=None)
        if new.tzinfo is not None:
            new = new.astimezone(UTC).replace(tzinfo=None)
    return current == new


def _digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def normalize_whatsapp_number(value: str) -> str:
    """Digits-only WhatsApp destination (Evolution expects country code, no +)."""
    return _digits(value)


def parse_extra_whatsapp_numbers(value: str | None, *, max_numbers: int = 20) -> list[str]:
    """Split newline/comma/semicolon lists into unique digits-only WhatsApp destinations."""
    raw = (value or "").replace(";", "\n").replace(",", "\n")
    out: list[str] = []
    seen: set[str] = set()
    limit = max(1, min(100, int(max_numbers or 20)))
    for part in raw.splitlines():
        digits = normalize_whatsapp_number(part)
        if not digits or digits in seen:
            continue
        seen.add(digits)
        out.append(digits)
        if len(out) >= limit:
            break
    return out


def serialize_extra_whatsapp_numbers(value: str | None) -> str:
    """Persist extra numbers as one digits-only destination per line."""
    return "\n".join(parse_extra_whatsapp_numbers(value))


def upsert_company_alert_settings(
    session: Session,
    *,
    company_id: str,
    hr_whatsapp: str,
    escalation_whatsapp: str,
    digest_time: str,
    batch_alerts: bool,
    timezone: str,
    alert_buffer_minutes: int,
    late_after_minutes: int | None = None,
    early_out_grace_minutes: int | None = None,
    extra_whatsapp: str | None = None,
) -> tuple[TtCompanyAlertSettingsRow, dict[str, int]]:
    """Persist company WA settings; refresh pending queue when HR/escalation numbers change."""
    now = utc_now()
    row = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id)
    )
    old_hr = normalize_whatsapp_number(row.hr_whatsapp if row else "")
    old_esc = normalize_whatsapp_number(row.escalation_whatsapp if row else "")
    new_hr = normalize_whatsapp_number(hr_whatsapp)
    new_esc = normalize_whatsapp_number(escalation_whatsapp)
    if row is None:
        row = TtCompanyAlertSettingsRow(id=new_id(), company_id=company_id, updated_at=now)
        session.add(row)
    row.hr_whatsapp = new_hr
    row.escalation_whatsapp = new_esc
    if extra_whatsapp is not None:
        row.extra_whatsapp = serialize_extra_whatsapp_numbers(extra_whatsapp)
    row.digest_time = digest_time
    row.batch_alerts = batch_alerts
    row.timezone = timezone
    row.wa_provider = "evolution"
    # WA buffer + early-out grace UIs removed — persist fixed zeros.
    _ = (alert_buffer_minutes, early_out_grace_minutes)
    row.alert_buffer_minutes = 0
    row.early_out_grace_minutes = 0
    if late_after_minutes is not None:
        row.late_after_minutes = max(0, min(int(late_after_minutes), 240))
    row.updated_at = now
    session.flush()
    recipient_sync = {"queue_updated": 0, "logs_updated": 0}
    if old_hr != new_hr or old_esc != new_esc:
        recipient_sync = refresh_pending_alert_recipients(
            session,
            company_id=company_id,
            old_hr=old_hr,
            new_hr=new_hr,
            old_esc=old_esc,
            new_esc=new_esc,
        )
    ensure_default_alert_rules(session, company_id)
    return row, recipient_sync


def refresh_pending_alert_recipients(
    session: Session,
    *,
    company_id: str,
    old_hr: str,
    new_hr: str,
    old_esc: str,
    new_esc: str,
) -> dict[str, int]:
    """Rewrite pending queue/log recipients when saved HR or escalation numbers change."""
    if old_hr == new_hr and old_esc == new_esc:
        return {"queue_updated": 0, "logs_updated": 0}
    queue_updated = logs_updated = 0
    items = list(
        session.scalars(
            select(TtAlertQueueRow).where(
                TtAlertQueueRow.company_id == company_id,
                TtAlertQueueRow.status == "pending",
            )
        )
    )
    for item in items:
        try:
            payload = json.loads(item.payload_json)
        except json.JSONDecodeError:
            continue
        log_id = payload.get("alert_log_id")
        log = session.get(TtAlertLogRow, log_id) if log_id else None
        if log is None or log.status != "queued":
            continue
        current = normalize_whatsapp_number(str(payload.get("to") or log.recipient or ""))
        role = (log.recipient_role or "").lower()
        new_to: str | None = None
        if role == "hr" and old_hr and current == old_hr and new_hr:
            new_to = new_hr
        elif role == "escalation" and old_esc and current == old_esc and new_esc:
            new_to = new_esc
        elif role == "rm" and log.fallback_used and old_hr and current == old_hr and new_hr:
            new_to = new_hr
        if not new_to or new_to == current:
            continue
        payload["to"] = new_to
        item.payload_json = json.dumps(payload)
        log.recipient = new_to
        queue_updated += 1
        logs_updated += 1
    return {"queue_updated": queue_updated, "logs_updated": logs_updated}


def resolve_manager_whatsapp(session: Session, emp: EmployeeRow) -> tuple[str, bool]:
    """Return (number, used_hr_fallback); manager matched by employee code or full name."""
    from airfare_management.application.tt_alert_dispatch import (
        resolve_manager_whatsapp as _resolve,
    )

    return _resolve(session, emp)


def _local_now(timezone_name: str) -> datetime:
    """Company wall-clock 'now' (naive) for comparing against shift-local fire times."""
    from zoneinfo import ZoneInfo

    name = (timezone_name or "Asia/Bahrain").strip() or "Asia/Bahrain"
    try:
        z = ZoneInfo(name)
    except Exception:  # noqa: BLE001
        z = ZoneInfo("Asia/Bahrain")
    return datetime.now(z).replace(tzinfo=None)


def evaluate_alerts(session: Session, *, company_id: str, work_date: date) -> int:
    """Evaluate ladder; queue text reports (manager = own team first, then HR summary)."""
    from airfare_management.application.tt_alert_dispatch import evaluate_alerts_text_reports

    return evaluate_alerts_text_reports(session, company_id=company_id, work_date=work_date)


def process_alert_queue(
    session: Session, *, limit: int = 50, company_id: str | None = None
) -> dict[str, int]:
    """Send pending WhatsApp queue items via Evolution (PDF media or text).

    When ``company_id`` is set, only that tenant's pending rows are drained.
    """
    from airfare_management.application.time_tracking_ops import heal_evolution_before_send, learn_failure
    from airfare_management.application.tt_alert_dispatch import send_queue_item_media_or_text

    now = utc_now()
    filters = [
        TtAlertQueueRow.status == "pending",
        TtAlertQueueRow.next_attempt_at <= now,
    ]
    if company_id:
        filters.append(TtAlertQueueRow.company_id == str(company_id))
    items = list(
        session.scalars(
            select(TtAlertQueueRow)
            .where(*filters)
            .order_by(TtAlertQueueRow.created_at)
            .limit(limit)
        )
    )
    sent = failed = skipped = 0
    heal = heal_evolution_before_send()
    for item in items:
        payload = json.loads(item.payload_json)
        to = str(payload.get("to") or "")
        text = str(payload.get("text") or "")
        media_path = str(payload.get("media_path") or "")
        log_id = payload.get("alert_log_id")
        try:
            from airfare_management.config import get_settings
            from airfare_management.whatsapp.client import EvolutionClient

            app_settings = get_settings()
            if not to or (not text and not media_path):
                raise RuntimeError("alert payload missing to/(text|media_path)")
            # Suppress legacy per-employee resolved plain-text spam (pre-PDF digest).
            template_key = str(payload.get("template_key") or "")
            if template_key == "tt_resolved" and not media_path:
                item.status = "skipped"
                item.attempts += 1
                item.last_error = "suppressed_legacy_resolved_text_use_pdf_digest"
                skipped += 1
                if log_id:
                    log = session.get(TtAlertLogRow, log_id)
                    if log:
                        log.status = "skipped"
                        log.error_message = item.last_error
                continue
            if not app_settings.evolution_enabled:
                # Infrastructure off — keep pending; do not burn retry budget.
                item.last_error = "evolution_disabled"
                item.next_attempt_at = now + timedelta(minutes=5)
                skipped += 1
                continue
            if not heal.get("ready"):
                # QR / session not Connected — keep pending without consuming attempts
                # so messages still send after Settings → WhatsApp scan.
                item.last_error = str(heal.get("error") or "evolution_not_ready")[:500]
                item.next_attempt_at = now + timedelta(seconds=45)
                skipped += 1
                continue
            client = EvolutionClient(
                base_url=app_settings.evolution_base_url,
                api_key=app_settings.evolution_api_key,
            )
            instance = str(heal.get("instance") or app_settings.whatsapp_default_instance)
            send_queue_item_media_or_text(
                client,
                instance=instance,
                to=to,
                text=text,
                payload=payload,
                max_bytes=int(app_settings.whatsapp_max_attachment_bytes),
            )

            item.status = "sent"
            item.attempts += 1
            item.last_error = None
            sent += 1
            learn_failure(
                "send_ok",
                fix_key="instance_close",
                resolution="send_media_ok" if media_path else "send_text_ok",
                worked=True,
            )
            if log_id:
                log = session.get(TtAlertLogRow, log_id)
                if log:
                    log.status = "sent"
        except Exception as exc:  # noqa: BLE001
            item.attempts += 1
            item.last_error = str(exc)[:500]
            learn_failure(str(exc), fix_key="unreachable", resolution="send_failed", worked=False)
            heal = heal_evolution_before_send()
            if item.attempts >= 5:
                item.status = "dead"
                failed += 1
                if log_id:
                    log = session.get(TtAlertLogRow, log_id)
                    if log:
                        log.status = "failed"
                        log.error_message = item.last_error
            else:
                item.next_attempt_at = now + timedelta(minutes=2**item.attempts)
                failed += 1
    session.commit()
    return {
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
        "pending": len(items),
        "heal": {"ready": bool(heal.get("ready")), "instance": heal.get("instance")},
    }


def send_tt_test_whatsapp(
    session: Session,
    *,
    company_id: str,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Immediate sample text report to HR (summary) + one manager (own team only).

    When *settings* is provided, upsert alert settings first so test send always
    uses the numbers shown in the UI (not stale DB values).
    """
    from airfare_management.application.time_tracking_ops import heal_evolution_before_send
    from airfare_management.application.tt_alert_dispatch import send_queue_item_media_or_text
    from airfare_management.application.tt_wa_text_report import (
        ReportLine,
        build_manager_index,
        format_hr_report,
        format_manager_report,
    )
    from airfare_management.config import get_settings
    from airfare_management.infrastructure.schema import CompanyRow

    settings_saved = False
    recipient_sync: dict[str, int] = {"queue_updated": 0, "logs_updated": 0}
    if settings is not None:
        row, recipient_sync = upsert_company_alert_settings(
            session,
            company_id=company_id,
            hr_whatsapp=str(settings.get("hr_whatsapp") or ""),
            escalation_whatsapp=str(settings.get("escalation_whatsapp") or ""),
            digest_time=str(settings.get("digest_time") or "09:30"),
            batch_alerts=bool(settings.get("batch_alerts", True)),
            timezone=str(settings.get("timezone") or "Asia/Bahrain"),
            alert_buffer_minutes=_minutes_setting(settings.get("alert_buffer_minutes"), 15),
            late_after_minutes=settings.get("late_after_minutes"),
        )
        settings_saved = True
        hr = normalize_whatsapp_number(row.hr_whatsapp)
        session.flush()
    else:
        settings_row = session.scalar(
            select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id)
        )
        hr = normalize_whatsapp_number(settings_row.hr_whatsapp if settings_row else "")
    if not hr:
        raise DomainError(
            "hr_whatsapp_required",
            "Save HR WhatsApp first (Company WhatsApp settings), then Send test WhatsApp.",
        )

    from airfare_management.whatsapp.client import EvolutionClient

    company = session.get(CompanyRow, company_id)
    company_name = company.name if company else ""
    today = date.today()
    first_in = datetime(today.year, today.month, today.day, 7, 42)

    emps = list(
        session.scalars(
            select(EmployeeRow)
            .where(
                EmployeeRow.company_id == company_id,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            )
            .order_by(EmployeeRow.code)
            .limit(40)
        )
    )
    if not emps:
        raise DomainError("no_employees", "Add at least one active employee before Send test WhatsApp.")

    index = build_manager_index(session, company_id)
    late_after = company_late_after_minutes(session, company_id)

    def line_for(emp: EmployeeRow, i: int) -> ReportLine:
        manager, mgr_row = index.lookup(emp)
        no_punch = i % 4 == 3
        return ReportLine(
            employee_id=emp.id,
            name=emp.full_name,
            code=emp.code,
            kind="no_punch" if no_punch else "late",
            shift_start="07:00",
            first_in=None if no_punch else first_in,
            late_minutes=0 if no_punch else 42,
            manager=manager,
            manager_code=(mgr_row.code if mgr_row is not None else "") or "",
            sub_section=(emp.sub_section or "").strip(),
            status="Absent" if no_punch else "Late",
        )

    sample = emps[:8]
    hr_lines = [line_for(e, i) for i, e in enumerate(sample)]
    rm_num, rm_fallback, rm_name, rm_lines = "", True, "", []
    for emp in emps:
        name, mgr = index.lookup(emp)
        num = normalize_whatsapp_number(getattr(mgr, "whatsapp_mobile", "") or "") if mgr else ""
        if num and num != hr:
            team = [e for e in emps if index.lookup(e)[0] == name][:6]
            rm_num, rm_fallback, rm_name = num, False, name
            rm_lines = [line_for(e, i) for i, e in enumerate(team)]
            break
    sample_emp = emps[0]

    app_settings = get_settings()
    heal = heal_evolution_before_send()
    if not app_settings.evolution_enabled:
        raise DomainError("evolution_disabled", "Evolution WhatsApp is disabled in server settings.")
    if not heal.get("ready"):
        raise DomainError(
            "evolution_not_ready",
            f"Evolution not ready: {heal.get('error') or 'heal failed'}. "
            "Open Settings → WhatsApp, scan QR until Connected, then retry.",
        )

    client = EvolutionClient(
        base_url=app_settings.evolution_base_url,
        api_key=app_settings.evolution_api_key,
    )
    instance = str(heal.get("instance") or app_settings.whatsapp_default_instance)
    live = client.live_state(instance)
    if live != "open":
        raise DomainError(
            "evolution_not_open",
            f"WhatsApp instance '{instance}' is '{live}' (not Connected). "
            "Scan QR in Settings → WhatsApp, wait until Connected, then Send test again.",
        )
    now = utc_now()
    stamp = now.strftime("%H%M%S")
    results: list[dict[str, Any]] = []
    max_bytes = int(app_settings.whatsapp_max_attachment_bytes)
    hr_text = format_hr_report(
        alert_type="test",
        work_date=today,
        lines=hr_lines,
        managers_sent={rm_name} if rm_num else set(),
        late_after=late_after,
        company_name=company_name,
    )
    rm_text = (
        format_manager_report(
            alert_type="test",
            work_date=today,
            manager_name=rm_name,
            lines=rm_lines,
            late_after=late_after,
            company_name=company_name,
        )
        if rm_num
        else ""
    )

    def send_text(*, role: str, number: str, text: str, rows: int, fallback: bool) -> None:
        try:
            if client.live_state(instance) != "open":
                raise DomainError("evolution_not_open", "WhatsApp dropped before send. Re-scan QR.")
            send_queue_item_media_or_text(
                client, instance=instance, to=number, text=text, payload={}, max_bytes=max_bytes
            )
        except Exception as exc:  # noqa: BLE001
            from airfare_management.whatsapp.client import is_connection_closed_error

            err = str(exc)[:300]
            if is_connection_closed_error(exc):
                err = f"{err} — WhatsApp session closed. Use Heal Evolution (or scan QR), then retry."
            results.append({"to": number, "role": role, "ok": False, "error": err})
            return
        session.add(
            TtAlertLogRow(
                id=new_id(),
                company_id=company_id,
                employee_id=sample_emp.id,
                work_date=today,
                alert_type=f"test_{stamp}_{role}",
                recipient=number,
                recipient_role=role,
                message_body=text[:4000],
                status="sent",
                fallback_used=fallback,
                created_at=now,
            )
        )
        results.append({"to": number, "role": role, "ok": True, "fallback_used": fallback, "rows": rows})

    if rm_num:
        send_text(role="rm", number=rm_num, text=rm_text, rows=len(rm_lines), fallback=rm_fallback)
    send_text(role="hr", number=hr, text=hr_text, rows=len(hr_lines), fallback=False)

    session.commit()
    return {
        "ok": any(r.get("ok") for r in results),
        "instance": instance,
        "sample_employee": f"{sample_emp.code} — {sample_emp.full_name}",
        "message_preview": hr_text,
        "manager_preview": rm_text,
        "format": "text",
        "hr_rows": len(hr_lines),
        "rm_rows": len(rm_lines),
        "results": results,
        "settings_saved": settings_saved,
        "hr_whatsapp": hr,
        "recipient_sync": recipient_sync,
        "hint": (
            "Manager message sent first (own team), then HR summary."
            if rm_num
            else "HR summary sent. No reporting manager has a WhatsApp number yet — "
            "add them under Reporting managers."
        ),
    }


def sync_all_companies(session: Session, *, trigger: str = "schedule") -> list[dict[str, Any]]:
    companies = list(
        session.scalars(
            select(TtBiometricConnectionRow.company_id).where(
                TtBiometricConnectionRow.is_active == True  # noqa: E712 — MSSQL rejects IS 1
            )
        )
    )
    results = []
    for cid in companies:
        results.append(run_sync(session, company_id=str(cid), trigger=trigger))
        process_alert_queue(session)
        try:
            session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
    return results


def shifts_overlap(a_start: str, a_end: str, a_overnight: bool, b_start: str, b_end: str, b_overnight: bool) -> bool:
    """Simple minute-of-week overlap check for same-day shift windows (incl overnight)."""

    def windows(start: str, end: str, overnight: bool) -> list[tuple[int, int]]:
        sh, sm = map(int, start.split(":")[:2])
        eh, em = map(int, end.split(":")[:2])
        s = sh * 60 + sm
        e = eh * 60 + em
        if overnight or e <= s:
            return [(s, 24 * 60), (0, e)]
        return [(s, e)]

    for x0, x1 in windows(a_start, a_end, a_overnight):
        for y0, y1 in windows(b_start, b_end, b_overnight):
            if x0 < y1 and y0 < x1:
                return True
    return False
