"""Short company identifiers (4-digit) used as companies.id / company_id FKs.

Legacy seed UUID ``11111111-1111-1111-1111-111111111111`` is remapped to ``0001``.
New companies allocate the next free ``0001``…``9999`` value.
"""

from __future__ import annotations

import re
from typing import Annotated, Any
from uuid import UUID

from pydantic import BeforeValidator, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

# Canonical short id for the bootstrap / Atlas Aluminum company.
DEFAULT_COMPANY_ID = "0001"
LEGACY_DEFAULT_COMPANY_ID = "11111111-1111-1111-1111-111111111111"

# Accept 4-digit short ids and legacy UUID strings (for transition / other tenants).
_COMPANY_ID_RE = re.compile(
    r"^(?:\d{4}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)

# Child tables that store company_id as VARCHAR FK (modern HCM schema).
COMPANY_ID_TABLES: tuple[str, ...] = (
    "employees",
    "users",
    "documents",
    "tt_shift",
    "tt_employee_shift",
    "tt_calendar_exception",
    "tt_biometric_connection",
    "tt_punch_raw",
    "tt_attendance_day",
    "tt_sync_run",
    "tt_sync_reject",
    "tt_alert_rule",
    "tt_alert_log",
    "tt_alert_queue",
    "tt_punch_audit",
    "tt_company_alert_settings",
    "tt_wa_pdf_artifacts",
    "finance_accounts",
    "finance_journals",
    "entitlement_types",
    "entitlement_rules",
    "entitlement_accounts",
    "entitlement_txns",
    "entitlement_eligibility",
    "entitlement_periods",
    "commission_lines",
    "airfare_rates",  # may use scope_id; included if column exists
)


def coerce_company_id(value: Any) -> str:
    """Normalize API/DB company id: map legacy default UUID → 0001; accept 4-digit or UUID."""
    if value is None:
        raise ValueError("company_id is required")
    if isinstance(value, UUID):
        raw = str(value)
    else:
        raw = str(value).strip()
    if not raw:
        raise ValueError("company_id is required")
    if raw.lower() == LEGACY_DEFAULT_COMPANY_ID.lower():
        return DEFAULT_COMPANY_ID
    if not _COMPANY_ID_RE.fullmatch(raw):
        raise ValueError("company_id must be a 4-digit code (e.g. 0001) or a UUID")
    return raw


CompanyId = Annotated[
    str,
    BeforeValidator(coerce_company_id),
    Field(min_length=4, max_length=36, description="4-digit company id (or legacy UUID)"),
]


def is_company_id(value: str | None) -> bool:
    if not value:
        return False
    try:
        coerce_company_id(value)
        return True
    except ValueError:
        return False


_ADMIN_ROLES = frozenset({"admin", "SYSTEM_ADMIN"})


def scoped_company_id(
    session: Session,
    *,
    roles: set[str] | frozenset[str],
    user_id: str,
) -> str | None:
    """Company filter for list/detail APIs, or None when the caller may see all tenants.

    System admins are unrestricted. Everyone else resolves through
    ``enforce_company_scope`` (assigned company, or sole active company).
    """
    role_set = {str(r) for r in roles}
    if role_set & _ADMIN_ROLES:
        return None
    return enforce_company_scope(
        session,
        roles=roles,
        user_id=user_id,
        company_id=None,
    )


def enforce_company_scope(
    session: Session,
    *,
    roles: set[str] | frozenset[str],
    user_id: str,
    company_id: str | None,
) -> str:
    """Pragmatic tenant gate for company_id query/body params.

    - Admin / SYSTEM_ADMIN: any requested (or default) company.
    - User with users.company_id set: must match (after coerce).
    - User with null company_id: single-company deploy may use ``0001``
      or the sole active company; multi-company requires admin.
    """
    from sqlalchemy import select

    from airfare_management.domain.models import DomainError
    from airfare_management.infrastructure.schema import CompanyRow, UserRow

    role_set = {str(r) for r in roles}
    is_admin = bool(role_set & _ADMIN_ROLES)

    requested: str | None = None
    if company_id is not None and str(company_id).strip():
        requested = coerce_company_id(company_id)

    user = session.get(UserRow, str(user_id))
    user_cid: str | None = None
    if user is not None and user.company_id:
        try:
            user_cid = coerce_company_id(user.company_id)
        except ValueError:
            user_cid = str(user.company_id).strip() or None

    if is_admin:
        if requested:
            return requested
        if user_cid:
            return user_cid
        return _default_active_company_id(session)

    if user_cid is not None:
        if requested is None or requested == user_cid:
            return user_cid
        raise DomainError(
            "company_forbidden",
            "You are not allowed to access another company's data.",
        )

    active_ids = [
        coerce_company_id(str(cid))
        for cid in session.scalars(
            select(CompanyRow.id).where(
                CompanyRow.deleted_at.is_(None),
                CompanyRow.active == True,  # noqa: E712 — MSSQL rejects IS 1 from .is_(True)
            )
        ).all()
    ]

    if len(active_ids) <= 1:
        sole = active_ids[0] if active_ids else DEFAULT_COMPANY_ID
        allowed = {sole, DEFAULT_COMPANY_ID}
        cid = requested or sole
        if cid not in allowed:
            raise DomainError(
                "company_forbidden",
                "Only the active company is allowed in this deployment.",
            )
        # Prefer the live sole id when caller omits company_id or sends legacy 0001
        # and the sole tenant is 0001 (current single-company deploy).
        if requested is None:
            return sole
        if requested == DEFAULT_COMPANY_ID and sole != DEFAULT_COMPANY_ID:
            return sole if session.get(CompanyRow, DEFAULT_COMPANY_ID) is None else DEFAULT_COMPANY_ID
        return requested

    raise DomainError(
        "company_forbidden",
        "Assign a company to this user or use an admin account for cross-company access.",
    )


def _default_active_company_id(session: Session) -> str:
    """Prefer live tenant 0001, else first active by code; never a ghost id."""
    from sqlalchemy import select

    from airfare_management.domain.models import DomainError
    from airfare_management.infrastructure.schema import CompanyRow

    active = list(
        session.scalars(
            select(CompanyRow)
            .where(
                CompanyRow.deleted_at.is_(None),
                CompanyRow.active == True,  # noqa: E712
            )
            .order_by(CompanyRow.code.asc(), CompanyRow.id.asc())
        ).all()
    )
    if not active:
        raise DomainError(
            "no_company",
            "Create an active company before using this feature.",
        )
    for row in active:
        if str(row.id) == DEFAULT_COMPANY_ID:
            return DEFAULT_COMPANY_ID
    return coerce_company_id(str(active[0].id))


def allocate_next_company_id(session: Session) -> str:
    """Return the next free 4-digit company id (0001–9999)."""
    from sqlalchemy import select

    from airfare_management.infrastructure.schema import CompanyRow  # local import

    used: set[str] = set()
    for cid in session.scalars(select(CompanyRow.id)).all():
        raw = str(cid)
        if re.fullmatch(r"\d{4}", raw):
            used.add(raw)
    for n in range(1, 10000):
        candidate = f"{n:04d}"
        if candidate not in used:
            return candidate
    raise RuntimeError("No free 4-digit company ids remaining (0001–9999).")


def remap_legacy_default_company_id(session: Session) -> dict[str, Any]:
    """Move companies.id + all company_id FKs from legacy UUID → DEFAULT_COMPANY_ID.

    Strategy: free unique code → INSERT clone as 0001 → UPDATE every company_id column
    discovered in INFORMATION_SCHEMA → DELETE old UUID row.
    """
    from airfare_management.infrastructure.schema import CompanyRow

    old = LEGACY_DEFAULT_COMPANY_ID
    new = DEFAULT_COMPANY_ID
    report: dict[str, Any] = {"old": old, "new": new, "updated_tables": {}, "action": None}

    old_row = session.get(CompanyRow, old)
    new_row = session.get(CompanyRow, new)

    if old_row is None and new_row is not None:
        report["action"] = "already_remapped"
        return report
    if old_row is None and new_row is None:
        report["action"] = "no_legacy_row"
        return report

    if old_row is not None and new_row is None:
        legacy_code = old_row.code
        old_row.code = f"{legacy_code}_OLD"[:30]
        session.flush()
        session.add(
            CompanyRow(
                id=new,
                code=legacy_code[:30],
                name=old_row.name,
                arabic_name=old_row.arabic_name,
                currency=old_row.currency or "BHD",
                cr_no=old_row.cr_no,
                address=old_row.address,
                logo_data=old_row.logo_data,
                logo_content_type=old_row.logo_content_type,
                active=old_row.active,
                created_by=old_row.created_by,
                updated_by=old_row.updated_by,
                deleted_at=old_row.deleted_at,
                version=old_row.version,
            )
        )
        session.flush()
        report["action"] = "cloned_then_repoint"
        report["code"] = legacy_code
    else:
        report["action"] = "repoint_only"

    bind = session.get_bind()
    targets: list[tuple[str, str]] = []
    if bind.dialect.name == "mssql":
        rows = session.execute(
            text(
                "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE COLUMN_NAME IN ('company_id','scope_id') "
                "AND TABLE_NAME <> 'companies' "
                "AND TABLE_SCHEMA = 'dbo'"
            )
        ).all()
        targets = [(str(t), str(c)) for t, c in rows]
    else:
        for table in COMPANY_ID_TABLES:
            targets.append((table, "company_id"))

    for table, col in targets:
        # For scope_id only update rows that match the legacy company UUID
        # (airfare_rates may use other scope types).
        try:
            result = session.execute(
                text(f"UPDATE [{table}] SET [{col}] = :new WHERE [{col}] = :old"),
                {"new": new, "old": old},
            )
            report["updated_tables"][f"{table}.{col}"] = result.rowcount
        except Exception as exc:  # noqa: BLE001
            report["updated_tables"][f"{table}.{col}"] = f"skip:{exc.__class__.__name__}:{exc}"

    session.flush()

    if old_row is not None:
        # Re-load in case session state drifted
        leftover = session.get(CompanyRow, old)
        if leftover is not None:
            session.delete(leftover)
            session.flush()
        report["deleted_legacy"] = True
    else:
        report["deleted_legacy"] = False

    return report
