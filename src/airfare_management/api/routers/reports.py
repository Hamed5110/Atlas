"""Report detail, export, and KPI routes."""

from collections.abc import Callable, Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims, require_acl
from airfare_management.api.schemas.report import ReportName
from airfare_management.application.reporting import (
    DEPRECATED_REPORTS,
    MAX_MULTI_VALUES,
    collect_commission_kpi,
    collect_report_rows,
    report_aggregate_value,
    report_filter_spec,
    with_totals_row,
)
from airfare_management.application.insight_reports import INSIGHT_REPORTS, collect_insight_report
from airfare_management.application.tt_report_catalog import (
    CALENDAR_REPORTS,
    TT_REPORT_KINDS,
    calendar_table,
    collect_tt_report,
)
from airfare_management.application.report_views import SELF_TOTALLED, ViewLayout, apply_report_view
from airfare_management.application.tt_report_catalog import tt_report_title
from airfare_management.company_ids import CompanyId, enforce_company_scope
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.documents import build_pdf_report, export_workbook

ReportRoles = ("admin", "hr", "finance", "auditor")


def _require_report_read(claims: Claims, report_name: str) -> None:
    """Per-report Read (SAP ACTVT 03) when JWT ACL is active."""
    require_acl(claims, report=report_name, activity="read")
    # Opening the reports workspace itself also needs screen read when ACL is set.
    require_acl(claims, screen="/reports", activity="read")


def _enforce_report_company_filters(
    session: Session, claims: Claims, filters: dict[str, Any]
) -> dict[str, Any]:
    """Block cross-tenant company_id / company_ids on report exports and grids."""
    cid = filters.get("company_id")
    if cid:
        filters["company_id"] = enforce_company_scope(
            session,
            roles=claims.roles,
            user_id=str(claims.subject),
            company_id=str(cid),
        )
    multi = filters.get("company_ids") or []
    if multi:
        filters["company_ids"] = [
            enforce_company_scope(
                session,
                roles=claims.roles,
                user_id=str(claims.subject),
                company_id=str(item),
            )
            for item in multi
        ]
    return filters

_BI_GROUPS = ("employee", "month", "department", "voucher", "pay_group")

# Grouped/summary commission reports close with a grand-total row in exports.
_TOTALS_ROW_REPORTS = frozenset({"commission-summary", "commission-bi"})

# Commission reports carry a KPI header band (total/employees/entries/vouchers).
_COMMISSION_REPORTS = frozenset({"commission-details", "commission-summary", "commission-bi"})

_MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"


def _view_rows(
    session: Session,
    report_name: str,
    filters: dict[str, Any],
    layout: ViewLayout | None,
    group_col: int | None,
    hide_zero: bool,
) -> tuple[list[str], list[tuple[Any, ...]], list[str] | None]:
    """Collect rows and shape them like the on-screen report view (Focus layouts)."""
    if layout == "calendar":
        if report_name in CALENDAR_REPORTS:
            tt = collect_tt_report(
                session,
                report_name,
                **{k: filters.get(k) for k in ("date_from", "date_to", "company_id", "department", "period", "as_of_date")},
                departments=filters.get("departments"),
                emp_departments=filters.get("emp_departments"),
            )
            if tt.calendar is not None:
                cal_cols, cal_rows = calendar_table(tt.calendar)
                return cal_cols, cal_rows, None
        layout = "standard"
    columns, rows = collect_report_rows(session, report_name, **filters)
    if layout is None:
        if report_name in _TOTALS_ROW_REPORTS:
            rows = with_totals_row(columns, rows)
        return list(columns), list(rows), None
    cols, shaped, kinds = apply_report_view(
        columns,
        rows,
        layout=layout,
        group_col=group_col,
        hide_zero=hide_zero,
        with_total=report_name not in SELF_TOTALLED,
    )
    return cols, shaped, list(kinds)


def _view_echo(columns: list[str], layout: str, group_col: int | None, hide_zero: bool) -> str:
    parts = [f"Layout: {layout.title()}"]
    if layout != "standard" and group_col is not None and layout == "grouped" and group_col < len(columns):
        parts.append(f"Grouped by {columns[group_col]}")
    if layout == "summary" and columns:
        parts.append(f"Summarised by {columns[0]}")
    if layout == "share" and columns:
        parts.append(f"Each {columns[0]} as a share of the total")
    if layout == "ranked":
        parts.append("Highest amount first, with its share of the total")
    if hide_zero:
        parts.append("Zero rows hidden")
    return ", ".join(parts)


def _csv_list(value: str | None, *, label: str, max_item: int = 120) -> list[str]:
    """Split a comma-separated multi-select param into a clean value list."""
    if not value:
        return []
    items = [part.strip() for part in value.split(",") if part.strip()]
    if len(items) > MAX_MULTI_VALUES:
        raise DomainError(
            "bad_request", f"Too many {label} values (max {MAX_MULTI_VALUES})."
        )
    if any(len(item) > max_item for item in items):
        raise DomainError("bad_request", f"A {label} value exceeds {max_item} characters.")
    return list(dict.fromkeys(items))


def _csv_uuids(value: str | None) -> list[str]:
    """Parse comma-separated employee ids; malformed ids are a client error."""
    ids = _csv_list(value, label="employee_ids", max_item=36)
    for item in ids:
        try:
            UUID(item)
        except ValueError:
            raise DomainError(
                "bad_request", f"employee_ids holds an invalid id: {item!r}."
            ) from None
    return ids


def _report_filters(
    year: int | None,
    as_of_date: date | None,
    company_id: CompanyId | None,
    department: str | None,
    date_from: date | None = None,
    date_to: date | None = None,
    period: str | None = None,
    month_from: str | None = None,
    month_to: str | None = None,
    status: str | None = None,
    employee_id: UUID | None = None,
    designation: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    voucher_no: str | None = None,
    currency: str | None = None,
    group_by: str | None = None,
    pay_group: str | None = None,
    month: str | None = None,
    employee_ids: str | None = None,
    departments: str | None = None,
    emp_departments: str | None = None,
    pay_groups: str | None = None,
    statuses: str | None = None,
    currencies: str | None = None,
    sub_sections: str | None = None,
    company_ids: str | None = None,
    bahraini: str | None = None,
    leave_statuses: str | None = None,
    one_way_purposes: str | None = None,
) -> dict[str, Any]:
    # Quick month slicer pins both range ends (Power BI single-slicer pattern).
    if month:
        month_from = month
        month_to = month
    return {
        "year": year,
        "as_of_date": as_of_date,
        "company_id": str(company_id) if company_id else None,
        "department": department,
        "date_from": date_from,
        "date_to": date_to,
        "period": period,
        "month": month,
        "month_from": month_from,
        "month_to": month_to,
        "status": status,
        "employee_id": str(employee_id) if employee_id else None,
        "designation": designation,
        "amount_min": amount_min,
        "amount_max": amount_max,
        "voucher_no": voucher_no,
        "currency": currency,
        "group_by": group_by if group_by in _BI_GROUPS else None,
        "pay_group": pay_group,
        # Multi-select dimensions (OR within, AND across) — comma lists.
        "employee_ids": _csv_uuids(employee_ids),
        "departments": _csv_list(departments, label="departments"),
        "emp_departments": _csv_list(emp_departments, label="emp_departments", max_item=100),
        "pay_groups": _csv_list(pay_groups, label="pay_groups", max_item=100),
        "statuses": [s.lower() for s in _csv_list(statuses, label="statuses", max_item=20)],
        "leave_statuses": _csv_list(leave_statuses, label="leave_statuses", max_item=20),
        "one_way_purposes": _csv_list(
            one_way_purposes, label="one_way_purposes", max_item=40
        ),
        "currencies": [
            c.upper() for c in _csv_list(currencies, label="currencies", max_item=3)
        ],
        "sub_sections": _csv_list(sub_sections, label="sub_sections", max_item=100),
        "company_ids": _csv_list(company_ids, label="company_ids", max_item=36),
        "bahraini": bahraini,
    }


def _commission_kpi(session: Session, report_name: str, filters: dict[str, Any]) -> dict[str, Any]:
    """KPI header values scoped to the exact filter set the report applies."""
    keys = [
        "company_id",
        "department",
        "month_from",
        "month_to",
        "status",
        # Multi-select dimensions apply to every commission report KPI band.
        "employee_ids",
        "departments",
        "emp_departments",
        "pay_groups",
        "statuses",
        "currencies",
    ]
    if report_name == "commission-bi":
        keys += [
            "designation",
            "employee_id",
            "amount_min",
            "amount_max",
            "voucher_no",
            "currency",
            "pay_group",
        ]
    return collect_commission_kpi(session, **{k: filters[k] for k in keys})


def _echo_multi(filters: dict[str, Any], list_key: str, single_key: str) -> list[str]:
    """Merged echo values for one dimension (multi list + legacy single)."""
    values = [str(v) for v in (filters.get(list_key) or [])]
    single = filters.get(single_key)
    if single:
        values.append(str(single))
    return list(dict.fromkeys(values))


def _filter_echo(filters: dict[str, Any]) -> str:
    """Compact human echo of active filters for the PDF subtitle band."""
    parts: list[str] = []
    if filters.get("year"):
        parts.append(f"Year: {filters['year']}")
    if filters.get("as_of_date"):
        parts.append(f"As of: {filters['as_of_date']}")
    if filters.get("period"):
        parts.append(f"Period: {filters['period']}")
    if filters.get("date_from") or filters.get("date_to"):
        parts.append(f"Dates: {filters.get('date_from') or '…'} → {filters.get('date_to') or '…'}")
    if filters.get("month"):
        parts.append(f"Month: {filters['month']}")
    else:
        if filters.get("month_from"):
            parts.append(f"From: {filters['month_from']}")
        if filters.get("month_to"):
            parts.append(f"To: {filters['month_to']}")
    if filters.get("group_by"):
        parts.append(f"Group: {filters['group_by']}")
    for values, label in (
        (_echo_multi(filters, "statuses", "status"), "Status"),
        (_echo_multi(filters, "leave_statuses", "leave_status"), "Leave status"),
        (_echo_multi(filters, "one_way_purposes", "one_way_purpose"), "One-way purpose"),
        (_echo_multi(filters, "departments", "department"), "Dept"),
        (_echo_multi(filters, "emp_departments", "emp_department"), "Emp. dept"),
        (_echo_multi(filters, "sub_sections", "sub_section"), "Sub section"),
        (_echo_multi(filters, "company_ids", "company_id"), "Company"),
        (_echo_multi(filters, "pay_groups", "pay_group"), "Pay group"),
        (_echo_multi(filters, "currencies", "currency"), "Currency"),
    ):
        if values:
            parts.append(f"{label}: {', '.join(values)}")
    if filters.get("designation"):
        parts.append(f"Designation: {filters['designation']}")
    if filters.get("voucher_no"):
        parts.append(f"Voucher: {filters['voucher_no']}")
    if filters.get("amount_min") is not None:
        parts.append(f"Min: {filters['amount_min']}")
    if filters.get("amount_max") is not None:
        parts.append(f"Max: {filters['amount_max']}")
    employee_ids = filters.get("employee_ids") or []
    if len(employee_ids) > 1:
        parts.append(f"Employees: {len(employee_ids)} selected")
    elif employee_ids or filters.get("employee_id"):
        parts.append("Employee filter")
    return " · ".join(parts)


def create_reports_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
) -> APIRouter:
    """Wire report endpoints using the app-scoped auth and DB dependencies."""
    router = APIRouter(tags=["reports"])
    report_auth = authorized(*ReportRoles)

    @router.get("/v1/reports/detail/{report_name}")
    def report_detail(
        report_name: ReportName,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(report_auth)],
        year: int | None = Query(default=None, ge=2000, le=2100),
        as_of_date: date | None = Query(default=None),
        company_id: CompanyId | None = Query(default=None),
        department: str | None = Query(default=None, max_length=120),
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        period: str | None = Query(
            default=None,
            description="today|yesterday|this_week|last_week|this_month|last_month|custom",
        ),
        month_from: str | None = Query(default=None, pattern=_MONTH_RE),
        month_to: str | None = Query(default=None, pattern=_MONTH_RE),
        month: str | None = Query(
            default=None, pattern=_MONTH_RE,
            description="Quick month slicer (YYYY-MM) — pins month_from and month_to.",
        ),
        status: str | None = Query(default=None, max_length=20),
        employee_id: UUID | None = Query(default=None),
        designation: str | None = Query(default=None, max_length=120),
        amount_min: Decimal | None = Query(default=None, ge=0),
        amount_max: Decimal | None = Query(default=None, ge=0),
        voucher_no: str | None = Query(default=None, max_length=40),
        currency: str | None = Query(default=None, min_length=3, max_length=3),
        group_by: str | None = Query(default=None, max_length=20),
        pay_group: str | None = Query(default=None, max_length=100),
        employee_ids: str | None = Query(
            default=None, description="Comma list of employee UUIDs (OR within dimension).",
        ),
        departments: str | None = Query(default=None, description="Comma list of departments."),
        emp_departments: str | None = Query(
            default=None, description="Comma list of Emp. Departments (transfer-unit master)."
        ),
        pay_groups: str | None = Query(default=None, description="Comma list of pay groups."),
        statuses: str | None = Query(default=None, description="Comma list of statuses."),
        leave_statuses: str | None = Query(
            default=None,
            description="Comma list of leave statuses (on_leave, overdue, due_back, …).",
        ),
        currencies: str | None = Query(default=None, description="Comma list of ISO currencies."),
        sub_sections: str | None = Query(
            default=None, description="Comma list of employee sub sections."
        ),
        company_ids: str | None = Query(
            default=None, description="Comma list of company ids (OR within dimension).",
        ),
        one_way_purposes: str | None = Query(
            default=None,
            description="Comma list of one-way purposes (cancellation, return_booked_later).",
        ),
        bahraini: str | None = Query(
            default=None,
            description="Nationality scope: only | exclude (omit = all).",
        ),
    ) -> dict[str, Any]:
        _require_report_read(claims, report_name)
        filters = _enforce_report_company_filters(
            session,
            claims,
            _report_filters(
                year, as_of_date, company_id, department, date_from, date_to, period,
                month_from, month_to, status, employee_id, designation, amount_min,
                amount_max, voucher_no, currency, group_by, pay_group=pay_group, month=month,
                employee_ids=employee_ids, departments=departments, emp_departments=emp_departments,
                pay_groups=pay_groups,
                statuses=statuses, currencies=currencies,
                sub_sections=sub_sections, company_ids=company_ids,
                bahraini=bahraini, leave_statuses=leave_statuses,
                one_way_purposes=one_way_purposes,
            ),
        )
        insights: list[dict[str, Any]] = []
        calendar: dict[str, Any] | None = None
        if report_name in INSIGHT_REPORTS:
            result = collect_insight_report(
                session,
                report_name,
                **{k: filters[k] for k in ("date_from", "date_to", "as_of_date", "employee_ids", "pay_groups")},
                departments=_echo_multi(filters, "departments", "department"),
                statuses=_echo_multi(filters, "statuses", "status"),
            )
            columns, rows, insights = result.columns, result.rows, result.insights
        elif report_name in TT_REPORT_KINDS:
            tt = collect_tt_report(
                session,
                report_name,
                **{k: filters.get(k) for k in ("date_from", "date_to", "company_id", "department", "period", "as_of_date")},
                departments=filters.get("departments"),
                emp_departments=filters.get("emp_departments"),
            )
            columns, rows, insights, calendar = tt.columns, tt.rows, tt.insights, tt.calendar
        else:
            columns, rows = collect_report_rows(session, report_name, **filters)
        kpi = _commission_kpi(session, report_name, filters) if report_name in _COMMISSION_REPORTS else None
        return {
            "report": report_name,
            "columns": columns,
            "rows": [list(row) for row in rows],
            "count": len(rows),
            "kpi": kpi,
            "insights": insights,
            "calendar": calendar,
            "filters": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in filters.items()},
            "generated_at": datetime.now(UTC),
        }

    @router.get("/v1/reports/export/{report_name}.pdf")
    def report_pdf(
        report_name: ReportName,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(report_auth)],
        year: int | None = Query(default=None, ge=2000, le=2100),
        as_of_date: date | None = Query(default=None),
        company_id: CompanyId | None = Query(default=None),
        department: str | None = Query(default=None, max_length=120),
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        period: str | None = Query(default=None),
        month_from: str | None = Query(default=None, pattern=_MONTH_RE),
        month_to: str | None = Query(default=None, pattern=_MONTH_RE),
        month: str | None = Query(default=None, pattern=_MONTH_RE),
        status: str | None = Query(default=None, max_length=20),
        employee_id: UUID | None = Query(default=None),
        designation: str | None = Query(default=None, max_length=120),
        amount_min: Decimal | None = Query(default=None, ge=0),
        amount_max: Decimal | None = Query(default=None, ge=0),
        voucher_no: str | None = Query(default=None, max_length=40),
        currency: str | None = Query(default=None, min_length=3, max_length=3),
        group_by: str | None = Query(default=None, max_length=20),
        pay_group: str | None = Query(default=None, max_length=100),
        employee_ids: str | None = Query(
            default=None, description="Comma list of employee UUIDs (OR within dimension).",
        ),
        departments: str | None = Query(default=None, description="Comma list of departments."),
        emp_departments: str | None = Query(
            default=None, description="Comma list of Emp. Departments (transfer-unit master)."
        ),
        pay_groups: str | None = Query(default=None, description="Comma list of pay groups."),
        statuses: str | None = Query(default=None, description="Comma list of statuses."),
        leave_statuses: str | None = Query(
            default=None,
            description="Comma list of leave statuses (on_leave, overdue, due_back, …).",
        ),
        currencies: str | None = Query(default=None, description="Comma list of ISO currencies."),
        sub_sections: str | None = Query(
            default=None, description="Comma list of employee sub sections."
        ),
        company_ids: str | None = Query(
            default=None, description="Comma list of company ids (OR within dimension).",
        ),
        one_way_purposes: str | None = Query(
            default=None,
            description="Comma list of one-way purposes (cancellation, return_booked_later).",
        ),
        bahraini: str | None = Query(
            default=None,
            description="Nationality scope: only | exclude (omit = all).",
        ),
        view_layout: ViewLayout | None = Query(default=None),
        view_group: int | None = Query(default=None, ge=0, le=99),
        hide_zero: bool = Query(default=False),
    ) -> Response:
        _require_report_read(claims, report_name)
        filters = _enforce_report_company_filters(
            session,
            claims,
            _report_filters(
                year, as_of_date, company_id, department, date_from, date_to, period,
                month_from, month_to, status, employee_id, designation, amount_min,
                amount_max, voucher_no, currency, group_by, pay_group=pay_group, month=month,
                employee_ids=employee_ids, departments=departments, emp_departments=emp_departments,
                pay_groups=pay_groups,
                statuses=statuses, currencies=currencies,
                sub_sections=sub_sections, company_ids=company_ids,
                bahraini=bahraini, leave_statuses=leave_statuses,
                one_way_purposes=one_way_purposes,
            ),
        )
        columns, rows, kinds = _view_rows(
            session, report_name, filters, view_layout, view_group, hide_zero
        )
        title = tt_report_title(report_name)
        # Every report echoes its active filters on the PDF subtitle band.
        subtitle = _filter_echo(filters)
        if view_layout:
            subtitle = " | ".join(
                part for part in (subtitle, _view_echo(columns, view_layout, view_group, hide_zero)) if part
            )
        pdf = build_pdf_report(title, columns, rows, subtitle=subtitle or None, row_kinds=kinds)
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{report_name}.pdf"'},
        )

    @router.get("/v1/reports/export/{report_name}.xlsx")
    def report_xlsx(
        report_name: ReportName,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(report_auth)],
        year: int | None = Query(default=None, ge=2000, le=2100),
        as_of_date: date | None = Query(default=None),
        company_id: CompanyId | None = Query(default=None),
        department: str | None = Query(default=None, max_length=120),
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        period: str | None = Query(default=None),
        month_from: str | None = Query(default=None, pattern=_MONTH_RE),
        month_to: str | None = Query(default=None, pattern=_MONTH_RE),
        month: str | None = Query(default=None, pattern=_MONTH_RE),
        status: str | None = Query(default=None, max_length=20),
        employee_id: UUID | None = Query(default=None),
        designation: str | None = Query(default=None, max_length=120),
        amount_min: Decimal | None = Query(default=None, ge=0),
        amount_max: Decimal | None = Query(default=None, ge=0),
        voucher_no: str | None = Query(default=None, max_length=40),
        currency: str | None = Query(default=None, min_length=3, max_length=3),
        group_by: str | None = Query(default=None, max_length=20),
        pay_group: str | None = Query(default=None, max_length=100),
        employee_ids: str | None = Query(
            default=None, description="Comma list of employee UUIDs (OR within dimension).",
        ),
        departments: str | None = Query(default=None, description="Comma list of departments."),
        emp_departments: str | None = Query(
            default=None, description="Comma list of Emp. Departments (transfer-unit master)."
        ),
        pay_groups: str | None = Query(default=None, description="Comma list of pay groups."),
        statuses: str | None = Query(default=None, description="Comma list of statuses."),
        leave_statuses: str | None = Query(
            default=None,
            description="Comma list of leave statuses (on_leave, overdue, due_back, …).",
        ),
        currencies: str | None = Query(default=None, description="Comma list of ISO currencies."),
        sub_sections: str | None = Query(
            default=None, description="Comma list of employee sub sections."
        ),
        company_ids: str | None = Query(
            default=None, description="Comma list of company ids (OR within dimension).",
        ),
        one_way_purposes: str | None = Query(
            default=None,
            description="Comma list of one-way purposes (cancellation, return_booked_later).",
        ),
        bahraini: str | None = Query(
            default=None,
            description="Nationality scope: only | exclude (omit = all).",
        ),
        view_layout: ViewLayout | None = Query(default=None),
        view_group: int | None = Query(default=None, ge=0, le=99),
        hide_zero: bool = Query(default=False),
    ) -> Response:
        _require_report_read(claims, report_name)
        filters = _enforce_report_company_filters(
            session,
            claims,
            _report_filters(
                year, as_of_date, company_id, department, date_from, date_to, period,
                month_from, month_to, status, employee_id, designation, amount_min,
                amount_max, voucher_no, currency, group_by, pay_group=pay_group, month=month,
                employee_ids=employee_ids, departments=departments, emp_departments=emp_departments,
                pay_groups=pay_groups,
                statuses=statuses, currencies=currencies,
                sub_sections=sub_sections, company_ids=company_ids,
                bahraini=bahraini, leave_statuses=leave_statuses,
                one_way_purposes=one_way_purposes,
            ),
        )
        columns, rows, kinds = _view_rows(
            session, report_name, filters, view_layout, view_group, hide_zero
        )
        records = [dict(zip(columns, row, strict=True)) for row in rows]
        workbook = export_workbook(tt_report_title(report_name), columns, records, row_kinds=kinds)
        return Response(
            workbook,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{report_name}.xlsx"'},
        )

    @router.get("/v1/reports/data/{report_name}")
    def report_data(
        report_name: ReportName,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(report_auth)],
        year: int | None = Query(default=None, ge=2000, le=2100),
        as_of_date: date | None = Query(default=None),
        company_id: CompanyId | None = Query(default=None),
        department: str | None = Query(default=None, max_length=120),
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        period: str | None = Query(default=None),
        month_from: str | None = Query(default=None, pattern=_MONTH_RE),
        month_to: str | None = Query(default=None, pattern=_MONTH_RE),
        month: str | None = Query(default=None, pattern=_MONTH_RE),
        status: str | None = Query(default=None, max_length=20),
        employee_id: UUID | None = Query(default=None),
        designation: str | None = Query(default=None, max_length=120),
        amount_min: Decimal | None = Query(default=None, ge=0),
        amount_max: Decimal | None = Query(default=None, ge=0),
        voucher_no: str | None = Query(default=None, max_length=40),
        currency: str | None = Query(default=None, min_length=3, max_length=3),
        group_by: str | None = Query(default=None, max_length=20),
        pay_group: str | None = Query(default=None, max_length=100),
        employee_ids: str | None = Query(
            default=None, description="Comma list of employee UUIDs (OR within dimension).",
        ),
        departments: str | None = Query(default=None, description="Comma list of departments."),
        emp_departments: str | None = Query(
            default=None, description="Comma list of Emp. Departments (transfer-unit master)."
        ),
        pay_groups: str | None = Query(default=None, description="Comma list of pay groups."),
        statuses: str | None = Query(default=None, description="Comma list of statuses."),
        leave_statuses: str | None = Query(
            default=None,
            description="Comma list of leave statuses (on_leave, overdue, due_back, …).",
        ),
        currencies: str | None = Query(default=None, description="Comma list of ISO currencies."),
        sub_sections: str | None = Query(
            default=None, description="Comma list of employee sub sections."
        ),
        company_ids: str | None = Query(
            default=None, description="Comma list of company ids (OR within dimension).",
        ),
        one_way_purposes: str | None = Query(
            default=None,
            description="Comma list of one-way purposes (cancellation, return_booked_later).",
        ),
        bahraini: str | None = Query(
            default=None,
            description="Nationality scope: only | exclude (omit = all).",
        ),
    ) -> dict[str, Any]:
        _require_report_read(claims, report_name)
        filters = _enforce_report_company_filters(
            session,
            claims,
            _report_filters(
                year, as_of_date, company_id, department, date_from, date_to, period,
                month_from, month_to, status, employee_id, designation, amount_min,
                amount_max, voucher_no, currency, group_by, pay_group=pay_group, month=month,
                employee_ids=employee_ids, departments=departments, emp_departments=emp_departments,
                pay_groups=pay_groups,
                statuses=statuses, currencies=currencies,
                sub_sections=sub_sections, company_ids=company_ids,
                bahraini=bahraini, leave_statuses=leave_statuses,
                one_way_purposes=one_way_purposes,
            ),
        )
        report_value = report_aggregate_value(session, report_name, **filters)
        return {
            "report": report_name,
            "value": report_value or 0,
            "filters": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in filters.items()},
            "generated_at": datetime.now(UTC),
        }

    @router.get("/v1/reports/filters/{report_name}")
    def report_filters_meta(
        report_name: ReportName,
        claims: Annotated[Claims, Depends(report_auth)],
    ) -> dict[str, Any]:
        """Declared filter dimensions for a report — drives the UI filter bar.

        The UI renders exactly these controls; the API still accepts every
        filter param on every report and ignores undeclared ones safely.
        """
        _require_report_read(claims, report_name)
        return {
            "report": report_name,
            "filters": list(report_filter_spec(report_name)),
            "deprecated": report_name in DEPRECATED_REPORTS,
            "generated_at": datetime.now(UTC),
        }

    @router.get("/v1/reports/excess.pdf")
    def excess_report(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(report_auth)],
    ) -> Response:
        _require_report_read(claims, "excess-recovery")
        columns, rows = collect_report_rows(session, "excess-recovery")
        pdf = build_pdf_report("Airfare Excess Recovery Report", columns, rows)
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="airfare-excess-report.pdf"'},
        )

    return router
