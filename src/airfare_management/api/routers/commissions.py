"""Employee commissions API — voucher header + multi-line entry, plus legacy lines."""

import difflib
import re
from collections.abc import Callable, Generator
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.company_ids import CompanyId, coerce_company_id, enforce_company_scope
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.documents import build_pdf_report, parse_commission_workbook
from airfare_management.infrastructure.schema import (
    CommissionLineRow,
    CommissionVoucherRow,
    CompanyRow,
)

CommissionRoles = ("admin", "hr", "finance", "auditor")
CommissionWriteRoles = ("admin", "hr", "finance")

COMMISSION_STATUSES = ("draft", "approved", "paid")
_PERIOD_MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"
_ADMIN_ROLES = {"admin", "SYSTEM_ADMIN"}

_SORT_COLUMNS = {
    "created_at": CommissionLineRow.created_at,
    "period_month": CommissionLineRow.period_month,
    "amount": CommissionLineRow.amount,
    "status": CommissionLineRow.status,
}


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CommissionCreate(ApiModel):
    employee_id: UUID
    period_month: str = Field(pattern=_PERIOD_MONTH_RE)
    amount: Decimal = Field(gt=0, le=Decimal("999999999999999"))
    currency: str = Field(default="BHD", min_length=3, max_length=3)
    commission_type: str = Field(default="manual", min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)
    status: Literal["draft", "approved", "paid"] = "approved"
    paid_on: date | None = None
    company_id: CompanyId | None = None
    allow_duplicate: bool = False


class CommissionUpdate(ApiModel):
    employee_id: UUID | None = None
    period_month: str | None = Field(default=None, pattern=_PERIOD_MONTH_RE)
    amount: Decimal | None = Field(default=None, gt=0, le=Decimal("999999999999999"))
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    commission_type: str | None = Field(default=None, min_length=1, max_length=40)
    note: str | None = Field(default=None, max_length=500)
    status: Literal["draft", "approved", "paid"] | None = None
    paid_on: date | None = None


class BulkDeleteRequest(ApiModel):
    ids: list[str] = Field(min_length=1, max_length=500)


class CommissionImportCommitRow(ApiModel):
    """One selected preview row sent back by the client for commit."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    row: int = Field(ge=2)
    employee_code: str = Field(min_length=1, max_length=50)
    amount: str = Field(min_length=1, max_length=40)
    remarks: str = Field(default="", max_length=500)
    period_month: str | None = Field(default=None, max_length=20)
    voucher_date: str | None = Field(default=None, max_length=20)
    voucher_group: str | None = Field(default=None, max_length=40)
    selected: bool = True


class CommissionImportCommit(ApiModel):
    """Selected preview rows plus voucher defaults for the grouped commit."""

    rows: list[CommissionImportCommitRow] = Field(min_length=1, max_length=2000)
    period_month: str | None = Field(default=None, pattern=_PERIOD_MONTH_RE)
    status: Literal["draft", "approved", "paid"] = "approved"
    note: str = Field(default="", max_length=500)
    allow_duplicate: bool = False


_IMPORT_MONTH_RE = re.compile(_PERIOD_MONTH_RE)
_IMPORT_MAX_AMOUNT = Decimal("999999999999999")


def _parse_import_amount(value: object) -> Decimal:
    """Accept 25, '25.000', '1,250.5', 'BHD 25' — reject zero/negative/over-precision junk."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("amount is required.")
    if isinstance(value, bool):
        raise ValueError("amount must be a number.")
    if isinstance(value, (int, float, Decimal)):
        amount = Decimal(str(value))
    else:
        cleaned = re.sub(r"[^\d.\-]", "", str(value))
        if not cleaned or cleaned in {"-", ".", "-."}:
            raise ValueError(f"amount '{value}' is not a number.")
        try:
            amount = Decimal(cleaned)
        except ArithmeticError as exc:
            raise ValueError(f"amount '{value}' is not a number.") from exc
    if amount <= 0:
        raise ValueError("amount must be greater than zero.")
    if amount > _IMPORT_MAX_AMOUNT:
        raise ValueError("amount exceeds the allowed maximum.")
    return amount.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _parse_import_month(value: object, default_month: str) -> str:
    """Accept 'YYYY-MM', 'MM/YYYY', 'MM-YYYY', 'YYYY-MM-DD', or Excel dates."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default_month
    if isinstance(value, datetime):
        return value.strftime("%Y-%m")
    if isinstance(value, date):
        return value.strftime("%Y-%m")
    text = str(value).strip()
    if _IMPORT_MONTH_RE.match(text):
        return text
    match = re.match(r"^(0?[1-9]|1[0-2])[-/](\d{4})$", text)
    if match:
        return f"{match.group(2)}-{int(match.group(1)):02d}"
    match = re.match(r"^(\d{4})-(0[1-9]|1[0-2])-\d{1,2}$", text)
    if match:
        return f"{match.group(1)}-{match.group(2)}"
    raise ValueError(f"period_month '{text}' must be YYYY-MM.")


def _parse_import_date(value: object) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"voucher_date '{text}' must be YYYY-MM-DD.")


def _commission_employee_lookup(session: Session, company_id: str) -> dict[str, EmployeeRow]:
    """Active employees keyed by casefolded code (plus a leading-zero-stripped variant)."""
    lookup: dict[str, EmployeeRow] = {}
    for employee in session.scalars(
        select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None))
    ):
        try:
            employee_company = coerce_company_id(employee.company_id)
        except ValueError:
            employee_company = str(employee.company_id)
        if employee_company != company_id:
            continue
        keys = {employee.code.casefold()}
        stripped = employee.code.casefold().lstrip("0")
        if stripped:
            keys.add(stripped)
        for key in keys:
            lookup.setdefault(key, employee)
    return lookup


def _preview_commission_import(
    session: Session,
    company_id: str,
    records: list[dict[str, Any]],
    default_month: str,
) -> list[dict[str, Any]]:
    """Validate parsed commission workbook rows; READY rows are safe to commit."""
    employees = _commission_employee_lookup(session, company_id)
    existing_pairs = {
        (str(employee_id), month)
        for employee_id, month in session.execute(
            select(CommissionLineRow.employee_id, CommissionLineRow.period_month).where(
                CommissionLineRow.company_id == company_id,
                CommissionLineRow.deleted_at.is_(None),
            )
        )
    }
    seen_in_file: set[tuple[str, str, str]] = set()
    rows: list[dict[str, Any]] = []
    for record in records:
        row_number = int(record.get("_row") or 0)
        code = str(record.get("employee_code") or "").strip()
        group = str(record.get("voucher_group") or "").strip() or "1"
        remarks = str(record.get("remarks") or "").strip()[:500]
        employee: EmployeeRow | None = None
        amount: Decimal | None = None
        month = default_month
        voucher_date: date | None = None
        messages: list[str] = []
        severity = "READY"
        try:
            if not code:
                raise ValueError("Employee code is required.")
            employee = employees.get(code.casefold()) or employees.get(
                code.casefold().lstrip("0") or "\0"
            )
            if employee is None:
                near = difflib.get_close_matches(
                    code.casefold(), list(employees), n=3, cutoff=0.55
                )
                hint = f" Did you mean: {', '.join(near)}?" if near else ""
                raise ValueError(f"Employee code '{code}' not found in Employee Master.{hint}")
            amount = _parse_import_amount(record.get("amount"))
            month = _parse_import_month(record.get("period_month"), default_month)
            voucher_date = _parse_import_date(record.get("voucher_date"))
            file_key = (str(employee.id), group.casefold(), month)
            if file_key in seen_in_file:
                raise ValueError(
                    "Same employee twice in one voucher group + month inside this file — "
                    "merge the amounts into one row."
                )
            seen_in_file.add(file_key)
        except ValueError as exc:
            severity = "ERROR"
            messages.append(str(exc))
        duplicate_warning = False
        if (
            severity == "READY"
            and employee is not None
            and (str(employee.id), month) in existing_pairs
        ):
            duplicate_warning = True
            messages.append(f"Already has a commission line for {month} (needs confirm on import).")
        rows.append(
            {
                "row": row_number,
                "employee_code": code,
                "employee_id": str(employee.id) if employee is not None else None,
                "employee_name": employee.full_name if employee is not None else None,
                "department": employee.department if employee is not None else None,
                "amount": str(amount) if amount is not None else str(record.get("amount") or ""),
                "period_month": month,
                "voucher_date": voucher_date.isoformat() if voucher_date else None,
                "voucher_group": group,
                "remarks": remarks,
                "severity": severity,
                "status": severity,
                "message": "; ".join(messages),
                "selected": severity == "READY",
                "action": "INSERT" if severity == "READY" else None,
                "duplicate_warning": duplicate_warning,
            }
        )
    return rows


class VoucherLineIn(ApiModel):
    """One employee line inside a commission voucher."""

    employee_id: UUID
    amount: Decimal = Field(gt=0, le=Decimal("999999999999999"))
    remarks: str = Field(default="", max_length=500)
    commission_type: str = Field(default="manual", min_length=1, max_length=40)


class VoucherCreate(ApiModel):
    """Header + lines payload for creating a commission voucher."""

    voucher_date: date | None = None
    period_month: str = Field(pattern=_PERIOD_MONTH_RE)
    status: Literal["draft", "approved", "paid"] = "approved"
    note: str = Field(default="", max_length=500)
    currency: str = Field(default="BHD", min_length=3, max_length=3)
    lines: list[VoucherLineIn] = Field(min_length=1, max_length=200)
    company_id: CompanyId | None = None
    allow_duplicate: bool = False


class VoucherUpdate(ApiModel):
    """Partial header update; ``lines`` (when present) replaces the whole grid."""

    voucher_date: date | None = None
    period_month: str | None = Field(default=None, pattern=_PERIOD_MONTH_RE)
    status: Literal["draft", "approved", "paid"] | None = None
    note: str | None = Field(default=None, max_length=500)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    paid_on: date | None = None
    lines: list[VoucherLineIn] | None = Field(default=None, min_length=1, max_length=200)
    allow_duplicate: bool = False


def _row_payload(item: CommissionLineRow, employee: EmployeeRow | None) -> dict[str, Any]:
    return {
        "id": item.id,
        "company_id": item.company_id,
        "employee_id": str(item.employee_id),
        "employee_code": employee.code if employee is not None else None,
        "employee_name": employee.full_name if employee is not None else None,
        "employee_label": (
            f"{employee.code} — {employee.full_name}"
            if employee is not None
            else str(item.employee_id)
        ),
        "department": employee.department if employee is not None else None,
        "period_month": item.period_month,
        "amount": item.amount,
        "currency": item.currency,
        "commission_type": item.commission_type,
        "note": item.note,
        "status": item.status,
        "paid_on": item.paid_on.isoformat() if item.paid_on else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "created_by": item.created_by,
        "version": item.version,
    }


def _primary_company(session: Session) -> str:
    row = session.scalar(select(CompanyRow).where(CompanyRow.deleted_at.is_(None)).limit(1))
    if row is None:
        raise DomainError("no_company", "Create a company before using commissions.")
    return str(row.id)


def create_commissions_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
) -> APIRouter:
    router = APIRouter(tags=["commissions"])
    view_auth = authorized(*CommissionRoles)
    write_auth = authorized(*CommissionWriteRoles)

    def resolve_company(
        session: Session,
        company_id: CompanyId | None,
        claims: Claims,
    ) -> str:
        return enforce_company_scope(
            session,
            roles=claims.roles,
            user_id=str(claims.subject),
            company_id=str(company_id) if company_id else None,
        ) or _primary_company(session)

    def get_line(session: Session, commission_id: str) -> CommissionLineRow:
        item = session.get(CommissionLineRow, commission_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Commission line not found.")
        return item

    def duplicate_lines(
        session: Session, company_id: str, employee_id: UUID, period_month: str
    ) -> list[CommissionLineRow]:
        return list(
            session.scalars(
                select(CommissionLineRow).where(
                    CommissionLineRow.company_id == company_id,
                    CommissionLineRow.employee_id == employee_id,
                    CommissionLineRow.period_month == period_month,
                    CommissionLineRow.deleted_at.is_(None),
                )
            )
        )

    # --- Voucher helpers -------------------------------------------------

    def get_voucher(session: Session, voucher_id: str) -> CommissionVoucherRow:
        voucher = session.get(CommissionVoucherRow, voucher_id)
        if voucher is None or voucher.deleted_at is not None:
            raise DomainError("not_found", "Commission voucher not found.")
        return voucher

    def voucher_lines(
        session: Session, voucher_ids: list[str]
    ) -> dict[str, list[tuple[CommissionLineRow, EmployeeRow]]]:
        if not voucher_ids:
            return {}
        rows = session.execute(
            select(CommissionLineRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .where(
                CommissionLineRow.voucher_id.in_(voucher_ids),
                CommissionLineRow.deleted_at.is_(None),
            )
            .order_by(CommissionLineRow.line_no, CommissionLineRow.created_at, CommissionLineRow.id)
        ).all()
        grouped: dict[str, list[tuple[CommissionLineRow, EmployeeRow]]] = {}
        for line, employee in rows:
            if line.voucher_id is not None:
                grouped.setdefault(str(line.voucher_id), []).append((line, employee))
        return grouped

    def line_payload(line: CommissionLineRow, employee: EmployeeRow | None) -> dict[str, Any]:
        return {
            "id": line.id,
            "voucher_id": line.voucher_id,
            "line_no": line.line_no,
            "employee_id": str(line.employee_id),
            "employee_code": employee.code if employee is not None else None,
            "employee_name": employee.full_name if employee is not None else None,
            "designation": employee.designation if employee is not None else None,
            "department": employee.department if employee is not None else None,
            "amount": line.amount,
            "currency": line.currency,
            "commission_type": line.commission_type,
            "remarks": line.note,
            "period_month": line.period_month,
            "status": line.status,
            "version": line.version,
        }

    def voucher_payload(
        voucher: CommissionVoucherRow,
        lines: list[tuple[CommissionLineRow, EmployeeRow]] | None = None,
        *,
        line_count: int | None = None,
        total: Decimal | None = None,
    ) -> dict[str, Any]:
        line_items = [
            line_payload(line, employee) for line, employee in (lines or [])
        ]
        computed_total = sum(
            (line.amount for line, _ in (lines or [])), Decimal("0")
        )
        return {
            "id": voucher.id,
            "company_id": voucher.company_id,
            "voucher_no": voucher.voucher_code,
            "voucher_number": voucher.voucher_number,
            "voucher_date": voucher.voucher_date.isoformat() if voucher.voucher_date else None,
            "period_month": voucher.period_month,
            "status": voucher.status,
            "note": voucher.note,
            "paid_on": voucher.paid_on.isoformat() if voucher.paid_on else None,
            "currency": line_items[0]["currency"] if line_items else "BHD",
            "line_count": line_count if line_count is not None else len(line_items),
            "total": total if total is not None else computed_total,
            "lines": line_items,
            "created_at": voucher.created_at.isoformat() if voucher.created_at else None,
            "created_by": voucher.created_by,
            "version": voucher.version,
        }

    def reject_in_voucher_duplicates(lines: list[VoucherLineIn]) -> None:
        """Hard-block the same employee twice inside one voucher (exact business key)."""
        seen: set[UUID] = set()
        for line in lines:
            if line.employee_id in seen:
                raise DomainError(
                    "duplicate_employee_in_voucher",
                    "The same employee appears more than once in this voucher; "
                    "merge the amounts into a single line.",
                )
            seen.add(line.employee_id)

    def validate_voucher_employees(
        session: Session, company_id: str, lines: list[VoucherLineIn]
    ) -> dict[UUID, EmployeeRow]:
        employees: dict[UUID, EmployeeRow] = {}
        for line in lines:
            if line.employee_id in employees:
                continue
            employee = session.scalar(
                select(EmployeeRow).where(
                    EmployeeRow.id == line.employee_id,
                    EmployeeRow.deleted_at.is_(None),
                )
            )
            if employee is None:
                raise DomainError("not_found", "Active employee not found for a voucher line.")
            try:
                employee_company = coerce_company_id(employee.company_id)
            except ValueError:
                employee_company = str(employee.company_id)
            if employee_company != company_id:
                raise DomainError(
                    "company_mismatch",
                    "A voucher line employee belongs to a different company.",
                )
            employees[line.employee_id] = employee
        return employees

    def voucher_duplicates(
        session: Session,
        company_id: str,
        lines: list[VoucherLineIn],
        period_month: str,
        employees: dict[UUID, EmployeeRow],
        exclude_voucher_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Warn when an employee already has a commission line for the same month.

        In-voucher repeats are rejected earlier with 422 (reject_in_voucher_duplicates),
        so only cross-voucher same-month duplicates produce warnings here.
        """
        warnings: list[dict[str, Any]] = []
        seen: set[UUID] = set()
        for line in lines:
            if line.employee_id in seen:
                continue
            seen.add(line.employee_id)
            existing = duplicate_lines(session, company_id, line.employee_id, period_month)
            if exclude_voucher_id is not None:
                existing = [d for d in existing if d.voucher_id != exclude_voucher_id]
            if existing:
                employee = employees.get(line.employee_id)
                warnings.append(
                    {
                        "employee_id": str(line.employee_id),
                        "employee_name": employee.full_name if employee else None,
                        "kind": "same_month",
                        "existing": len(existing),
                    }
                )
        return warnings

    def add_voucher_lines(
        session: Session,
        voucher: CommissionVoucherRow,
        lines: list[VoucherLineIn],
        currency: str,
        actor: str,
    ) -> None:
        for position, line in enumerate(lines, start=1):
            session.add(
                CommissionLineRow(
                    company_id=voucher.company_id,
                    voucher_id=voucher.id,
                    line_no=position,
                    employee_id=line.employee_id,
                    period_month=voucher.period_month,
                    amount=line.amount,
                    currency=currency,
                    commission_type=line.commission_type,
                    note=line.remarks,
                    status=voucher.status,
                    paid_on=voucher.paid_on,
                    created_by=actor,
                )
            )

    # NOTE: /meta, /bulk-delete, and /vouchers must register before /{commission_id}.
    @router.get("/v1/commissions/meta")
    def commissions_meta(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view_auth)],
        company_id: CompanyId | None = None,
    ) -> dict[str, Any]:
        cid = resolve_company(session, company_id, claims)
        months = [
            row[0]
            for row in session.execute(
                select(CommissionLineRow.period_month)
                .where(
                    CommissionLineRow.company_id == cid,
                    CommissionLineRow.deleted_at.is_(None),
                )
                .distinct()
                .order_by(CommissionLineRow.period_month.desc())
            )
        ]
        departments = [
            row[0]
            for row in session.execute(
                select(EmployeeRow.department)
                .where(EmployeeRow.deleted_at.is_(None), EmployeeRow.department != "")
                .distinct()
                .order_by(EmployeeRow.department)
            )
        ]
        types = [
            row[0]
            for row in session.execute(
                select(CommissionLineRow.commission_type)
                .where(
                    CommissionLineRow.company_id == cid,
                    CommissionLineRow.deleted_at.is_(None),
                )
                .distinct()
                .order_by(CommissionLineRow.commission_type)
            )
        ]
        return {
            "company_id": cid,
            "months": months,
            "statuses": list(COMMISSION_STATUSES),
            "departments": departments,
            "commission_types": sorted({*types, "manual"}),
            "currencies": ["BHD"],
        }

    @router.post("/v1/commissions/bulk-delete")
    def bulk_delete_commissions(
        payload: BulkDeleteRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
    ) -> dict[str, Any]:
        cid = resolve_company(session, None, claims)
        deleted = 0
        missing: list[str] = []
        now = datetime.now(UTC)
        actor = str(claims.username or claims.subject)
        for raw_id in dict.fromkeys(payload.ids):
            item = session.get(CommissionLineRow, raw_id)
            if item is None or item.deleted_at is not None or item.company_id != cid:
                missing.append(raw_id)
                continue
            item.deleted_at = now
            item.updated_by = actor
            item.version += 1
            deleted += 1
        session.flush()
        return {"deleted": deleted, "missing": missing}

    # --- Excel import (template → preview → commit) ------------------------

    @router.post("/v1/commissions/import/preview")
    async def preview_commission_import(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
        file: Annotated[UploadFile, File()],
        default_month: Annotated[str | None, Query(pattern=_PERIOD_MONTH_RE)] = None,
    ) -> dict[str, Any]:
        cid = resolve_company(session, None, claims)
        try:
            records = parse_commission_workbook(await file.read())
        except Exception as exc:
            raise DomainError(
                "import_parse_failed",
                f"Could not read the workbook: {exc}",
            ) from exc
        month = default_month or date.today().strftime("%Y-%m")
        rows = _preview_commission_import(session, cid, records, month)
        return {
            "file_name": file.filename or "commission-import.xlsx",
            "summary": {
                "total": len(rows),
                "ready": sum(1 for row in rows if row["severity"] == "READY"),
                "errors": sum(1 for row in rows if row["severity"] == "ERROR"),
                "warnings": sum(1 for row in rows if row["duplicate_warning"]),
                "vouchers": len(
                    {
                        (row["voucher_group"].casefold(), row["period_month"])
                        for row in rows
                        if row["severity"] == "READY"
                    }
                ),
            },
            "rows": rows,
        }

    @router.post("/v1/commissions/import/commit")
    def commit_commission_import(
        payload: CommissionImportCommit,
        response: Response,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
    ) -> dict[str, Any]:
        cid = resolve_company(session, None, claims)
        selected = [row for row in payload.rows if row.selected]
        if not selected:
            raise DomainError("no_rows_selected", "Select at least one valid row to import.")
        default_month = payload.period_month or date.today().strftime("%Y-%m")
        records = [
            {
                "_row": row.row,
                "employee_code": row.employee_code,
                "amount": row.amount,
                "remarks": row.remarks,
                "period_month": row.period_month,
                "voucher_date": row.voucher_date,
                "voucher_group": row.voucher_group,
            }
            for row in selected
        ]
        preview = _preview_commission_import(session, cid, records, default_month)
        if any(row["severity"] != "READY" for row in preview):
            raise DomainError("invalid_import_rows", "One or more selected rows failed validation.")
        duplicates = [row for row in preview if row["duplicate_warning"]]
        if duplicates and not payload.allow_duplicate:
            response.status_code = 200
            names = ", ".join(
                row["employee_name"] or row["employee_code"] for row in duplicates[:5]
            )
            return {
                "committed": False,
                "imported": 0,
                "duplicate_warning": True,
                "message": (
                    f"{len(duplicates)} employee(s) already have commission lines "
                    f"this month: {names}."
                ),
            }
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in preview:
            key = (row["voucher_group"].casefold(), row["period_month"])
            groups.setdefault(key, []).append(row)
        actor = str(claims.username or claims.subject)
        voucher_nos: list[str] = []
        imported = 0
        for (_group, month), rows in groups.items():
            lines = [
                VoucherLineIn(
                    employee_id=UUID(row["employee_id"]),
                    amount=Decimal(row["amount"]),
                    remarks=row["remarks"],
                )
                for row in rows
            ]
            reject_in_voucher_duplicates(lines)
            validate_voucher_employees(session, cid, lines)
            voucher_date = next(
                (date.fromisoformat(row["voucher_date"]) for row in rows if row["voucher_date"]),
                date.today(),
            )
            voucher = CommissionVoucherRow(
                company_id=cid,
                voucher_date=voucher_date,
                period_month=month,
                status=payload.status,
                note=payload.note,
                paid_on=date.today() if payload.status == "paid" else None,
                created_by=actor,
            )
            session.add(voucher)
            session.flush()
            add_voucher_lines(session, voucher, lines, "BHD", actor)
            voucher_nos.append(voucher.voucher_code)
            imported += len(rows)
        session.flush()
        return {
            "committed": True,
            "imported": imported,
            "vouchers": len(groups),
            "voucher_nos": voucher_nos,
            "duplicate_warning": bool(duplicates),
        }

    # --- Voucher endpoints (header + multiple employee lines) -------------

    @router.get("/v1/commissions/vouchers")
    def list_vouchers(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view_auth)],
        month: Annotated[str | None, Query(pattern=_PERIOD_MONTH_RE)] = None,
        month_from: Annotated[str | None, Query(pattern=_PERIOD_MONTH_RE)] = None,
        month_to: Annotated[str | None, Query(pattern=_PERIOD_MONTH_RE)] = None,
        status: Literal["draft", "approved", "paid"] | None = None,
        employee_id: UUID | None = None,
        amount_min: Decimal | None = Query(default=None, ge=0),
        amount_max: Decimal | None = Query(default=None, ge=0),
        voucher_no: Annotated[str | None, Query(max_length=40)] = None,
        currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
        search: Annotated[str, Query(max_length=100)] = "",
        company_id: CompanyId | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[dict[str, Any]]:
        cid = resolve_company(session, company_id, claims)
        totals_sq = (
            select(
                CommissionLineRow.voucher_id.label("voucher_id"),
                func.coalesce(func.sum(CommissionLineRow.amount), 0).label("total"),
                func.count(CommissionLineRow.id).label("line_count"),
            )
            .where(CommissionLineRow.deleted_at.is_(None))
            .group_by(CommissionLineRow.voucher_id)
            .subquery()
        )
        query = (
            select(CommissionVoucherRow, totals_sq.c.total, totals_sq.c.line_count)
            .outerjoin(totals_sq, totals_sq.c.voucher_id == CommissionVoucherRow.id)
            .where(
                CommissionVoucherRow.deleted_at.is_(None),
                CommissionVoucherRow.company_id == cid,
            )
        )
        if month is not None:
            query = query.where(CommissionVoucherRow.period_month == month)
        if month_from is not None:
            query = query.where(CommissionVoucherRow.period_month >= month_from)
        if month_to is not None:
            query = query.where(CommissionVoucherRow.period_month <= month_to)
        if status is not None:
            query = query.where(CommissionVoucherRow.status == status)
        if employee_id is not None:
            query = query.where(
                CommissionVoucherRow.id.in_(
                    select(CommissionLineRow.voucher_id).where(
                        CommissionLineRow.employee_id == employee_id,
                        CommissionLineRow.voucher_id.is_not(None),
                        CommissionLineRow.deleted_at.is_(None),
                    )
                )
            )
        if amount_min is not None:
            query = query.where(func.coalesce(totals_sq.c.total, 0) >= amount_min)
        if amount_max is not None:
            query = query.where(func.coalesce(totals_sq.c.total, 0) <= amount_max)
        if currency:
            query = query.where(
                CommissionVoucherRow.id.in_(
                    select(CommissionLineRow.voucher_id).where(
                        CommissionLineRow.currency == currency.upper(),
                        CommissionLineRow.voucher_id.is_not(None),
                        CommissionLineRow.deleted_at.is_(None),
                    )
                )
            )
        if voucher_no:
            digits = voucher_no.strip().upper().removeprefix("CM-").lstrip("0") or "0"
            if digits.isdigit():
                query = query.where(CommissionVoucherRow.voucher_number == int(digits))
            else:
                query = query.where(CommissionVoucherRow.voucher_number == -1)
        if search:
            term = f"%{search}%"
            query = query.where(
                CommissionVoucherRow.note.ilike(term)
                | CommissionVoucherRow.id.in_(
                    select(CommissionLineRow.voucher_id)
                    .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
                    .where(
                        CommissionLineRow.voucher_id.is_not(None),
                        CommissionLineRow.deleted_at.is_(None),
                        EmployeeRow.code.ilike(term) | EmployeeRow.full_name.ilike(term),
                    )
                )
            )
        rows = session.execute(
            query.order_by(
                func.coalesce(CommissionVoucherRow.voucher_number, 0).desc(),
                CommissionVoucherRow.id,
            )
            .limit(limit)
            .offset(offset)
        ).all()
        voucher_ids = [voucher.id for voucher, _total, _count in rows]
        grouped = voucher_lines(session, voucher_ids)
        return [
            voucher_payload(
                voucher,
                grouped.get(voucher.id, []),
                line_count=int(count or 0),
                total=Decimal(str(total or 0)),
            )
            for voucher, total, count in rows
        ]

    @router.post("/v1/commissions/vouchers", status_code=201)
    def create_voucher(
        payload: VoucherCreate,
        response: Response,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
    ) -> dict[str, Any]:
        cid = resolve_company(session, payload.company_id, claims)
        reject_in_voucher_duplicates(payload.lines)
        employees = validate_voucher_employees(session, cid, payload.lines)
        warnings = voucher_duplicates(session, cid, payload.lines, payload.period_month, employees)
        if warnings and not payload.allow_duplicate:
            response.status_code = 200
            names = ", ".join(w["employee_name"] or "?" for w in warnings[:5])
            return {
                "created": False,
                "duplicate_warning": True,
                "duplicates": warnings,
                "message": (
                    f"{len(warnings)} employee(s) already have commission lines for "
                    f"{payload.period_month}: {names}."
                ),
            }
        actor = str(claims.username or claims.subject)
        voucher = CommissionVoucherRow(
            company_id=cid,
            voucher_date=payload.voucher_date or date.today(),
            period_month=payload.period_month,
            status=payload.status,
            note=payload.note,
            paid_on=date.today() if payload.status == "paid" else None,
            created_by=actor,
        )
        session.add(voucher)
        session.flush()
        add_voucher_lines(session, voucher, payload.lines, payload.currency.upper(), actor)
        session.flush()
        lines = voucher_lines(session, [voucher.id]).get(voucher.id, [])
        return {
            **voucher_payload(voucher, lines),
            "created": True,
            "duplicate_warning": bool(warnings),
        }

    @router.get("/v1/commissions/vouchers/{voucher_id}")
    def get_voucher_detail(
        voucher_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(view_auth)],
    ) -> dict[str, Any]:
        voucher = get_voucher(session, voucher_id)
        lines = voucher_lines(session, [voucher.id]).get(voucher.id, [])
        return voucher_payload(voucher, lines)

    @router.get("/v1/commissions/vouchers/{voucher_id}/print.pdf")
    def print_voucher(
        voucher_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(view_auth)],
    ) -> Response:
        voucher = get_voucher(session, voucher_id)
        lines = voucher_lines(session, [voucher.id]).get(voucher.id, [])
        company = session.get(CompanyRow, voucher.company_id)
        columns = ("Code", "Name", "Designation", "Department", "Commission", "Remarks")
        rows: list[tuple[Any, ...]] = [
            (
                employee.code,
                employee.full_name,
                employee.designation or "",
                employee.department or "",
                f"{line.amount:.3f}",
                line.note or "",
            )
            for line, employee in lines
        ]
        total = sum((line.amount for line, _ in lines), Decimal("0"))
        rows.append(("", "", "", "TOTAL", f"{total:.3f}", ""))
        code = voucher.voucher_code or voucher.id[:8]
        month_label = datetime.strptime(voucher.period_month, "%Y-%m").strftime("%B %Y")
        title = (
            f"Commission Voucher {code} — {voucher.voucher_date.isoformat()} "
            f"({month_label})"
        )
        pdf = build_pdf_report(
            title,
            columns,
            rows,
            company_name=company.name if company is not None else "HCM Airfare Management",
        )
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="commission-{code}.pdf"'},
        )

    @router.patch("/v1/commissions/vouchers/{voucher_id}")
    def update_voucher(
        voucher_id: str,
        payload: VoucherUpdate,
        response: Response,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        voucher = get_voucher(session, voucher_id)
        if voucher.version != if_match:
            raise DomainError(
                "stale_version", "The commission voucher was modified by another user."
            )
        if voucher.status == "paid" and not (set(claims.roles) & _ADMIN_ROLES):
            raise DomainError(
                "commission_paid",
                "A paid commission voucher can only be edited by an admin.",
            )
        actor = str(claims.username or claims.subject)
        changes = payload.model_dump(exclude_unset=True)
        new_month = changes.get("period_month", voucher.period_month)
        # model_dump serializes nested models to dicts; use the typed attribute.
        new_lines = payload.lines if "lines" in changes else None
        if new_lines is not None:
            reject_in_voucher_duplicates(new_lines)
            employees = validate_voucher_employees(session, voucher.company_id, new_lines)
            warnings = voucher_duplicates(
                session,
                voucher.company_id,
                new_lines,
                str(new_month),
                employees,
                exclude_voucher_id=voucher.id,
            )
            if warnings and not payload.allow_duplicate:
                response.status_code = 200
                names = ", ".join(w["employee_name"] or "?" for w in warnings[:5])
                return {
                    "created": False,
                    "updated": False,
                    "duplicate_warning": True,
                    "duplicates": warnings,
                    "message": (
                        f"{len(warnings)} employee(s) already have commission lines for "
                        f"{new_month}: {names}."
                    ),
                    "version": voucher.version,
                }
        if "voucher_date" in changes and payload.voucher_date is not None:
            voucher.voucher_date = payload.voucher_date
        if "period_month" in changes and payload.period_month is not None:
            voucher.period_month = payload.period_month
        if "note" in changes and payload.note is not None:
            voucher.note = payload.note
        if "status" in changes and payload.status is not None:
            voucher.status = payload.status
            if payload.status == "paid" and "paid_on" not in changes:
                voucher.paid_on = date.today()
            if payload.status != "paid":
                voucher.paid_on = None
        if "paid_on" in changes:
            voucher.paid_on = payload.paid_on
        currency = (changes.get("currency") or "").upper() or None
        if new_lines is not None:
            now = datetime.now(UTC)
            for line, _employee in voucher_lines(session, [voucher.id]).get(voucher.id, []):
                line.deleted_at = now
                line.updated_by = actor
                line.version += 1
            add_voucher_lines(
                session, voucher, new_lines, currency or "BHD", actor
            )
        # Keep line status / month coherent when only the header changed.
        header_sync = new_lines is None and (
            "status" in changes or "period_month" in changes or "paid_on" in changes
        )
        if header_sync:
            for line, _employee in voucher_lines(session, [voucher.id]).get(voucher.id, []):
                line.period_month = voucher.period_month
                line.status = voucher.status
                line.paid_on = voucher.paid_on
                line.updated_by = actor
                line.version += 1
        voucher.updated_by = actor
        voucher.version += 1
        session.flush()
        lines = voucher_lines(session, [voucher.id]).get(voucher.id, [])
        return {
            **voucher_payload(voucher, lines),
            "updated": True,
            "duplicate_warning": False,
        }

    @router.delete("/v1/commissions/vouchers/{voucher_id}", status_code=204)
    def delete_voucher(
        voucher_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        voucher = get_voucher(session, voucher_id)
        if voucher.version != if_match:
            raise DomainError(
                "stale_version", "The commission voucher was modified by another user."
            )
        if voucher.status == "paid" and not (set(claims.roles) & _ADMIN_ROLES):
            raise DomainError(
                "commission_paid",
                "A paid commission voucher can only be deleted by an admin.",
            )
        now = datetime.now(UTC)
        actor = str(claims.username or claims.subject)
        for line, _employee in voucher_lines(session, [voucher.id]).get(voucher.id, []):
            line.deleted_at = now
            line.updated_by = actor
            line.version += 1
        voucher.deleted_at = now
        voucher.updated_by = actor
        voucher.version += 1
        session.flush()
        return Response(status_code=204)

    @router.get("/v1/commissions")
    def list_commissions(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view_auth)],
        search: Annotated[str, Query(max_length=100)] = "",
        employee_id: UUID | None = None,
        department: Annotated[str | None, Query(max_length=120)] = None,
        month_from: Annotated[str | None, Query(pattern=_PERIOD_MONTH_RE)] = None,
        month_to: Annotated[str | None, Query(pattern=_PERIOD_MONTH_RE)] = None,
        amount_min: Decimal | None = Query(default=None, ge=0),
        amount_max: Decimal | None = Query(default=None, ge=0),
        currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
        status: Literal["draft", "approved", "paid"] | None = None,
        commission_type: Annotated[str | None, Query(max_length=40)] = None,
        created_by: Annotated[str | None, Query(max_length=36)] = None,
        company_id: CompanyId | None = None,
        sort_by: Literal["created_at", "period_month", "amount", "status"] = "created_at",
        sort_order: Literal["asc", "desc"] = "desc",
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[dict[str, Any]]:
        cid = resolve_company(session, company_id, claims)
        query = (
            select(CommissionLineRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .where(
                CommissionLineRow.deleted_at.is_(None),
                CommissionLineRow.company_id == cid,
            )
        )
        if employee_id is not None:
            query = query.where(CommissionLineRow.employee_id == employee_id)
        if department:
            query = query.where(EmployeeRow.department == department)
        if month_from is not None:
            query = query.where(CommissionLineRow.period_month >= month_from)
        if month_to is not None:
            query = query.where(CommissionLineRow.period_month <= month_to)
        if amount_min is not None:
            query = query.where(CommissionLineRow.amount >= amount_min)
        if amount_max is not None:
            query = query.where(CommissionLineRow.amount <= amount_max)
        if currency:
            query = query.where(CommissionLineRow.currency == currency.upper())
        if status is not None:
            query = query.where(CommissionLineRow.status == status)
        if commission_type:
            query = query.where(CommissionLineRow.commission_type == commission_type)
        if created_by:
            query = query.where(CommissionLineRow.created_by == created_by)
        if search:
            term = f"%{search}%"
            query = query.where(
                EmployeeRow.code.ilike(term)
                | EmployeeRow.full_name.ilike(term)
                | CommissionLineRow.note.ilike(term)
            )
        ordering = (
            _SORT_COLUMNS[sort_by].desc()
            if sort_order == "desc"
            else _SORT_COLUMNS[sort_by].asc()
        )
        pairs = session.execute(
            query.order_by(ordering, CommissionLineRow.id).limit(limit).offset(offset)
        ).all()
        return [_row_payload(item, employee) for item, employee in pairs]

    @router.post("/v1/commissions")
    def create_commission(
        payload: CommissionCreate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
    ) -> dict[str, Any]:
        """Deprecated standalone line create — refused to prevent orphan lines.

        Lines posted here carried no voucher_id, so they were invisible in the
        voucher register while still counted by commission reports (truth-mode
        finding 2026-09-21). Use the voucher API instead.
        """
        raise DomainError(
            "gone",
            "Standalone commission lines are deprecated. Create a voucher via "
            "POST /v1/commissions/vouchers (or import Excel via "
            "/v1/commissions/import/preview + /commit) so every line belongs "
            "to a voucher.",
        )

    @router.get("/v1/commissions/{commission_id}")
    def get_commission(
        commission_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(view_auth)],
    ) -> dict[str, Any]:
        item = get_line(session, commission_id)
        employee = session.get(EmployeeRow, item.employee_id)
        return _row_payload(item, employee)

    @router.patch("/v1/commissions/{commission_id}")
    def update_commission(
        commission_id: str,
        payload: CommissionUpdate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(write_auth)],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = get_line(session, commission_id)
        if item.version != if_match:
            raise DomainError(
                "stale_version", "The commission line was modified by another user."
            )
        if item.status == "paid" and not (set(claims.roles) & _ADMIN_ROLES):
            raise DomainError(
                "commission_paid",
                "A paid commission line can only be edited by an admin.",
            )
        changes = payload.model_dump(exclude_unset=True)
        if "employee_id" in changes:
            employee = session.scalar(
                select(EmployeeRow).where(
                    EmployeeRow.id == payload.employee_id,
                    EmployeeRow.deleted_at.is_(None),
                )
            )
            if employee is None:
                raise DomainError("not_found", "Active employee not found.")
            item.employee_id = payload.employee_id  # type: ignore[assignment]
        if "period_month" in changes:
            item.period_month = payload.period_month  # type: ignore[assignment]
        if "amount" in changes:
            item.amount = payload.amount  # type: ignore[assignment]
        if "currency" in changes and payload.currency is not None:
            item.currency = payload.currency.upper()
        if "commission_type" in changes and payload.commission_type is not None:
            item.commission_type = payload.commission_type
        if "note" in changes and payload.note is not None:
            item.note = payload.note
        if "status" in changes and payload.status is not None:
            item.status = payload.status
            if payload.status == "paid" and item.paid_on is None and "paid_on" not in changes:
                item.paid_on = date.today()
            if payload.status != "paid":
                item.paid_on = None
        if "paid_on" in changes:
            item.paid_on = payload.paid_on
        item.updated_by = str(claims.username or claims.subject)
        item.version += 1
        session.flush()
        employee = session.get(EmployeeRow, item.employee_id)
        return _row_payload(item, employee)

    @router.delete("/v1/commissions/{commission_id}", status_code=204)
    def delete_commission(
        commission_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(write_auth)],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = get_line(session, commission_id)
        if item.version != if_match:
            raise DomainError(
                "stale_version", "The commission line was modified by another user."
            )
        item.deleted_at = datetime.now(UTC)
        item.version += 1
        return Response(status_code=204)

    return router
