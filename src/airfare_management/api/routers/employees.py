"""Employee CRUD and import routes ? extracted from api.main."""

import json
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile
from sqlalchemy import case, func, select, text, update
from sqlalchemy.orm import Session

from airfare_management.api.data_exchange import MAX_FILE_BYTES
from airfare_management.api.dependencies import Claims
from airfare_management.company_ids import CompanyId, enforce_company_scope, scoped_company_id
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import AuditRow, EmployeeRow
from airfare_management.infrastructure.documents import export_workbook, parse_employee_workbook
from airfare_management.infrastructure.schema import (
    CompanyRow,
    EssRequestRow,
    LoanRow,
    LookupRow,
    OpeningBalanceRow,
    TicketRow,
    UserRow,
)

_REUSABLE_BY_ENGINE: dict[str, bool] = {}

# Department sync only ever touches these two lookup types (docs claim the scope;
# the apply path enforces it explicitly).
DEPARTMENT_SYNC_LOOKUP_TYPES = frozenset({"departments", "emp_departments"})


def _normalize_reporting_officer_id(
    session: Session,
    raw: str | None,
    *,
    company_id: str,
    self_id: str | None = None,
) -> str | None:
    """Resolve Reporting-to to an Employee Master UUID (same company, not self)."""
    key = (str(raw).strip() if raw is not None else "")
    if not key:
        return None
    officer: EmployeeRow | None = None
    try:
        officer = session.get(EmployeeRow, UUID(key))
    except (ValueError, TypeError):
        officer = None
    if officer is None or officer.deleted_at is not None:
        officer = session.scalar(
            select(EmployeeRow).where(
                func.upper(EmployeeRow.code) == key.upper(),
                EmployeeRow.company_id == str(company_id),
                EmployeeRow.deleted_at.is_(None),
            )
        )
    if officer is None or officer.deleted_at is not None:
        raise DomainError(
            "invalid_reporting_officer",
            "Reporting manager must be selected from Employee Master.",
        )
    if str(officer.company_id) != str(company_id):
        raise DomainError(
            "invalid_reporting_officer",
            "Reporting manager must belong to the same company.",
        )
    if self_id and str(officer.id) == str(self_id):
        raise DomainError(
            "invalid_reporting_officer",
            "An employee cannot report to themselves.",
        )
    return str(officer.id)


async def _read_workbook_upload(file: UploadFile, *, limit: int | None = None) -> bytes:
    """Read an Excel upload under the Data Exchange 10 MB ceiling.

    The declared size is rejected before ``file.read()`` buffers the body, and the
    read itself is capped so a mis-declared length cannot stream past the limit.
    """
    cap = MAX_FILE_BYTES if limit is None else limit
    if file.size is not None and file.size > cap:
        raise DomainError("file_too_large", "The workbook is larger than 10 MB.")
    data = await file.read(cap + 1)
    if len(data) > cap:
        raise DomainError("file_too_large", "The workbook is larger than 10 MB.")
    return data


def history_changes(raw: object) -> dict[str, dict[str, str | None]]:
    """Field diffs as ``{field: {old, new}}``. A stored JSON string is accepted."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, dict[str, str | None]] = {}
    for key, value in raw.items():
        if not isinstance(value, dict):
            continue
        old = value.get("old")
        new = value.get("new")
        clean[str(key)] = {
            "old": None if old is None else str(old),
            "new": None if new is None else str(new),
        }
    return clean


def apply_salary_components(fields: dict[str, Any], *, existing: EmployeeRow | None = None) -> None:
    """Keep monthly_salary = Basic + HRA + Special Duty when any component is present.

    Matches Focus Soft / offer-letter pay breakup. Null components count as 0 in the sum
    once at least one component is set; otherwise leave monthly_salary as provided.
    """
    keys = ("basic_salary", "hra", "special_duty_allowance")
    if not any(k in fields for k in keys):
        return
    values: list[Decimal] = []
    for key in keys:
        if key in fields:
            raw = fields.get(key)
        elif existing is not None:
            raw = getattr(existing, key, None)
        else:
            raw = None
        values.append(Decimal(0) if raw is None else Decimal(str(raw)))
    fields["monthly_salary"] = sum(values, Decimal(0))


def deleted_codes_reusable(session: Session) -> bool:
    """True when the employee-code unique index ignores removed employees.

    Older MSSQL installs created ``ux_employees_company_code_active`` without its
    ``deleted_at IS NULL`` filter, so a removed employee's code still blocks inserts there.
    """
    bind = session.get_bind()
    key = str(bind.url)
    if key not in _REUSABLE_BY_ENGINE:
        if bind.dialect.name != "mssql":
            _REUSABLE_BY_ENGINE[key] = True
        else:
            unfiltered = session.scalar(
                text(
                    "SELECT COUNT(*) FROM sys.indexes WHERE object_id = OBJECT_ID('dbo.employees') "
                    "AND name = 'ux_employees_company_code_active' AND has_filter = 0"
                )
            )
            _REUSABLE_BY_ENGINE[key] = not unfiltered
    return _REUSABLE_BY_ENGINE[key]


def create_employees_router(
    database: Callable[[], Generator[Session, None, None]],
    authenticated: Callable[..., Any],
    authorized: Callable[..., Callable[[Claims], Claims]],
    scoped_employee_id: Callable[[Session, Claims], UUID | None],
) -> APIRouter:
    """Wire /v1/employees* using app-scoped auth and helpers from main (lazy)."""
    import airfare_management.api.main as M

    EMPLOYEE_API_FIELDS = M.EMPLOYEE_API_FIELDS
    EMPLOYEE_COLUMNS = M.EMPLOYEE_COLUMNS
    EmployeeCreate = M.EmployeeCreate
    EmployeeImportCommit = M.EmployeeImportCommit
    EmployeeImportCommitRow = M.EmployeeImportCommitRow
    EmployeeUpdate = M.EmployeeUpdate
    _commit_employee_import = M._commit_employee_import
    _employee_username_map = M._employee_username_map
    _import_summary = M._import_summary
    _plan_lookups_from_employee_records = M._plan_lookups_from_employee_records
    _preview_employee_import = M._preview_employee_import
    _row = M._row

    router = APIRouter(tags=["employees"])

    @router.get("/v1/employees")
    def employees(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        search: Annotated[str, Query(max_length=100)] = "",
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort_by: Literal["code", "full_name", "department", "branch", "join_date"] = "code",
        sort_order: Literal["asc", "desc"] = "asc",
        company_id: CompanyId | None = None,
    ) -> list[dict[str, Any]]:
        query = select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None))
        employee_scope = scoped_employee_id(session, claims)
        if employee_scope is not None:
            query = query.where(EmployeeRow.id == employee_scope)
        elif company_id is not None:
            # Explicit tenant filter (HRMS pickers) — still gated by membership.
            cid = enforce_company_scope(
                session,
                roles=claims.roles,
                user_id=str(claims.subject),
                company_id=str(company_id),
            )
            query = query.where(EmployeeRow.company_id == cid)
        else:
            company_scope = scoped_company_id(
                session, roles=claims.roles, user_id=str(claims.subject)
            )
            if company_scope is not None:
                query = query.where(EmployeeRow.company_id == company_scope)
        if search:
            term = f"%{search}%"
            linked_ids = select(UserRow.employee_id).where(
                UserRow.username.ilike(term),
                UserRow.deleted_at.is_(None),
                UserRow.employee_id.is_not(None),
            )
            query = query.where(
                EmployeeRow.code.ilike(term)
                | EmployeeRow.full_name.ilike(term)
                | EmployeeRow.passport_no.ilike(term)
                | EmployeeRow.designation.ilike(term)
                | EmployeeRow.department.ilike(term)
                | EmployeeRow.nationality.ilike(term)
                | EmployeeRow.email.ilike(term)
                | EmployeeRow.id.in_(linked_ids)
            )
        sort_column = {
            "code": EmployeeRow.code,
            "full_name": EmployeeRow.full_name,
            "department": EmployeeRow.department,
            "branch": EmployeeRow.branch,
            "join_date": EmployeeRow.join_date,
        }[sort_by]
        ordering = sort_column.desc() if sort_order == "desc" else sort_column.asc()
        items = list(
            session.scalars(query.order_by(ordering, EmployeeRow.id).limit(limit).offset(offset))
        )
        usernames = _employee_username_map(session, [item.id for item in items])
        return [
            {
                **_row(item, *EMPLOYEE_API_FIELDS),
                "username": usernames.get(item.id),
            }
            for item in items
        ]

    @router.get("/v1/employees/export.xlsx")
    def export_employees(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> Response:
        """Full PII workbook — restricted to admin/hr like the import desk."""
        query = select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None))
        company_scope = scoped_company_id(
            session, roles=claims.roles, user_id=str(claims.subject)
        )
        if company_scope is not None:
            query = query.where(EmployeeRow.company_id == company_scope)
        records = [
            _row(item, *EMPLOYEE_COLUMNS)
            for item in session.scalars(query.order_by(EmployeeRow.code))
        ]
        return Response(
            export_workbook("Employees", EMPLOYEE_COLUMNS, records),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="employees.xlsx"'},
        )

    @router.get("/v1/employees/{employee_id}")
    def employee_detail(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        scope = scoped_employee_id(session, claims)
        if scope is not None and scope != employee_id:
            raise DomainError("forbidden", "Employees may only access their own profile.")
        item = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
            )
        )
        if item is None:
            raise DomainError("not_found", "Employee not found.")
        if scope is None:
            company_scope = scoped_company_id(
                session, roles=claims.roles, user_id=str(claims.subject)
            )
            if company_scope is not None and str(item.company_id) != str(company_scope):
                raise DomainError("company_forbidden", "You are not allowed to access another company's data.")
        return _row(item, *EMPLOYEE_API_FIELDS)

    @router.get("/v1/employees/{employee_id}/history")
    def employee_history(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "auditor"))],
    ) -> dict[str, Any]:
        """Who changed this employee, and which fields moved. Newest first."""
        item = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
            )
        )
        if item is None:
            raise DomainError("not_found", "Employee not found.")
        events = session.scalars(
            select(AuditRow)
            .where(
                AuditRow.entity_type == "EmployeeRow",
                AuditRow.entity_id == str(employee_id),
            )
            .order_by(AuditRow.id.desc())
            .limit(50)
        ).all()
        actors = {
            user.id: user.username
            for user in session.scalars(
                select(UserRow).where(
                    UserRow.id.in_([event.actor_id for event in events if event.actor_id] or [""])
                )
            )
        }
        return {
            "employee_id": str(employee_id),
            "events": [
                {
                    "id": event.id,
                    "occurred_at": event.occurred_at.isoformat() if event.occurred_at else None,
                    "actor": actors.get(event.actor_id or "", event.actor_id),
                    "action": event.action,
                    "changes": history_changes(event.changes),
                }
                for event in events
            ],
        }

    @router.post("/v1/employees", status_code=201)
    def create_employee(
        payload: EmployeeCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        if session.get(CompanyRow, str(payload.company_id)) is None:
            raise DomainError("invalid_company", "The selected company does not exist.")
        code = payload.code.strip()
        holder = session.scalar(
            select(EmployeeRow)
            .where(
                EmployeeRow.company_id == str(payload.company_id),
                func.upper(EmployeeRow.code) == code.upper(),
            )
            .order_by(case((EmployeeRow.deleted_at.is_(None), 0), else_=1))
            .limit(1)
        )
        if holder is not None and holder.deleted_at is None:
            raise DomainError(
                "duplicate_employee_code",
                f"Employee code {holder.code} is already used by {holder.full_name}.",
            )
        if holder is not None and not deleted_codes_reusable(session):
            raise DomainError(
                "employee_code_retired",
                f"Employee code {holder.code} belonged to a removed employee "
                f"({holder.full_name}) and cannot be reused yet. Choose another code.",
            )
        now = datetime.now(UTC)
        fields = payload.model_dump()
        fields["code"] = code
        fields["company_id"] = str(fields["company_id"])
        apply_salary_components(fields)
        fields["reporting_officer_id"] = _normalize_reporting_officer_id(
            session,
            fields.get("reporting_officer_id"),
            company_id=fields["company_id"],
            self_id=None,
        )
        item = EmployeeRow(
            id=uuid4(),
            version=1,
            created_at=now,
            updated_at=now,
            deleted_at=None,
            **fields,
        )
        session.add(item)
        session.flush()
        return _row(item, *EMPLOYEE_API_FIELDS)

    @router.put("/v1/employees/{employee_id}")
    def update_employee(
        employee_id: UUID,
        payload: EmployeeUpdate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(EmployeeRow, employee_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Employee not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The employee was modified by another user.")
        updates = payload.model_dump(exclude_unset=True)
        apply_salary_components(updates, existing=item)
        target_company_id = str(item.company_id)
        if "company_id" in updates and updates["company_id"] is not None:
            target_company_id = str(updates["company_id"])
        for key, value in updates.items():
            if key in {"pay_group", "custom_airfare_rate", "max_entitlement_cap_rate"} and (
                key not in payload.model_fields_set
            ):
                continue
            if key == "reporting_officer_id":
                value = _normalize_reporting_officer_id(
                    session,
                    value,
                    company_id=target_company_id,
                    self_id=str(item.id),
                )
            if key == "company_id":
                if value is None:
                    continue
                new_company_id = str(value)
                if session.get(CompanyRow, new_company_id) is None:
                    raise DomainError("invalid_company", "The selected company does not exist.")
                if new_company_id != str(item.company_id):
                    holder = session.scalar(
                        select(EmployeeRow)
                        .where(
                            EmployeeRow.company_id == new_company_id,
                            func.upper(EmployeeRow.code) == item.code.upper(),
                            EmployeeRow.id != item.id,
                            EmployeeRow.deleted_at.is_(None),
                        )
                        .limit(1)
                    )
                    if holder is not None:
                        raise DomainError(
                            "duplicate_employee_code",
                            f"Employee code {item.code} is already used by "
                            f"{holder.full_name} in the target company.",
                        )
                value = new_company_id
            setattr(item, key, value)
        # Drop Reporting-to if company move leaves the officer in another company.
        if "company_id" in updates and "reporting_officer_id" not in updates:
            try:
                item.reporting_officer_id = _normalize_reporting_officer_id(
                    session,
                    item.reporting_officer_id,
                    company_id=str(item.company_id),
                    self_id=str(item.id),
                )
            except DomainError:
                item.reporting_officer_id = None
        item.version += 1
        return _row(item, *EMPLOYEE_API_FIELDS)

    @router.delete("/v1/employees/{employee_id}", status_code=204)
    def delete_employee(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = session.get(EmployeeRow, employee_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Employee not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The employee was modified by another user.")
        item.deleted_at = datetime.now(UTC)
        item.active = False
        item.version += 1
        now = item.deleted_at
        for model in (TicketRow, LoanRow, OpeningBalanceRow, EssRequestRow):
            session.execute(
                update(model).where(
                    model.employee_id == item.id,
                    model.deleted_at.is_(None),
                ).values(deleted_at=now, version=model.version + 1)
            )
        return Response(status_code=204)

    @router.post("/v1/employees/import/preview")
    async def preview_employee_import(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        file: Annotated[UploadFile, File()],
    ) -> dict[str, Any]:
        records = parse_employee_workbook(await _read_workbook_upload(file))
        rows = _preview_employee_import(session, records)
        lookups = _plan_lookups_from_employee_records(session, records)
        return {
            "file_name": file.filename or "employee-import.xlsx",
            "summary": _import_summary(rows),
            "lookups": lookups,
            "lookups_summary": {
                "insert": sum(1 for item in lookups if item.get("action") == "INSERT"),
                "update": sum(1 for item in lookups if item.get("action") == "UPDATE"),
                "unchanged": sum(1 for item in lookups if item.get("action") == "UNCHANGED"),
            },
            "rows": rows,
        }

    @router.post("/v1/employees/import/commit")
    def commit_employee_import(
        payload: EmployeeImportCommit,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        return _commit_employee_import(session, payload)

    @router.post("/v1/employees/import")
    async def import_employees(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        file: Annotated[UploadFile, File()],
        dry_run: bool = True,
    ) -> dict[str, Any]:
        records = parse_employee_workbook(await _read_workbook_upload(file))
        rows = _preview_employee_import(session, records)
        summary = _import_summary(rows)
        if not dry_run:
            selected = [row for row in rows if row.get("selected")]
            if summary["errors"]:
                raise DomainError(
                    "import_validation_failed", "Resolve import errors before committing."
                )
            return _commit_employee_import(
                session,
                EmployeeImportCommit(
                    rows=[
                        EmployeeImportCommitRow.model_validate(
                            {
                                key: value
                                for key, value in row.items()
                                if key not in {"severity", "status", "message", "action"}
                            }
                        )
                        for row in selected
                    ]
                ),
            )
        return {
            "rows": summary["total"],
            "accepted": summary["ready"],
            "errors": [
                {"row": row["row"], "error": row["message"]}
                for row in rows
                if row.get("severity") == "ERROR"
            ],
            "committed": False,
            "preview": rows,
            "summary": summary,
        }

    @router.post("/v1/employees/department-sync")
    async def sync_employee_departments(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        file: Annotated[UploadFile, File()],
        apply: bool = False,
    ) -> dict[str, Any]:
        """Smart Department + Emp. Department sync from the Focus Soft master workbook.

        One Excel file (same parser as employee import) is the authority:

        * Upsert Lookups ``departments`` and ``emp_departments`` from the distinct
          Excel values (display names preserved, trim/case normalized).
        * Re-point each employee's ``department`` / ``emp_department`` to the Excel
          row matched by employee code (exact, else unique leading-zero-insensitive).
        * Deactivate lookup entries of those two types that are absent from the
          Excel (never hard-delete; re-running the same file is a no-op).
        * Employees in the DB but missing from the Excel are left untouched and
          reported; Excel rows with unknown codes are skipped with a warning count.

        Dry-run by default — pass ``?apply=true`` to commit. Idempotent.
        """
        records = parse_employee_workbook(await _read_workbook_upload(file))

        def _distinct_values(field: str) -> list[str]:
            seen: set[str] = set()
            values: list[str] = []
            for record in records:
                value = str(record.get(field) or "").strip()
                if value and value.casefold() not in seen:
                    seen.add(value.casefold())
                    values.append(value)
            return values

        dept_values = _distinct_values("department")
        emp_dept_values = _distinct_values("emp_department")

        # Lookup upsert plan, scoped to the two department fields only — the filter
        # is enforced on the plan itself so the apply path can never touch the other
        # employee lookup types (designations, nationalities, pay groups, ...).
        lookup_plan = [
            item
            for item in _plan_lookups_from_employee_records(
                session,
                [
                    {
                        "department": record.get("department"),
                        "emp_department": record.get("emp_department"),
                    }
                    for record in records
                ],
            )
            if str(item.get("lookup_type")) in DEPARTMENT_SYNC_LOOKUP_TYPES
        ]

        # Active lookups of the scoped types that the Excel does not mention → DEACTIVATE.
        lookup_deactivations: list[dict[str, Any]] = []
        orphan_rows: list[LookupRow] = []
        for lookup_type, values in (
            ("departments", dept_values),
            ("emp_departments", emp_dept_values),
        ):
            needles = {value.casefold() for value in values}
            for item in session.scalars(
                select(LookupRow).where(
                    LookupRow.lookup_type == lookup_type,
                    LookupRow.deleted_at.is_(None),
                    LookupRow.active == True,  # noqa: E712 — MSSQL rejects `IS 1` from .is_(True)
                )
            ):
                if (
                    item.code.strip().casefold() in needles
                    or item.name.strip().casefold() in needles
                ):
                    continue
                orphan_rows.append(item)
                lookup_deactivations.append(
                    {
                        "lookup_type": lookup_type,
                        "code": item.code,
                        "name": item.name,
                        "action": "DEACTIVATE",
                        "message": f"Deactivate {lookup_type} {item.code} (not in workbook)",
                    }
                )

        # Employee matching by code.
        employees_by_code = M._employee_lookup(session)
        excel_keys: set[str] = set()
        for record in records:
            key = str(record.get("code") or "").strip().casefold()
            if key:
                excel_keys.add(key)
                excel_keys.add(key.lstrip("0"))
        unique_employees = {str(emp.id): emp for emp in employees_by_code.values()}
        not_in_excel = [
            {"code": emp.code, "full_name": emp.full_name}
            for emp in sorted(unique_employees.values(), key=lambda row: row.code)
            if emp.code.casefold() not in excel_keys
            and emp.code.casefold().lstrip("0") not in excel_keys
        ]

        now = datetime.now(UTC)
        matched = 0
        unchanged = 0
        blank_cells_skipped = 0
        skipped_unknown: list[dict[str, str]] = []
        pending_updates: list[tuple[EmployeeRow, str, str]] = []
        changes_sample: list[dict[str, Any]] = []
        for record in records:
            code = str(record.get("code") or "").strip()
            if not code:
                continue
            employee = M._find_employee_by_code(employees_by_code, code)
            if employee is None:
                skipped_unknown.append({"code": code, "name": str(record.get("full_name") or "")})
                continue
            matched += 1
            raw_dept = record.get("department")
            raw_emp_dept = record.get("emp_department")
            new_dept = (employee.department or "").strip() if raw_dept is None else str(raw_dept).strip()
            new_emp_dept = (
                (employee.emp_department or "").strip()
                if raw_emp_dept is None
                else str(raw_emp_dept).strip()
            )
            if raw_dept is not None and not str(raw_dept).strip():
                new_dept = (employee.department or "").strip()
                blank_cells_skipped += 1
            if raw_emp_dept is not None and not str(raw_emp_dept).strip():
                new_emp_dept = (employee.emp_department or "").strip()
                blank_cells_skipped += 1
            old_dept = (employee.department or "").strip()
            old_emp_dept = (getattr(employee, "emp_department", "") or "").strip()
            if new_dept == old_dept and new_emp_dept == old_emp_dept:
                unchanged += 1
                continue
            pending_updates.append((employee, new_dept, new_emp_dept))
            if len(changes_sample) < 25:
                changes_sample.append(
                    {
                        "code": employee.code,
                        "full_name": employee.full_name,
                        "department": {"old": old_dept, "new": new_dept},
                        "emp_department": {"old": old_emp_dept, "new": new_emp_dept},
                    }
                )

        result: dict[str, Any] = {
            "file_name": file.filename or "department-sync.xlsx",
            "dry_run": not apply,
            "applied": apply,
            "departments": dept_values,
            "emp_departments": emp_dept_values,
            "lookups": [
                *[item for item in lookup_plan if item.get("action") != "UNCHANGED"],
                *lookup_deactivations,
            ],
            "skipped_unknown": skipped_unknown[:50],
            "not_in_excel_employees": not_in_excel[:50],
            "changes_sample": changes_sample,
        }

        lookups_created = sum(1 for item in lookup_plan if item.get("action") == "INSERT")
        lookups_updated = sum(1 for item in lookup_plan if item.get("action") == "UPDATE")
        lookups_deactivated = len(lookup_deactivations)
        employees_updated = len(pending_updates)

        if apply:
            applied_lookups = M._apply_lookup_proposals(
                session,
                [item for item in lookup_plan if item.get("action") in {"INSERT", "UPDATE"}],
            )
            lookups_created = applied_lookups["lookups_created"]
            lookups_updated = applied_lookups["lookups_updated"]
            for item in orphan_rows:
                item.active = False
                item.updated_at = now
                item.version += 1
            for employee, new_dept, new_emp_dept in pending_updates:
                employee.department = new_dept
                employee.emp_department = new_emp_dept
                employee.updated_at = now
                employee.version += 1
            session.flush()

        result["summary"] = {
            "excel_rows": len(records),
            "employees_matched": matched,
            "employees_updated": employees_updated,
            "employees_unchanged": unchanged,
            "skipped_unknown_codes": len(skipped_unknown),
            "not_in_excel": len(not_in_excel),
            "blank_cells_skipped": blank_cells_skipped,
            "lookups_created": lookups_created,
            "lookups_updated": lookups_updated,
            "lookups_deactivated": lookups_deactivated,
        }
        return result

    return router
