"""Airfare allocation WhatsApp send policy (IQ200).

Hard rule (no operator UI): one PDF per send (slip + ticket + leave when available).
Operator desk focuses on **who** receives the message:
- manager approval numbers (multi, defaults)
- optional employee WhatsApp from employee master
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.schema import PreferenceRow

PREF_ATTACHMENT_MODE = "wa.allocation.attachment_mode"
PREF_SEND_TEXT = "wa.allocation.send_text"
PREF_CAPTION_STYLE = "wa.allocation.caption_style"
PREF_INCLUDE_EMPLOYEE = "wa.allocation.include_employee"

# ── Canonical WhatsApp distribution Settings (global PreferenceRow, one MSSQL DB) ──
# Source of truth for HR / reporting-manager / MD fan-out (decision: Settings, not
# free-typed ticket fields). ``whatsapp_default_recipients`` is the LEGACY manager
# list kept as fallback so existing desks keep working.
PREF_MANAGER_RECIPIENTS = "whatsapp_manager_recipients"  # CANONICAL reporting/approval managers
PREF_HR_RECIPIENTS = "whatsapp_hr_recipients"  # CANONICAL HR distribution
PREF_MD_RECIPIENTS = "whatsapp_md_recipients"  # CANONICAL MD distribution
PREF_LEGACY_DEFAULT_RECIPIENTS = "whatsapp_default_recipients"  # legacy manager list

AttachmentMode = Literal["single_pack", "slip_only"]
# Canonical outbound copy is the full (pre-short) allocation message.
# ``short`` remains accepted on the wire only so old prefs/clients do not 400 —
# it is always coerced to ``detailed``.
CaptionStyle = Literal["detailed", "short"]

DEFAULT_ATTACHMENT_MODE: AttachmentMode = "single_pack"
DEFAULT_SEND_TEXT = True
DEFAULT_CAPTION_STYLE: CaptionStyle = "detailed"
DEFAULT_INCLUDE_EMPLOYEE = True

_VALID_MODES = {"single_pack", "slip_only"}
_VALID_CAPTIONS = {"detailed", "short"}


def _coerce_caption_style(raw: str | None) -> CaptionStyle:
    """Always return detailed — the short Meta-utility line was removed by request."""
    _ = (raw or "").lower()
    return "detailed"

MAX_MANAGER_NUMBERS = 5


@dataclass(frozen=True)
class AllocationWaPolicy:
    """Operator-controlled rules for allocation WhatsApp outbound."""

    attachment_mode: AttachmentMode = DEFAULT_ATTACHMENT_MODE
    send_text: bool = DEFAULT_SEND_TEXT
    caption_style: CaptionStyle = DEFAULT_CAPTION_STYLE
    include_employee: bool = DEFAULT_INCLUDE_EMPLOYEE

    def to_dict(self) -> dict[str, Any]:
        return {
            "attachment_mode": self.attachment_mode,
            "send_text": self.send_text,
            "caption_style": self.caption_style,
            "include_employee": self.include_employee,
            "max_manager_numbers": MAX_MANAGER_NUMBERS,
            "research_notes": [
                "Managers: editable approval numbers (defaults saved globally).",
                "Employee: WhatsApp from employee master is added when on file.",
                "One PDF per send: slip + ticket + leave merged (single_pack).",
            ],
        }


def _pref_value(session: Session, key: str) -> str | None:
    row = session.scalar(
        select(PreferenceRow).where(
            PreferenceRow.scope_type == "global",
            PreferenceRow.scope_id == "",
            PreferenceRow.preference_key == key,
            PreferenceRow.deleted_at.is_(None),
        )
    )
    if row is None or row.value is None:
        return None
    return str(row.value).strip()


def _upsert_pref(session: Session, key: str, value: str) -> None:
    row = session.scalar(
        select(PreferenceRow).where(
            PreferenceRow.scope_type == "global",
            PreferenceRow.scope_id == "",
            PreferenceRow.preference_key == key,
            PreferenceRow.deleted_at.is_(None),
        )
    )
    if row is None:
        session.add(
            PreferenceRow(
                scope_type="global",
                scope_id="",
                preference_key=key,
                value=value,
                is_locked=False,
            )
        )
    else:
        row.value = value
        row.version += 1


def load_allocation_wa_policy(session: Session | None) -> AllocationWaPolicy:
    if session is None:
        return AllocationWaPolicy()
    mode_raw = (_pref_value(session, PREF_ATTACHMENT_MODE) or DEFAULT_ATTACHMENT_MODE).lower()
    mode: AttachmentMode = (
        mode_raw if mode_raw in _VALID_MODES else DEFAULT_ATTACHMENT_MODE  # type: ignore[assignment]
    )
    send_raw = (_pref_value(session, PREF_SEND_TEXT) or "true").lower()
    send_text = send_raw not in {"0", "false", "no", "off"}
    caption = _coerce_caption_style(_pref_value(session, PREF_CAPTION_STYLE))
    emp_raw = (_pref_value(session, PREF_INCLUDE_EMPLOYEE) or "true").lower()
    include_employee = emp_raw not in {"0", "false", "no", "off"}
    return AllocationWaPolicy(
        attachment_mode=mode,
        send_text=send_text,
        caption_style=caption,
        include_employee=include_employee,
    )


def save_allocation_wa_policy(session: Session, payload: dict[str, Any]) -> AllocationWaPolicy:
    # Attachment mode stays single_pack unless explicitly overridden (no desk UI).
    mode = str(payload.get("attachment_mode") or DEFAULT_ATTACHMENT_MODE).lower()
    if mode not in _VALID_MODES:
        raise ValueError(f"attachment_mode must be one of {sorted(_VALID_MODES)}")
    if "send_text" in payload:
        send_text = bool(payload.get("send_text"))
    else:
        send_text = DEFAULT_SEND_TEXT
    caption_raw = str(payload.get("caption_style") or DEFAULT_CAPTION_STYLE).lower()
    if caption_raw not in _VALID_CAPTIONS:
        raise ValueError(f"caption_style must be one of {sorted(_VALID_CAPTIONS)}")
    caption = _coerce_caption_style(caption_raw)
    if "include_employee" in payload:
        include_employee = bool(payload.get("include_employee"))
    else:
        include_employee = DEFAULT_INCLUDE_EMPLOYEE
    _upsert_pref(session, PREF_ATTACHMENT_MODE, mode)
    _upsert_pref(session, PREF_SEND_TEXT, "true" if send_text else "false")
    _upsert_pref(session, PREF_CAPTION_STYLE, caption)
    _upsert_pref(session, PREF_INCLUDE_EMPLOYEE, "true" if include_employee else "false")
    session.flush()
    return load_allocation_wa_policy(session)


def _split_numbers(raw: str | None) -> list[str]:
    """Split a stored preference blob into digits-only WhatsApp numbers (deduped)."""
    import re

    seen: set[str] = set()
    out: list[str] = []
    for chunk in re.split(r"[,;\n\r\t|/]+", raw or ""):
        digits = re.sub(r"\D+", "", chunk)
        if len(digits) < 8 or digits in seen:
            continue
        seen.add(digits)
        out.append(digits)
    return out


@dataclass(frozen=True)
class WaDistribution:
    """Settings-sourced WhatsApp distribution (HR / managers / MD) for a send.

    ``source`` records which key each list came from for audit/logging.
    """

    managers: tuple[str, ...] = ()
    hr: tuple[str, ...] = ()
    md: tuple[str, ...] = ()
    source: dict[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "managers": list(self.managers),
            "hr": list(self.hr),
            "md": list(self.md),
            "source": dict(self.source or {}),
        }


def load_wa_distribution(session: Session | None, company_id: Any = None) -> WaDistribution:
    """Resolve HR / reporting-manager / MD WhatsApp lists from Settings (canonical).

    Order per audience:
    - managers: ``whatsapp_manager_recipients`` (canonical) → ``whatsapp_default_recipients`` (legacy)
    - HR: ``whatsapp_hr_recipients`` (canonical) → ``tt_company_alert_settings.hr_whatsapp``
      (per-company HR pref used by Time Tracking alerts)
    - MD: ``whatsapp_md_recipients`` (canonical only)
    """
    if session is None:
        return WaDistribution()
    source: dict[str, str] = {}
    managers = _split_numbers(_pref_value(session, PREF_MANAGER_RECIPIENTS))
    if managers:
        source["managers"] = PREF_MANAGER_RECIPIENTS
    else:
        managers = _split_numbers(_pref_value(session, PREF_LEGACY_DEFAULT_RECIPIENTS))
        if managers:
            source["managers"] = PREF_LEGACY_DEFAULT_RECIPIENTS
    hr = _split_numbers(_pref_value(session, PREF_HR_RECIPIENTS))
    if hr:
        source["hr"] = PREF_HR_RECIPIENTS
    else:
        try:
            from sqlalchemy import select as _select

            from airfare_management.infrastructure.time_tracking_schema import (
                TtCompanyAlertSettingsRow,
            )

            row = None
            if company_id:
                row = session.scalar(
                    _select(TtCompanyAlertSettingsRow).where(
                        TtCompanyAlertSettingsRow.company_id == str(company_id)
                    )
                )
            if row is None:
                row = session.scalars(_select(TtCompanyAlertSettingsRow)).first()
            hr = _split_numbers(getattr(row, "hr_whatsapp", "") or "" if row else "")
            if hr:
                source["hr"] = "tt_company_alert_settings.hr_whatsapp"
        except Exception:  # noqa: BLE001 — settings fallback must never break a send
            hr = []
    md = _split_numbers(_pref_value(session, PREF_MD_RECIPIENTS))
    if md:
        source["md"] = PREF_MD_RECIPIENTS
    return WaDistribution(
        managers=tuple(managers), hr=tuple(hr), md=tuple(md), source=source
    )


def build_allocation_wa_caption(
    *,
    ticket_code: str,
    style: CaptionStyle | str = "detailed",
    pack: bool,
) -> str:
    """PDF caption — same wording as the pre-short allocation WhatsApp pack."""
    _ = _coerce_caption_style(str(style))
    code = ticket_code or "allocation"
    if pack:
        return f"ATLAS allocation {code} — one PDF: slip + ticket + leave"
    return f"ATLAS allocation {code} — A4 print slip"


def build_allocation_wa_text(
    *,
    purpose: str,
    ticket_code: str,
    employee_label: str,
    travel_date: Any,
    leave_start: Any,
    leave_end: Any,
    origin: str,
    destination: str,
    trip_label: str,
    ticket_amount: Any,
    entitlement: Any,
    excess: Any,
    settlement: Any,
    approval_ref: str,
    pack_attached: bool,
    style: CaptionStyle | str = "detailed",
) -> str:
    """Full allocation WhatsApp body (restored — short utility line removed).

    Matches the operator-facing message used before the Meta-utility short rewrite.
    """
    _ = _coerce_caption_style(str(style))
    _ = pack_attached  # pack composition is described in the fixed closing lines
    code = ticket_code or "allocation"
    headline = (
        "ATLAS Airfare Allocation — ticket updated"
        if purpose == "update"
        else "ATLAS Airfare Allocation — approval request"
    )
    leave_line = ""
    if leave_start is not None and leave_end is not None:
        leave_line = f"Leave: {leave_start} → {leave_end}"
    lines = [
        headline,
        f"Ticket: {code}",
        f"Employee: {employee_label}" if employee_label else "",
        f"Travel date: {travel_date}" if travel_date not in (None, "") else "",
        leave_line,
        f"Route: {origin} → {destination}" if (origin or destination) else "",
        f"Trip: {trip_label}" if trip_label else "",
        f"Ticket amount: {ticket_amount}" if ticket_amount not in (None, "") else "",
        f"Entitlement: {entitlement}" if entitlement not in (None, "") else "",
        f"Excess: {excess}" if excess not in (None, "") else "",
        f"Settlement: {settlement}" if settlement else "",
        f"Approval authority: {approval_ref}" if approval_ref else "",
        (
            "Please review the updated airfare allocation."
            if purpose == "update"
            else "Please review and approve this airfare allocation."
        ),
        "A4 allocation slip PDF is attached when WhatsApp delivery succeeds.",
        "Ticket document and Leave settlement are attached when uploaded on the ticket.",
    ]
    return "\n".join(ln for ln in lines if ln)
