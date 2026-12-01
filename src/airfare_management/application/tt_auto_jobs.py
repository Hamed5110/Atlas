"""Server-side Auto biometric sync + Auto WhatsApp digests (survive browser close).

UI Start/Stop persists flags on ``tt_company_alert_settings.auto_jobs_json``.
The in-process TT scheduler ticks this module; uvicorn must stay up.
"""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

LOGGER = logging.getLogger("airfare.tt_auto_jobs")

AUTO_JOBS_COL = "auto_jobs_json"
DEFAULT_TZ = "Asia/Bahrain"

_DEFAULT_JOBS: dict[str, Any] = {
    "sync": {
        "enabled": False,
        "minutes": 15,
        "next_at": None,
        "last_at": None,
        "last_ok": None,
        "last_detail": "",
    },
    "whatsapp": {
        "enabled": False,
        "minutes": 15,
        "next_at": None,
        "last_at": None,
        "last_ok": None,
        "last_detail": "",
        "reports": ["late", "absent", "present"],
        "recipients": ["hr", "extra"],
        "send_by": "pdf",
        "group_by": "subsection",
        "only_new": False,
        # Independent of manual Send filters (empty = All).
        "company_ids": "",
        "sub_section": "",
        "department": "",
        "emp_department": "",
        "employee_id": "",
        # Up to 2 daily windows: start/stop HH:MM + send every N minutes.
        # Empty list = always-on (legacy every ``minutes`` until Stop).
        "windows": [],
    },
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _parse_iso(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def default_auto_jobs() -> dict[str, Any]:
    return deepcopy(_DEFAULT_JOBS)


def _clamp_minutes(value: Any, default: int = 15) -> int:
    """1..1440 minutes. Treat missing/invalid as default; 0 → 1 (not default)."""
    if value is None or value == "":
        return default
    try:
        raw = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(1440, raw))


def _parse_hhmm(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) < 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except (TypeError, ValueError):
        return None
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _hhmm_to_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _normalize_window(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    start = _parse_hhmm(raw.get("start") or raw.get("time_start"))
    stop = _parse_hhmm(raw.get("stop") or raw.get("time_stop") or raw.get("end"))
    if not start or not stop:
        return None
    return {
        "start": start,
        "stop": stop,
        "minutes": _clamp_minutes(raw.get("minutes"), 15),
    }


def normalize_wa_windows(raw: Any) -> list[dict[str, Any]]:
    """Normalize up to 2 daily send windows."""
    items: list[Any]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            items = parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            items = []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    out: list[dict[str, Any]] = []
    for item in items:
        win = _normalize_window(item)
        if win is not None:
            out.append(win)
        if len(out) >= 2:
            break
    return out


def _company_tz(session: Session | None, company_id: str | None = None) -> ZoneInfo:
    name = DEFAULT_TZ
    if session is not None and company_id:
        try:
            from airfare_management.infrastructure.time_tracking_schema import TtCompanyAlertSettingsRow

            row = session.scalar(
                select(TtCompanyAlertSettingsRow).where(
                    TtCompanyAlertSettingsRow.company_id == company_id
                )
            )
            tz = str(getattr(row, "timezone", "") or "").strip() if row else ""
            if tz:
                name = tz
        except Exception:  # noqa: BLE001
            LOGGER.exception("tt_auto_jobs_tz_lookup_failed company=%s", company_id)
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return ZoneInfo(DEFAULT_TZ)


def _in_window(local_hm: int, start_hm: int, stop_hm: int) -> bool:
    if start_hm == stop_hm:
        return True
    if start_hm < stop_hm:
        return start_hm <= local_hm < stop_hm
    # Overnight window (e.g. 22:00–06:00)
    return local_hm >= start_hm or local_hm < stop_hm


def _active_window(
    windows: list[dict[str, Any]], local_hm: int
) -> dict[str, Any] | None:
    for win in windows:
        if _in_window(local_hm, _hhmm_to_minutes(win["start"]), _hhmm_to_minutes(win["stop"])):
            return win
    return None


def _combine_local(day: date, hhmm: str, tz: ZoneInfo) -> datetime:
    h, m = hhmm.split(":")
    return datetime.combine(day, time(int(h), int(m)), tzinfo=tz)


def _next_window_open(
    windows: list[dict[str, Any]], now_local: datetime
) -> datetime | None:
    """Soonest start of any window at or after now_local."""
    if not windows:
        return None
    local_hm = now_local.hour * 60 + now_local.minute
    candidates: list[datetime] = []
    for win in windows:
        start_hm = _hhmm_to_minutes(win["start"])
        stop_hm = _hhmm_to_minutes(win["stop"])
        if _in_window(local_hm, start_hm, stop_hm):
            candidates.append(now_local)
            continue
        today_start = _combine_local(now_local.date(), win["start"], now_local.tzinfo)  # type: ignore[arg-type]
        if today_start > now_local:
            candidates.append(today_start)
        else:
            candidates.append(today_start + timedelta(days=1))
    return min(candidates) if candidates else None


def compute_wa_next_at(
    wa: dict[str, Any],
    *,
    now: datetime | None = None,
    tz: ZoneInfo | None = None,
) -> datetime:
    """Next WhatsApp auto fire time (UTC-aware).

    With windows: only inside start–stop; interval from the active window.
    Outside windows: next window open.
    Without windows: legacy every ``minutes`` forever.
    """
    now_utc = now or _utcnow()
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=UTC)
    zone = tz or ZoneInfo(DEFAULT_TZ)
    windows = normalize_wa_windows(wa.get("windows"))
    if not windows:
        mins = _clamp_minutes(wa.get("minutes"), 15)
        return now_utc + timedelta(minutes=mins)

    local = now_utc.astimezone(zone)
    local_hm = local.hour * 60 + local.minute
    active = _active_window(windows, local_hm)
    if active is None:
        nxt = _next_window_open(windows, local)
        return (nxt or (local + timedelta(days=1))).astimezone(UTC)

    mins = _clamp_minutes(active.get("minutes"), 15)
    # Wait one interval inside the window (start and post-fire).
    candidate = now_utc + timedelta(minutes=mins)
    stop_local = _combine_local(local.date(), active["stop"], zone)
    start_hm = _hhmm_to_minutes(active["start"])
    stop_hm = _hhmm_to_minutes(active["stop"])
    if start_hm > stop_hm and local_hm >= start_hm:
        # overnight: stop is tomorrow
        stop_local = stop_local + timedelta(days=1)
    if candidate.astimezone(zone) >= stop_local:
        # Past this window — jump to next open
        nxt = _next_window_open(windows, stop_local)
        return (nxt or candidate).astimezone(UTC)
    return candidate


def normalize_auto_jobs(raw: Any) -> dict[str, Any]:
    base = default_auto_jobs()
    data: dict[str, Any]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            data = parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            data = {}
    elif isinstance(raw, dict):
        data = raw
    else:
        data = {}

    sync_in = data.get("sync") if isinstance(data.get("sync"), dict) else {}
    wa_in = data.get("whatsapp") if isinstance(data.get("whatsapp"), dict) else {}

    sync = base["sync"]
    sync["enabled"] = bool(sync_in.get("enabled", False))
    sync["minutes"] = _clamp_minutes(sync_in.get("minutes"), 15)
    sync["next_at"] = sync_in.get("next_at") or None
    sync["last_at"] = sync_in.get("last_at") or None
    sync["last_ok"] = sync_in.get("last_ok")
    sync["last_detail"] = str(sync_in.get("last_detail") or "")[:500]

    wa = base["whatsapp"]
    wa["enabled"] = bool(wa_in.get("enabled", False))
    wa["minutes"] = _clamp_minutes(wa_in.get("minutes"), 15)
    wa["next_at"] = wa_in.get("next_at") or None
    wa["last_at"] = wa_in.get("last_at") or None
    wa["last_ok"] = wa_in.get("last_ok")
    wa["last_detail"] = str(wa_in.get("last_detail") or "")[:500]
    reports = wa_in.get("reports") or wa["reports"]
    if isinstance(reports, str):
        reports = [p.strip() for p in reports.split(",") if p.strip()]
    wa["reports"] = [
        r
        for r in reports
        if r in {"late", "absent", "present", "full", "normal"}
    ] or ["late", "absent", "present"]
    recipients = wa_in.get("recipients") or wa["recipients"]
    if isinstance(recipients, str):
        recipients = [p.strip() for p in recipients.split(",") if p.strip()]
    wa["recipients"] = [
        r for r in recipients if r in {"hr", "managers", "extra", "employees"}
    ] or ["hr", "extra"]
    send_by = str(wa_in.get("send_by") or "pdf").strip().lower()
    wa["send_by"] = send_by if send_by in {"pdf", "chat", "chat_pdf"} else "pdf"
    group_by = str(wa_in.get("group_by") or "subsection").strip().lower()
    wa["group_by"] = (
        group_by
        if group_by in {"subsection", "company", "reporting_manager", "employee"}
        else "subsection"
    )
    wa["only_new"] = bool(wa_in.get("only_new", False))
    wa["company_ids"] = str(wa_in.get("company_ids") or "")[:2000]
    wa["sub_section"] = str(wa_in.get("sub_section") or "")[:2000]
    wa["department"] = str(wa_in.get("department") or "")[:2000]
    wa["emp_department"] = str(wa_in.get("emp_department") or "")[:2000]
    wa["employee_id"] = str(wa_in.get("employee_id") or "")[:64]
    wa["windows"] = normalize_wa_windows(wa_in.get("windows"))
    if wa["windows"]:
        # Keep top-level minutes aligned with first window for older UIs.
        wa["minutes"] = _clamp_minutes(wa["windows"][0].get("minutes"), wa["minutes"])
    return {"sync": sync, "whatsapp": wa}


def jobs_to_json(jobs: dict[str, Any]) -> str:
    return json.dumps(normalize_auto_jobs(jobs), separators=(",", ":"))


def read_auto_jobs(row: Any) -> dict[str, Any]:
    return normalize_auto_jobs(getattr(row, AUTO_JOBS_COL, "") or "")


def write_auto_jobs(row: Any, jobs: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_auto_jobs(jobs)
    setattr(row, AUTO_JOBS_COL, jobs_to_json(normalized))
    row.updated_at = _utcnow()
    return normalized


def remaining_seconds(next_at: Any) -> int | None:
    dt = _parse_iso(next_at)
    if dt is None:
        return None
    return max(0, int((dt - _utcnow()).total_seconds()))


def status_payload(company_id: str, jobs: dict[str, Any]) -> dict[str, Any]:
    jobs = normalize_auto_jobs(jobs)
    sync = jobs["sync"]
    wa = jobs["whatsapp"]
    return {
        "ok": True,
        "company_id": company_id,
        "server_time": _iso(_utcnow()),
        "survives_browser_close": True,
        "runs_until_stop": True,
        "note": (
            "Enabled autos loop forever until Stop. Survive browser close and API restart. "
            "Keep uvicorn/HCM service running."
        ),
        "sync": {
            **sync,
            "remaining_seconds": remaining_seconds(sync.get("next_at")) if sync["enabled"] else None,
        },
        "whatsapp": {
            **wa,
            "remaining_seconds": remaining_seconds(wa.get("next_at")) if wa["enabled"] else None,
        },
    }


def _ensure_settings_row(session: Session, company_id: str) -> Any:
    from airfare_management.infrastructure.schema import new_id
    from airfare_management.infrastructure.time_tracking_schema import TtCompanyAlertSettingsRow

    row = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id)
    )
    if row is None:
        row = TtCompanyAlertSettingsRow(
            id=new_id(),
            company_id=company_id,
            updated_at=_utcnow(),
        )
        if hasattr(row, AUTO_JOBS_COL):
            setattr(row, AUTO_JOBS_COL, "")
        session.add(row)
        session.flush()
    return row


def start_auto_sync(
    session: Session,
    *,
    company_id: str,
    minutes: int,
) -> dict[str, Any]:
    row = _ensure_settings_row(session, company_id)
    jobs = read_auto_jobs(row)
    mins = _clamp_minutes(minutes, 15)
    jobs["sync"]["enabled"] = True
    jobs["sync"]["minutes"] = mins
    jobs["sync"]["next_at"] = _iso(_utcnow() + timedelta(minutes=mins))
    write_auto_jobs(row, jobs)
    _ensure_scheduler_alive()
    return status_payload(company_id, jobs)


def stop_auto_sync(session: Session, *, company_id: str) -> dict[str, Any]:
    row = _ensure_settings_row(session, company_id)
    jobs = read_auto_jobs(row)
    jobs["sync"]["enabled"] = False
    jobs["sync"]["next_at"] = None
    write_auto_jobs(row, jobs)
    return status_payload(company_id, jobs)


def start_auto_whatsapp(
    session: Session,
    *,
    company_id: str,
    minutes: int,
    reports: list[str] | None = None,
    recipients: list[str] | None = None,
    send_by: str = "pdf",
    group_by: str = "subsection",
    only_new: bool = False,
    company_ids: str = "",
    sub_section: str = "",
    department: str = "",
    emp_department: str = "",
    employee_id: str = "",
    windows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    row = _ensure_settings_row(session, company_id)
    jobs = read_auto_jobs(row)
    mins = _clamp_minutes(minutes, 15)
    wa = jobs["whatsapp"]
    wa["enabled"] = True
    wa["minutes"] = mins
    if windows is not None:
        wa["windows"] = normalize_wa_windows(windows)
        if wa["windows"]:
            wa["minutes"] = _clamp_minutes(wa["windows"][0].get("minutes"), mins)
    if reports is not None:
        wa["reports"] = reports
    if recipients is not None:
        wa["recipients"] = recipients
    wa["send_by"] = send_by
    wa["group_by"] = group_by
    wa["only_new"] = bool(only_new)
    wa["company_ids"] = company_ids or ""
    wa["sub_section"] = sub_section or ""
    wa["department"] = department or ""
    wa["emp_department"] = emp_department or ""
    wa["employee_id"] = employee_id or ""
    tz = _company_tz(session, company_id)
    wa["next_at"] = _iso(compute_wa_next_at(wa, tz=tz))
    write_auto_jobs(row, jobs)
    _ensure_scheduler_alive()
    return status_payload(company_id, jobs)


def stop_auto_whatsapp(session: Session, *, company_id: str) -> dict[str, Any]:
    row = _ensure_settings_row(session, company_id)
    jobs = read_auto_jobs(row)
    jobs["whatsapp"]["enabled"] = False
    jobs["whatsapp"]["next_at"] = None
    write_auto_jobs(row, jobs)
    return status_payload(company_id, jobs)


def get_auto_status(session: Session, *, company_id: str) -> dict[str, Any]:
    row = _ensure_settings_row(session, company_id)
    return status_payload(company_id, read_auto_jobs(row))


def _ensure_scheduler_alive() -> None:
    try:
        from airfare_management.application.tt_scheduler import get_scheduler_status, start_tt_scheduler
        from airfare_management.config import get_settings

        st = get_scheduler_status()
        if st.get("running"):
            return
        cfg = get_settings()
        start_tt_scheduler(
            enabled=True,
            sync_interval_seconds=int(getattr(cfg, "tt_auto_sync_seconds", 900) or 900),
            alert_interval_seconds=int(getattr(cfg, "tt_auto_alert_seconds", 60) or 60),
        )
    except Exception:  # noqa: BLE001
        LOGGER.exception("tt_auto_jobs_scheduler_start_failed")


def any_auto_jobs_enabled(session: Session | None = None) -> bool:
    """True if any company has Auto sync or Auto WhatsApp enabled (runs forever until Stop)."""
    from airfare_management.infrastructure.time_tracking_schema import TtCompanyAlertSettingsRow

    own = session is None
    factory = None
    if own:
        from airfare_management.application.tt_scheduler import session_factory

        factory = session_factory()
        session = factory()
    assert session is not None
    try:
        for row in session.scalars(select(TtCompanyAlertSettingsRow)):
            jobs = read_auto_jobs(row)
            if jobs["sync"].get("enabled") or jobs["whatsapp"].get("enabled"):
                return True
        return False
    finally:
        if own and factory is not None:
            session.close()


def resume_enabled_auto_jobs_on_boot() -> dict[str, Any]:
    """After API restart: keep enabled autos running forever — never drop them.

    Repairs missing ``next_at`` (due immediately) and starts the scheduler if needed.
    """
    from airfare_management.application.tt_scheduler import session_factory
    from airfare_management.infrastructure.time_tracking_schema import TtCompanyAlertSettingsRow

    factory = session_factory()
    resumed_sync = 0
    resumed_wa = 0
    repaired = 0
    now = _utcnow()
    with factory() as session:
        for row in session.scalars(select(TtCompanyAlertSettingsRow)):
            jobs = read_auto_jobs(row)
            changed = False
            sync = jobs["sync"]
            wa = jobs["whatsapp"]
            if sync.get("enabled"):
                resumed_sync += 1
                if not _parse_iso(sync.get("next_at")):
                    sync["next_at"] = _iso(now)  # fire on next tick
                    repaired += 1
                    changed = True
            if wa.get("enabled"):
                resumed_wa += 1
                if not _parse_iso(wa.get("next_at")):
                    wa["next_at"] = _iso(now)
                    repaired += 1
                    changed = True
            if changed:
                write_auto_jobs(row, jobs)
        try:
            session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
            LOGGER.exception("tt_auto_jobs_resume_commit_failed")
    if resumed_sync or resumed_wa:
        _ensure_scheduler_alive()
    detail = {
        "ok": True,
        "resumed_sync": resumed_sync,
        "resumed_whatsapp": resumed_wa,
        "repaired_next_at": repaired,
        "note": "Enabled autos keep looping until Stop — survive API/browser restart.",
    }
    LOGGER.info("tt_auto_jobs_resume %s", detail)
    return detail


def _fire_sync(session: Session, company_id: str) -> dict[str, Any]:
    from airfare_management.application.time_tracking_service import run_sync

    return run_sync(session, company_id=company_id, trigger="schedule")


def _fire_whatsapp(session: Session, company_id: str, wa: dict[str, Any]) -> dict[str, Any]:
    from airfare_management.application.tt_alert_dispatch import send_manual_digest_reports
    from airfare_management.application.time_tracking_service import process_alert_queue

    # Attendance day must match company timezone (not server OS local date).
    tz = _company_tz(session, company_id)
    today = _utcnow().astimezone(tz).date()
    result = send_manual_digest_reports(
        session,
        company_id=company_id,
        date_from=today,
        date_to=today,
        reports=list(wa.get("reports") or ["late", "absent", "present"]),
        recipients=list(wa.get("recipients") or ["hr", "extra"]),
        send_by=str(wa.get("send_by") or "pdf"),
        group_by=str(wa.get("group_by") or "subsection"),
        only_new=bool(wa.get("only_new", False)),
        company_ids=str(wa.get("company_ids") or ""),
        sub_section=str(wa.get("sub_section") or ""),
        department=str(wa.get("department") or ""),
        emp_department=str(wa.get("emp_department") or ""),
        employee_id=str(wa.get("employee_id") or ""),
        send_to="hr",
        include_managers="managers" in (wa.get("recipients") or []),
    )
    queue = process_alert_queue(
        session,
        limit=max(100, int(result.get("queued") or 0) + 40),
        company_id=company_id,
    )
    result["queue"] = queue
    return result


def run_due_auto_jobs() -> dict[str, Any]:
    """Called by TT scheduler loop — fire any company jobs whose next_at is due."""
    from airfare_management.application.tt_scheduler import session_factory
    from airfare_management.infrastructure.time_tracking_schema import TtCompanyAlertSettingsRow

    factory = session_factory()
    fired_sync = 0
    fired_wa = 0
    now = _utcnow()
    with factory() as session:
        rows = list(session.scalars(select(TtCompanyAlertSettingsRow)))
        for row in rows:
            jobs = read_auto_jobs(row)
            changed = False
            cid = str(row.company_id)

            sync = jobs["sync"]
            if sync.get("enabled"):
                # Missing next_at while enabled → due now (never silently stop).
                next_at = _parse_iso(sync.get("next_at"))
                if next_at is None or next_at <= now:
                    try:
                        res = _fire_sync(session, cid)
                        sync["last_ok"] = bool(res.get("ok"))
                        sync["last_detail"] = str(res.get("error") or res.get("detail") or "ok")[:500]
                        fired_sync += 1
                    except Exception as exc:  # noqa: BLE001
                        LOGGER.exception("tt_auto_sync_failed company=%s", cid)
                        sync["last_ok"] = False
                        sync["last_detail"] = str(exc)[:500]
                    sync["last_at"] = _iso(now)
                    mins = _clamp_minutes(sync.get("minutes"), 15)
                    sync["next_at"] = _iso(now + timedelta(minutes=mins))
                    changed = True

            wa = jobs["whatsapp"]
            if wa.get("enabled"):
                next_at = _parse_iso(wa.get("next_at"))
                if next_at is None or next_at <= now:
                    tz = _company_tz(session, cid)
                    windows = normalize_wa_windows(wa.get("windows"))
                    local = now.astimezone(tz)
                    local_hm = local.hour * 60 + local.minute
                    active = _active_window(windows, local_hm) if windows else None
                    # With windows: only send inside an active start–stop band.
                    if windows and active is None:
                        wa["next_at"] = _iso(compute_wa_next_at(wa, now=now, tz=tz))
                        changed = True
                    else:
                        try:
                            res = _fire_whatsapp(session, cid, wa)
                            wa["last_ok"] = bool(res.get("ok", True))
                            wa["last_detail"] = (
                                f"queued={res.get('queued', 0)} "
                                f"queue_sent={(res.get('queue') or {}).get('sent', 0)}"
                            )[:500]
                            fired_wa += 1
                        except Exception as exc:  # noqa: BLE001
                            LOGGER.exception("tt_auto_wa_failed company=%s", cid)
                            wa["last_ok"] = False
                            wa["last_detail"] = str(exc)[:500]
                        wa["last_at"] = _iso(now)
                        wa["next_at"] = _iso(compute_wa_next_at(wa, now=now, tz=tz))
                        changed = True

            if changed:
                write_auto_jobs(row, jobs)
        try:
            session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
            LOGGER.exception("tt_auto_jobs_commit_failed")
    return {"ok": True, "fired_sync": fired_sync, "fired_whatsapp": fired_wa}
