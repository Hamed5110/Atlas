# ruff: noqa: ANN401, D102, D103 - spreadsheet cells are untyped; exporters/planners are registry entries
"""Excel import / export for every list screen.

Pattern (Odoo import-compatible export, Zoho People / greytHR importers):

* the export and the template share one column layout, so an exported file can be edited
  and imported straight back;
* rows are matched on a natural key (code, date…) — insert, update or leave unchanged;
* ``preview`` runs the whole import inside a savepoint and rolls it back ("Test" in Odoo),
  so database rules are checked without changing data;
* ``commit`` is all-or-nothing: any failing row rolls the whole file back;
* every write goes through the same API handler the screen uses, so business rules live in
  one place; the request-scoped session and ORM audit events record each change.
"""

import inspect
import re
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Body,
    Depends,
    FastAPI,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.routing import APIRoute
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.application.system_knowledge import iter_api_routes
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import AuditRow, EmployeeRow
from airfare_management.infrastructure.schema import (
    CompanyRow,
    EntitlementRateRow,
    LoanPaymentRow,
    LoanRow,
    LookupRow,
)

Kind = Literal["text", "int", "decimal", "date", "time", "bool", "list"]
Action = Literal["INSERT", "UPDATE", "UNCHANGED"]
Mode = Literal["upsert", "insert_only", "update_only"]

MAX_ROWS = 5000
MAX_FILE_BYTES = 10 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STAFF = ("admin", "hr", "finance", "manager", "auditor")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


class RowError(ValueError):
    """A row-level problem shown next to the row in the preview."""


@dataclass(frozen=True)
class Column:
    """One spreadsheet column; ``name`` is the stable header used by export and import."""

    name: str
    label: str
    kind: Kind = "text"
    required: bool = False
    help: str = ""
    example: Any = ""
    choices: tuple[str, ...] = ()


@dataclass
class Step:
    """One in-process call to an existing API route."""

    method: str
    path: str
    params: dict[str, Any] = field(default_factory=dict)
    body: dict[str, Any] | None = None
    if_match: int | None = None


@dataclass
class Plan:
    """What a row will do."""

    action: Action
    steps: list[Step] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)


@dataclass
class Context:
    """Per-request state handed to dataset callbacks."""

    session: Session
    claims: Claims
    invoke: Callable[[Step], Any]
    company_id: str | None = None


@dataclass(frozen=True)
class Dataset:
    """A screen's data as a spreadsheet."""

    key: str
    label: str
    screen: str
    export_roles: tuple[str, ...]
    exporter: Callable[[Context], list[dict[str, Any]]]
    columns: tuple[Column, ...] = ()
    key_columns: tuple[str, ...] = ()
    import_roles: tuple[str, ...] = ()
    planner: Callable[[Context, dict[str, Any]], Plan] | None = None
    note: str = ""

    @property
    def importable(self) -> bool:
        return self.planner is not None and bool(self.import_roles)


# ---------------------------------------------------------------------------- values


def _norm(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y", "%d.%m.%Y", "%Y/%m/%d")


def coerce(column: Column, value: Any) -> Any:
    """Turn a spreadsheet / JSON cell into the column's Python type; blank → None."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    kind = column.kind
    if kind == "text":
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, datetime | date):
            value = value.isoformat()[:10]
        text = str(value).strip()
        if column.choices:
            match = next((c for c in column.choices if c.lower() == text.lower()), None)
            if match is None:
                raise RowError(f"{column.label} must be one of: {', '.join(column.choices)}.")
            return match
        return text
    if kind == "int":
        try:
            number = Decimal(str(value).replace(",", "").strip())
        except InvalidOperation as exc:
            raise RowError(f"{column.label} must be a whole number.") from exc
        if number != number.to_integral_value():
            raise RowError(f"{column.label} must be a whole number.")
        return int(number)
    if kind == "decimal":
        try:
            return Decimal(str(value).replace(",", "").strip())
        except InvalidOperation as exc:
            raise RowError(f"{column.label} must be a number.") from exc
    if kind == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value).strip()[:11].strip()
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        raise RowError(f"{column.label} must be a date (YYYY-MM-DD or DD-MMM-YYYY).")
    if kind == "time":
        if isinstance(value, datetime):
            value = value.time()
        if isinstance(value, time):
            return f"{value.hour:02d}:{value.minute:02d}"
        if isinstance(value, float | int) and 0 <= float(value) < 1:
            minutes = round(float(value) * 24 * 60)
            return f"{minutes // 60:02d}:{minutes % 60:02d}"
        match = re.fullmatch(r"(\d{1,2})[:.](\d{2})(?::\d{2})?", str(value).strip())
        if not match or int(match[1]) > 23 or int(match[2]) > 59:
            raise RowError(f"{column.label} must be a time (HH:MM).")
        return f"{int(match[1]):02d}:{match[2]}"
    if kind == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"1", "1.0", "yes", "y", "true", "t", "active"}:
            return True
        if text in {"0", "0.0", "no", "n", "false", "f", "inactive"}:
            return False
        raise RowError(f"{column.label} must be Yes or No.")
    items = value if isinstance(value, list) else re.split(r"[,;/\s]+", str(value))
    cleaned = [str(item).strip().upper() for item in items if str(item).strip()]
    if column.choices:
        bad = [item for item in cleaned if item not in column.choices]
        if bad:
            raise RowError(f"{column.label}: unknown value {', '.join(bad)}.")
    return cleaned


def display(value: Any) -> Any:
    """Spreadsheet-friendly cell value."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, list | tuple | set):
        return ", ".join(str(item) for item in value)
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, dict):
        return ", ".join(f"{k}: {v}" for k, v in value.items())
    return value


def to_json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date | datetime):
        return value.isoformat()
    return value


# ---------------------------------------------------------------------------- workbooks


def _put(sheet: Any, row: int, col: int, value: Any) -> None:
    cell = sheet.cell(row=row, column=col, value=display(value))
    if isinstance(cell.value, str) and cell.value.startswith(_FORMULA_START):
        cell.data_type = "s"


def build_workbook(
    dataset: Dataset,
    columns: Sequence[Column],
    rows: Iterable[Mapping[str, Any]],
    *,
    extra: Sequence[str] = (),
) -> bytes:
    """Data sheet (+ instructions) — header names are the stable import keys."""
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Data"
    headers = [c.name for c in columns] + list(extra)
    for index, name in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=index, value=name)
        required = index <= len(columns) and columns[index - 1].required
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="C00000" if required else "1F4E78")
        cell.alignment = Alignment(horizontal="center")
        sheet.column_dimensions[get_column_letter(index)].width = max(14, min(40, len(name) + 6))
    count = 0
    for offset, row in enumerate(rows, start=2):
        count += 1
        for index, name in enumerate(headers, start=1):
            _put(sheet, offset, index, row.get(name))
    sheet.freeze_panes = "A2"
    for index, column in enumerate(columns, start=1):
        if column.choices and column.kind != "list":
            validation = DataValidation(
                type="list", formula1=f'"{",".join(column.choices)}"', allow_blank=True
            )
            sheet.add_data_validation(validation)
            letter = get_column_letter(index)
            validation.add(f"{letter}2:{letter}{max(count + 1, 500)}")
    guide = workbook.create_sheet("Instructions")
    guide.append([dataset.label])
    guide["A1"].font = Font(bold=True, size=13)
    guide.append(
        [
            "Keep the header row unchanged. Red headers are required. "
            + (
                f"Rows are matched on: {', '.join(dataset.key_columns)}."
                if dataset.key_columns
                else "This sheet is export-only."
            )
        ]
    )
    guide.append([])
    guide.append(["Column", "Label", "Required", "Format", "Allowed values / notes"])
    for cell in guide[4]:
        cell.font = Font(bold=True)
    formats = {
        "text": "Text",
        "int": "Whole number",
        "decimal": "Number",
        "date": "Date YYYY-MM-DD or DD-MMM-YYYY",
        "time": "Time HH:MM (24h)",
        "bool": "Yes / No",
        "list": "Comma separated",
    }
    for column in columns:
        guide.append(
            [
                column.name,
                column.label,
                "Yes" if column.required else "",
                formats[column.kind],
                ", ".join(column.choices) or column.help,
            ]
        )
    for letter, width in zip("ABCDE", (26, 28, 10, 30, 60), strict=True):
        guide.column_dimensions[letter].width = width
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def parse_workbook(dataset: Dataset, data: bytes) -> list[dict[str, Any]]:
    """Read the Data sheet; headers match by column name or label, case and spaces ignored."""
    if len(data) > MAX_FILE_BYTES:
        raise DomainError("file_too_large", "The workbook is larger than 10 MB.")
    try:
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise DomainError("invalid_workbook", "Upload an Excel .xlsx file.") from exc
    sheet = next(
        (ws for ws in workbook.worksheets if ws.title.lower() not in {"instructions", "help"}),
        None,
    )
    if sheet is None:
        raise DomainError("invalid_workbook", "The workbook has no data sheet.")
    lookup: dict[str, Column] = {}
    for column in dataset.columns:
        lookup[_norm(column.name)] = column
        lookup[_norm(column.label)] = column
    rows = sheet.iter_rows(values_only=True)
    header_map: dict[int, Column] = {}
    header_row = 0
    for index, values in enumerate(rows, start=1):
        candidate = {pos: lookup[_norm(v)] for pos, v in enumerate(values) if _norm(v) in lookup}
        if len(candidate) >= max(1, min(2, len(dataset.columns))):
            header_map, header_row = candidate, index
            break
        if index >= 10:
            break
    if not header_map:
        raise DomainError(
            "invalid_workbook",
            "Header row not found. Download the template and keep its first row.",
        )
    missing = [c.name for c in dataset.columns if c.required and c not in header_map.values()]
    if missing:
        raise DomainError("invalid_workbook", f"Required column(s) missing: {', '.join(missing)}.")
    records: list[dict[str, Any]] = []
    for offset, values in enumerate(rows, start=header_row + 1):
        if not any(v not in (None, "") and str(v).strip() for v in values):
            continue
        record: dict[str, Any] = {"_row": offset}
        for pos, column in header_map.items():
            record[column.name] = values[pos] if pos < len(values) else None
        records.append(record)
        if len(records) > MAX_ROWS:
            raise DomainError("too_many_rows", f"Import at most {MAX_ROWS} rows per file.")
    workbook.close()
    return records


# ---------------------------------------------------------------------------- invoke


def _allowed(sub: Any, claims: Claims) -> bool:
    """Run the route's own role check so imports can never exceed the user's rights."""
    try:
        sub.call(claims=claims)
    except DomainError:
        return False
    except Exception:  # noqa: BLE001
        return False
    return True


def route_table(routes: Iterable[Any]) -> dict[tuple[str, str], APIRoute]:
    """(method, full path) → route, including routes inside included routers."""
    table: dict[tuple[str, str], APIRoute] = {}
    for path, route in iter_api_routes(routes):
        for method in route.methods:
            table.setdefault((method, path), route)
    return table


def make_invoker(
    app: FastAPI,
    database: Callable[..., Generator[Session, None, None]],
    authenticated: Callable[..., Claims],
    session: Session,
    claims: Claims,
) -> Callable[[Step], Any]:
    """Call an existing route handler in-process with this request's session and identity."""
    routes = route_table(app.routes)

    def invoke(step: Step) -> Any:
        route = routes.get((step.method, step.path))
        if route is None:
            raise RuntimeError(f"No route {step.method} {step.path}")
        if inspect.iscoroutinefunction(route.endpoint):
            raise RuntimeError(f"{step.path} is async; not callable in-process.")
        dependant = route.dependant
        kwargs: dict[str, Any] = {}
        for param in dependant.path_params:
            kwargs[param.name] = step.params[param.name]
        for param in dependant.query_params:
            if param.name not in step.params:
                kwargs[param.name] = param.get_default()
                continue
            value, errors = param.validate(step.params[param.name], {}, loc=("query",))
            if errors:
                raise RowError(f"{param.name}: {errors[0].get('msg')}")
            kwargs[param.name] = value
        for param in dependant.header_params:
            if param.alias.lower() == "if-match":
                kwargs[param.name] = step.if_match
            else:
                kwargs[param.name] = param.get_default()
        for param in dependant.body_params:
            value, errors = param.validate(step.body or {}, {}, loc=("body",))
            if errors:
                raise RowError(
                    "; ".join(
                        f"{'.'.join(str(p) for p in e.get('loc', ())[1:]) or 'row'}: {e.get('msg')}"
                        for e in errors
                    )
                )
            kwargs[param.name] = value
        for sub in dependant.dependencies:
            if sub.name is None:
                continue
            if sub.call is database:
                kwargs[sub.name] = session
            elif sub.call is authenticated or getattr(sub.call, "__name__", "") == "dependency":
                if sub.call is not authenticated and not _allowed(sub, claims):
                    raise DomainError("forbidden", "Your role cannot change this data.")
                kwargs[sub.name] = claims
            else:
                raise RuntimeError(f"{step.path}: unsupported dependency {sub.call!r}")
        return route.endpoint(**kwargs)

    return invoke


# ---------------------------------------------------------------------------- helpers


def resolve_company(session: Session, value: Any) -> str:
    """Company id or code; blank means the only company."""
    text = str(value or "").strip()
    companies = list(session.scalars(select(CompanyRow).where(CompanyRow.deleted_at.is_(None))))
    if not text:
        if len(companies) == 1:
            return str(companies[0].id)
        raise RowError("Company is required when more than one company exists.")
    for company in companies:
        if str(company.id) == text or (company.code or "").lower() == text.lower():
            return str(company.id)
    raise RowError(f"Unknown company {text}.")


def company_codes(session: Session) -> dict[str, str]:
    return {
        str(c.id): c.code or str(c.id)
        for c in session.scalars(select(CompanyRow).where(CompanyRow.deleted_at.is_(None)))
    }


def _diff(current: Mapping[str, Any], incoming: Mapping[str, Any]) -> list[str]:
    changed = []
    for key, value in incoming.items():
        old = current.get(key)
        if isinstance(value, Decimal) or isinstance(old, Decimal):
            try:
                same = Decimal(str(old)) == Decimal(str(value))
            except (InvalidOperation, TypeError):
                same = False
        elif isinstance(value, list):
            same = sorted(map(str, old or [])) == sorted(map(str, value))
        else:
            same = (old or None) == (value or None) if not isinstance(value, bool) else old == value
        if not same:
            changed.append(key)
    return changed


def _api_rows(ctx: Context, path: str, **params: Any) -> list[dict[str, Any]]:
    result = ctx.invoke(Step("GET", path, params))
    if isinstance(result, dict):
        for key in ("rows", "items", "data", "results", "events", "documents", "users"):
            if isinstance(result.get(key), list):
                return result[key]
        return [result]
    return list(result or [])


_HIDDEN = {"version", "password_hash", "password", "logo", "logo_data", "params", "definition"}


def auto_columns(rows: Sequence[Mapping[str, Any]]) -> tuple[Column, ...]:
    """Export-only layout taken from the API rows themselves (stays in sync with the screen)."""
    names: list[str] = []
    for row in rows[:50]:
        for key, value in row.items():
            if key in names or key in _HIDDEN or isinstance(value, dict):
                continue
            if isinstance(value, list) and value and isinstance(value[0], dict):
                continue
            names.append(key)
    return tuple(Column(n, n.replace("_", " ").capitalize()) for n in names)


# ---------------------------------------------------------------------------- datasets

LOOKUP_TYPES = (
    "designations",
    "nationalities",
    "pay_groups",
    "sub_sections",
    "departments",
    "emp_departments",
    "repair_centers",
)

LOOKUP_COLUMNS = (
    Column("lookup_type", "List", required=True, choices=LOOKUP_TYPES, example="departments"),
    Column("code", "Code", required=True, example="FIN"),
    Column("name", "Name", required=True, example="Finance"),
    Column("active", "Active", "bool", example=True),
)


def export_lookups(ctx: Context) -> list[dict[str, Any]]:
    return [
        {"lookup_type": r.lookup_type, "code": r.code, "name": r.name, "active": r.active}
        for r in ctx.session.scalars(
            select(LookupRow)
            .where(LookupRow.deleted_at.is_(None), LookupRow.lookup_type.in_(LOOKUP_TYPES))
            .order_by(LookupRow.lookup_type, LookupRow.code)
        )
    ]


def plan_lookup(ctx: Context, row: dict[str, Any]) -> Plan:
    body = {
        "code": row["code"],
        "name": row["name"],
        "active": row.get("active", True) is not False,
    }
    existing = ctx.session.scalar(
        select(LookupRow).where(
            LookupRow.lookup_type == row["lookup_type"],
            func.upper(LookupRow.code) == row["code"].upper(),
            LookupRow.deleted_at.is_(None),
        )
    )
    if existing is None:
        return Plan(
            "INSERT",
            [Step("POST", "/v1/lookups/{lookup_type}", {"lookup_type": row["lookup_type"]}, body)],
        )
    body["code"] = existing.code
    current = {"code": existing.code, "name": existing.name, "active": existing.active}
    changes = _diff(current, body)
    if not changes:
        return Plan("UNCHANGED")
    return Plan(
        "UPDATE",
        [
            Step(
                "PUT",
                "/v1/lookups/{lookup_type}/{lookup_id}",
                {"lookup_type": row["lookup_type"], "lookup_id": existing.id},
                body,
                existing.version,
            )
        ],
        changes,
    )


RATE_COLUMNS = (
    Column(
        "scope_type",
        "Applies to",
        required=True,
        choices=("global", "company", "pay_group", "employee"),
        example="global",
    ),
    Column(
        "scope_id", "Scope target", help="Blank for global; company / pay group / employee code."
    ),
    Column("amount", "Amount", "decimal", required=True, example=150),
    Column("effective_from", "Effective from", "date", required=True, example="2026-01-01"),
    Column("effective_to", "Effective to", "date"),
    Column("cap_amount", "Cap amount", "decimal"),
)


def export_rates(ctx: Context) -> list[dict[str, Any]]:
    return [
        {
            "scope_type": r.scope_type,
            "scope_id": r.scope_id,
            "amount": r.amount,
            "effective_from": r.effective_from,
            "effective_to": r.effective_to,
            "cap_amount": r.cap_amount,
        }
        for r in ctx.session.scalars(
            select(EntitlementRateRow)
            .where(EntitlementRateRow.deleted_at.is_(None))
            .order_by(
                EntitlementRateRow.scope_type,
                EntitlementRateRow.scope_id,
                EntitlementRateRow.effective_from,
            )
        )
    ]


def plan_rate(ctx: Context, row: dict[str, Any]) -> Plan:
    scope_id = "" if row["scope_type"] == "global" else (row.get("scope_id") or "")
    values = {
        "amount": row["amount"],
        "effective_from": row["effective_from"],
        "effective_to": row.get("effective_to"),
        "cap_amount": row.get("cap_amount"),
    }
    existing = ctx.session.scalar(
        select(EntitlementRateRow).where(
            EntitlementRateRow.deleted_at.is_(None),
            EntitlementRateRow.scope_type == row["scope_type"],
            EntitlementRateRow.scope_id == scope_id,
            EntitlementRateRow.effective_from == row["effective_from"],
        )
    )
    body = {k: to_json(v) for k, v in values.items()}
    if existing is None:
        return Plan(
            "INSERT",
            [
                Step(
                    "POST",
                    "/v1/entitlement-rates",
                    body={**body, "scope_type": row["scope_type"], "scope_id": scope_id},
                )
            ],
        )
    current = {
        "amount": existing.amount,
        "effective_from": existing.effective_from,
        "effective_to": existing.effective_to,
        "cap_amount": existing.cap_amount,
    }
    changes = _diff(current, values)
    if not changes:
        return Plan("UNCHANGED")
    return Plan(
        "UPDATE",
        [
            Step(
                "PUT",
                "/v1/entitlement-rates/{rate_id}",
                {"rate_id": existing.id},
                body,
                existing.version,
            )
        ],
        changes,
    )


WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
SHIFT_COLUMNS = (
    Column("company", "Company", help="Company code; blank when there is one company."),
    Column("code", "Shift code", required=True, example="GEN"),
    Column("name", "Shift name", required=True, example="General 08-17"),
    Column("start_time", "Start", "time", required=True, example="08:00"),
    Column("end_time", "End", "time", required=True, example="17:00"),
    Column("grace_minutes", "Grace (min)", "int", example=10),
    Column("half_day_minutes", "Half day (min)", "int", example=180),
    Column("full_day_minutes", "Full day (min)", "int", example=360),
    Column("is_overnight", "Overnight", "bool", help="Blank: worked out from start/end."),
    Column("is_active", "Active", "bool", example=True),
    Column("shift_type", "Type", choices=("regular", "route"), example="regular"),
    Column("weekly_off_days", "Weekly off", "list", choices=WEEKDAYS, example="FRI"),
    Column("ot_enabled", "Overtime", "bool"),
    Column("ot_min_minutes", "OT minimum (min)", "int"),
    Column("ot_max_minutes", "OT cap (min)", "int"),
    Column("ot_after_minutes", "OT after (min)", "int"),
    Column("ot_before_shift", "Early-in counts as OT", "bool"),
)
_SHIFT_FIELDS = [c.name for c in SHIFT_COLUMNS if c.name != "company"]


def _company_ids(ctx: Context) -> list[str]:
    return list(company_codes(ctx.session))


def export_shifts(ctx: Context) -> list[dict[str, Any]]:
    codes = company_codes(ctx.session)
    rows: list[dict[str, Any]] = []
    for cid in _company_ids(ctx):
        for shift in _api_rows(ctx, "/v1/time-tracking/shifts", company_id=cid):
            rows.append(
                {"company": codes.get(cid, cid), **{k: shift.get(k) for k in _SHIFT_FIELDS}}
            )
    return rows


def plan_shift(ctx: Context, row: dict[str, Any]) -> Plan:
    cid = resolve_company(ctx.session, row.get("company"))
    current = next(
        (
            s
            for s in _api_rows(ctx, "/v1/time-tracking/shifts", company_id=cid)
            if s["code"].upper() == row["code"].upper()
        ),
        None,
    )
    given = {k: row[k] for k in _SHIFT_FIELDS if row.get(k) is not None}
    if current is None:
        return Plan(
            "INSERT", [Step("POST", "/v1/time-tracking/shifts", body={**given, "company_id": cid})]
        )
    given["code"] = current["code"]
    changes = _diff(current, given)
    if not changes:
        return Plan("UNCHANGED")
    merged = {k: current.get(k) for k in _SHIFT_FIELDS}
    merged.update(given)
    return Plan(
        "UPDATE",
        [
            Step(
                "PUT",
                "/v1/time-tracking/shifts/{shift_id}",
                {"shift_id": current["id"]},
                {**merged, "company_id": cid},
            )
        ],
        changes,
    )


ROSTER_COLUMNS = (
    Column("company", "Company", help="Company code; blank when there is one company."),
    Column("employee_code", "Employee code", required=True, example="E001"),
    Column("employee_name", "Employee name", help="Ignored on import (for reading only)."),
    Column("shift_code", "Shift code", required=True, example="GEN"),
    Column("effective_from", "From", "date", required=True, example="2026-01-01"),
    Column("effective_to", "To", "date"),
)


def export_roster(ctx: Context) -> list[dict[str, Any]]:
    codes = company_codes(ctx.session)
    rows: list[dict[str, Any]] = []
    for cid in _company_ids(ctx):
        for item in _api_rows(ctx, "/v1/time-tracking/employee-shifts", company_id=cid):
            rows.append(
                {
                    "company": codes.get(cid, cid),
                    "employee_code": item["employee_code"],
                    "employee_name": item["employee_name"],
                    "shift_code": item["shift_code"],
                    "effective_from": item["effective_from"],
                    "effective_to": item["effective_to"],
                }
            )
    return rows


def plan_roster(ctx: Context, row: dict[str, Any]) -> Plan:
    cid = resolve_company(ctx.session, row.get("company"))
    employee = ctx.session.scalar(
        select(EmployeeRow).where(
            EmployeeRow.company_id == cid,
            func.upper(EmployeeRow.code) == row["employee_code"].upper(),
            EmployeeRow.deleted_at.is_(None),
        )
    )
    if employee is None:
        raise RowError(f"Employee {row['employee_code']} not found in this company.")
    shift = next(
        (
            s
            for s in _api_rows(ctx, "/v1/time-tracking/shifts", company_id=cid)
            if s["code"].upper() == row["shift_code"].upper()
        ),
        None,
    )
    if shift is None:
        raise RowError(f"Shift {row['shift_code']} not found.")
    start = row["effective_from"]
    end = row.get("effective_to")
    current = next(
        (
            a
            for a in _api_rows(
                ctx, "/v1/time-tracking/employee-shifts", company_id=cid, employee_id=employee.id
            )
            if a["effective_from"] == start.isoformat()
        ),
        None,
    )
    if current is None:
        body = {
            "company_id": cid,
            "employee_id": str(employee.id),
            "shift_id": shift["id"],
            "effective_from": start.isoformat(),
            "effective_to": end.isoformat() if end else None,
        }
        return Plan("INSERT", [Step("POST", "/v1/time-tracking/employee-shifts", body=body)])
    changes = _diff(
        {"shift_id": current["shift_id"], "effective_to": current["effective_to"]},
        {"shift_id": shift["id"], "effective_to": end.isoformat() if end else None},
    )
    if not changes:
        return Plan("UNCHANGED")
    body = {
        "shift_id": shift["id"],
        "effective_from": start.isoformat(),
        "effective_to": end.isoformat() if end else None,
    }
    return Plan(
        "UPDATE",
        [
            Step(
                "PUT",
                "/v1/time-tracking/employee-shifts/{assignment_id}",
                {"assignment_id": current["id"]},
                body,
            )
        ],
        changes,
    )


CALENDAR_COLUMNS = (
    Column("company", "Company", help="Company code; blank when there is one company."),
    Column("exception_date", "Date", "date", required=True, example="2026-12-16"),
    Column(
        "exception_type",
        "Type",
        required=True,
        choices=("holiday", "weekly_off"),
        example="holiday",
    ),
    Column("label", "Label", example="National Day"),
)


def export_calendar(ctx: Context) -> list[dict[str, Any]]:
    codes = company_codes(ctx.session)
    rows: list[dict[str, Any]] = []
    for cid in _company_ids(ctx):
        for item in _api_rows(ctx, "/v1/time-tracking/calendar", company_id=cid):
            rows.append(
                {
                    "company": codes.get(cid, cid),
                    "exception_date": item.get("exception_date"),
                    "exception_type": item.get("exception_type"),
                    "label": item.get("label"),
                }
            )
    return rows


def plan_calendar(ctx: Context, row: dict[str, Any]) -> Plan:
    cid = resolve_company(ctx.session, row.get("company"))
    day = row["exception_date"]
    body = {
        "company_id": cid,
        "exception_date": day.isoformat(),
        "exception_type": row["exception_type"],
        "label": row.get("label") or "",
    }
    current = next(
        (
            c
            for c in _api_rows(ctx, "/v1/time-tracking/calendar", company_id=cid, year=day.year)
            if str(c.get("exception_date"))[:10] == day.isoformat()
        ),
        None,
    )
    if current is None:
        return Plan("INSERT", [Step("POST", "/v1/time-tracking/calendar", body=body)])
    changes = _diff(
        {"exception_type": current.get("exception_type"), "label": current.get("label") or ""},
        {"exception_type": body["exception_type"], "label": body["label"]},
    )
    if not changes:
        return Plan("UNCHANGED")
    return Plan(
        "UPDATE",
        [
            Step(
                "DELETE",
                "/v1/time-tracking/calendar/{exception_id}",
                {"exception_id": current["id"]},
            ),
            Step("POST", "/v1/time-tracking/calendar", body=body),
        ],
        changes,
    )


EXPORT_CAP = 10_000
_PAGE = 500


def _from_api(path: str, *, paged: bool = False) -> Callable[[Context], list[dict[str, Any]]]:
    """Rows from a list route; ``paged`` walks limit/offset up to ``EXPORT_CAP`` rows."""

    def exporter(ctx: Context) -> list[dict[str, Any]]:
        if not paged:
            return _api_rows(ctx, path)
        rows: list[dict[str, Any]] = []
        while len(rows) < EXPORT_CAP:
            page = _api_rows(ctx, path, limit=_PAGE, offset=len(rows))
            rows.extend(page)
            if len(page) < _PAGE:
                break
        return rows[:EXPORT_CAP]

    return exporter


def _per_company(path: str) -> Callable[[Context], list[dict[str, Any]]]:
    def exporter(ctx: Context) -> list[dict[str, Any]]:
        codes = company_codes(ctx.session)
        rows: list[dict[str, Any]] = []
        for cid in codes:
            rows.extend({"company": codes[cid], **r} for r in _api_rows(ctx, path, company_id=cid))
        return rows

    return exporter


def export_roles(ctx: Context) -> list[dict[str, Any]]:
    data = ctx.invoke(Step("GET", "/v1/roles"))
    return [
        {
            "code": r["code"],
            "name": r["name"],
            "builtin": r.get("builtin", False),
            "base_roles": r.get("base_roles", [r["code"]] if r.get("builtin") else []),
            "denied_modules": r.get("denied_modules", []),
            "active": r.get("active", True),
            "users": r.get("users", 0),
            "description": r.get("description", ""),
        }
        for r in [*data.get("builtin", []), *data.get("custom", [])]
    ]


def export_vouchers(ctx: Context) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for voucher in _from_api("/v1/commissions/vouchers", paged=True)(ctx):
        for line in voucher.get("lines") or [{}]:
            rows.append(
                {
                    "voucher_no": voucher.get("voucher_no"),
                    "voucher_date": voucher.get("voucher_date"),
                    "period_month": voucher.get("period_month"),
                    "status": voucher.get("status"),
                    "employee_code": line.get("employee_code"),
                    "employee_name": line.get("employee_name"),
                    "department": line.get("department"),
                    "commission_type": line.get("commission_type"),
                    "amount": line.get("amount"),
                    "currency": line.get("currency") or voucher.get("currency"),
                    "remarks": line.get("remarks"),
                }
            )
    return rows


TT_EDIT = ("admin", "hr", "SYSTEM_ADMIN", "HR_MANAGER")

OPENING_LOAN_COLUMNS = (
    Column("employee_code", "Employee code", required=True, example="E001"),
    Column("principal", "Original amount", "decimal", required=True, example=1200),
    Column(
        "already_paid",
        "Already paid",
        "decimal",
        example=400,
        help="Recovered before this system. Blank means nothing paid yet.",
    ),
    Column("annual_rate", "Annual rate %", "decimal", example=0),
    Column("installments", "Months", "int", example=12, help="Leave blank when EMI is set."),
    Column(
        "emi_amount",
        "EMI",
        "decimal",
        help="Fixed instalment. Leave blank when Months is set.",
    ),
    Column("first_due_date", "First instalment", "date", required=True, example="2026-01-01"),
    Column("as_of", "Balance date", "date", help="Journal date. Blank means today."),
)


def export_opening_loans(ctx: Context) -> list[dict[str, Any]]:
    """Loans brought forward with an opening receipt, in the import layout."""
    from airfare_management.application.opening_loans import OPENING_REFERENCE

    loans = ctx.session.scalars(
        select(LoanRow).where(LoanRow.deleted_at.is_(None)).order_by(LoanRow.first_due_date)
    ).all()
    if not loans:
        return []
    employees = {
        row.id: row
        for row in ctx.session.scalars(
            select(EmployeeRow).where(EmployeeRow.id.in_([loan.employee_id for loan in loans]))
        )
    }
    paid = dict(
        ctx.session.execute(
            select(LoanPaymentRow.loan_id, func.coalesce(func.sum(LoanPaymentRow.amount), 0))
            .where(
                LoanPaymentRow.deleted_at.is_(None),
                LoanPaymentRow.reference == OPENING_REFERENCE,
                LoanPaymentRow.loan_id.in_([loan.id for loan in loans]),
            )
            .group_by(LoanPaymentRow.loan_id)
        ).all()
    )
    rows: list[dict[str, Any]] = []
    for loan in loans:
        if loan.id not in paid:
            continue
        employee = employees.get(loan.employee_id)
        rows.append(
            {
                "employee_code": employee.code if employee else "",
                "principal": loan.principal,
                "already_paid": paid[loan.id],
                "annual_rate": loan.annual_rate,
                "installments": None if loan.repayment_basis == "emi" else loan.installments,
                "emi_amount": loan.monthly_installment if loan.repayment_basis == "emi" else None,
                "first_due_date": loan.first_due_date,
                "as_of": None,
            }
        )
    return rows


def plan_opening_loan(ctx: Context, row: dict[str, Any]) -> Plan:
    employee = ctx.session.scalar(
        select(EmployeeRow).where(
            func.upper(EmployeeRow.code) == row["employee_code"].upper(),
            EmployeeRow.deleted_at.is_(None),
        )
    )
    if employee is None:
        raise RowError(f"Employee {row['employee_code']} not found.")
    principal = row["principal"]
    already_paid = row.get("already_paid") or Decimal("0")
    start = row["first_due_date"]
    existing = next(
        (
            loan
            for loan in ctx.session.scalars(
                select(LoanRow).where(
                    LoanRow.employee_id == employee.id,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.first_due_date == start,
                )
            )
            if Decimal(str(loan.principal)) == principal
        ),
        None,
    )
    outstanding = principal - already_paid
    if existing is not None:
        if Decimal(str(existing.outstanding)) == outstanding:
            return Plan("UNCHANGED")
        raise RowError(
            "This loan is already on file with a different balance. Correct it on the Loans screen."
        )
    if row.get("installments") is None and row.get("emi_amount") is None:
        raise RowError("Enter the number of months or the EMI amount.")
    body = {
        "employee_id": str(employee.id),
        "principal": to_json(principal),
        "already_paid": to_json(already_paid),
        "annual_rate": to_json(row.get("annual_rate") or Decimal("0")),
        "installments": row.get("installments"),
        "emi_amount": to_json(row.get("emi_amount")) if row.get("emi_amount") is not None else None,
        "first_due_date": start.isoformat(),
        "as_of": row["as_of"].isoformat() if row.get("as_of") else None,
    }
    return Plan("INSERT", [Step("POST", "/v1/loans/opening", body=body)])


DATASETS: dict[str, Dataset] = {
    d.key: d
    for d in (
        Dataset(
            "lookups",
            "Lookup lists",
            "/lookups",
            STAFF,
            export_lookups,
            LOOKUP_COLUMNS,
            ("lookup_type", "code"),
            ("admin", "hr"),
            plan_lookup,
        ),
        Dataset(
            "entitlement-rates",
            "Entitlement rates",
            "/rates",
            STAFF,
            export_rates,
            RATE_COLUMNS,
            ("scope_type", "scope_id", "effective_from"),
            ("admin", "hr", "finance"),
            plan_rate,
            note="A new effective-from date closes the previous rate for the same scope.",
        ),
        Dataset(
            "tt-shifts",
            "Shifts",
            "/time-tracking",
            STAFF,
            export_shifts,
            SHIFT_COLUMNS,
            ("company", "code"),
            TT_EDIT,
            plan_shift,
        ),
        Dataset(
            "tt-roster",
            "Shift assignments",
            "/time-tracking",
            STAFF,
            export_roster,
            ROSTER_COLUMNS,
            ("company", "employee_code", "effective_from"),
            TT_EDIT,
            plan_roster,
        ),
        Dataset(
            "tt-calendar",
            "Holidays & weekly offs",
            "/time-tracking",
            STAFF,
            export_calendar,
            CALENDAR_COLUMNS,
            ("company", "exception_date"),
            TT_EDIT,
            plan_calendar,
        ),
        Dataset(
            "tickets",
            "Airfare allocations",
            "/allocation",
            STAFF,
            _from_api("/v1/tickets", paged=True),
            note="Export only: tickets post to the airfare ledger; use the Allocation screen.",
        ),
        Dataset(
            "loans",
            "Loans",
            "/loans",
            STAFF,
            _from_api("/v1/loans", paged=True),
            note="Export only. Part-paid loans use the Opening loans import.",
        ),
        Dataset(
            "opening-loans",
            "Opening loans",
            "/loans",
            ("admin", "hr", "finance"),
            export_opening_loans,
            OPENING_LOAN_COLUMNS,
            ("employee_code", "principal", "first_due_date"),
            ("admin", "hr", "finance"),
            plan_opening_loan,
            note=(
                "Original amount and what was already recovered. The balance posts to "
                "opening equity, not to the bank."
            ),
        ),
        Dataset(
            "ess-requests",
            "ESS requests",
            "/ess",
            STAFF,
            _from_api("/v1/ess/requests"),
            note="Export only: requests are raised by employees.",
        ),
        Dataset(
            "commission-vouchers",
            "Commission vouchers",
            "/commissions",
            STAFF,
            export_vouchers,
            note="Import commissions with the Commission Excel import on the same screen.",
        ),
        Dataset(
            "entitlement-rules",
            "Entitlement rules",
            "/entitlement/rules",
            STAFF,
            _per_company("/v1/entitlement/rules"),
        ),
        Dataset(
            "finance-accounts",
            "Finance accounts",
            "/finance",
            STAFF,
            _per_company("/v1/finance/accounts"),
        ),
        Dataset(
            "hr-documents",
            "HR letters & documents",
            "/hr-forms",
            STAFF,
            _from_api("/v1/documents", paged=True),
        ),
        Dataset("companies", "Companies", "/settings", ("admin",), _from_api("/v1/companies")),
        Dataset(
            "users",
            "Users",
            "/users",
            ("admin",),
            _from_api("/v1/users"),
            note="Export only: accounts need a password set by an administrator.",
        ),
        Dataset("roles", "Roles", "/roles", ("admin",), export_roles),
        Dataset(
            "audit",
            "Audit log",
            "/audit",
            ("admin",),
            _from_api("/v1/audit", paged=True),
            note="Export only: the audit log is append-only.",
        ),
    )
}

LEGACY_IMPORTS = {
    "employees": {
        "label": "Employees",
        "screen": "/employees",
        "export": "/employees/export.xlsx",
        "template": "/templates/employees.xlsx",
        "preview": "/employees/import/preview",
        "commit": "/employees/import/commit",
    },
    "opening-balances": {
        "label": "Opening balances",
        "screen": "/opening-balances",
        "export": "/opening-balances/export.xlsx",
        "template": "/templates/opening-balances.xlsx",
        "preview": "/opening-balances/import/preview",
        "commit": "/opening-balances/import/commit",
    },
    "commissions": {
        "label": "Commissions",
        "screen": "/commissions",
        "export": "/exchange/commission-vouchers/export.xlsx",
        "template": "/templates/commissions.xlsx",
        "preview": "/commissions/import/preview",
        "commit": "/commissions/import/commit",
    },
}


# ---------------------------------------------------------------------------- engine


def _validate(dataset: Dataset, record: Mapping[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    problems: list[str] = []
    for column in dataset.columns:
        try:
            value = coerce(column, record.get(column.name))
        except RowError as exc:
            problems.append(str(exc))
            continue
        if value is None and column.required:
            problems.append(f"{column.label} is required.")
        values[column.name] = value
    if problems:
        raise RowError(" ".join(problems))
    return values


def run_import(
    dataset: Dataset,
    ctx: Context,
    records: Sequence[Mapping[str, Any]],
    *,
    mode: Mode,
    apply: bool,
) -> list[dict[str, Any]]:
    """Plan and execute every row inside one savepoint; roll it back unless ``apply``."""
    assert dataset.planner is not None
    session = ctx.session
    results: list[dict[str, Any]] = []
    seen: dict[tuple[str, ...], int] = {}

    def _no_commit() -> None:
        raise RuntimeError("Route handlers must not commit during an import.")

    session.commit = _no_commit  # type: ignore[method-assign]
    outer = session.begin_nested()
    try:
        for record in records:
            row_no = int(record.get("_row") or record.get("row") or 0)
            shown = {c.name: to_json(record.get(c.name)) for c in dataset.columns}
            try:
                values = _validate(dataset, record)
                key = tuple(str(values.get(k) or "").strip().upper() for k in dataset.key_columns)
                if key in seen:
                    raise RowError(f"Same {', '.join(dataset.key_columns)} as row {seen[key]}.")
                seen[key] = row_no
                plan = dataset.planner(ctx, values)
                if mode == "insert_only" and plan.action == "UPDATE":
                    plan = Plan("UNCHANGED", changes=["exists — skipped (add-only mode)"])
                if mode == "update_only" and plan.action == "INSERT":
                    raise RowError("No existing record matches this row (update-only mode).")
                if plan.steps:
                    with session.begin_nested():
                        for step in plan.steps:
                            ctx.invoke(step)
                            session.flush()
                shown = {c.name: to_json(values.get(c.name)) for c in dataset.columns}
                results.append(
                    {
                        "row": row_no,
                        **shown,
                        "severity": "READY",
                        "action": plan.action,
                        "changes": plan.changes,
                        "message": (
                            f"Changes: {', '.join(plan.changes)}"
                            if plan.action == "UPDATE"
                            else "; ".join(plan.changes)
                            if plan.changes
                            else ""
                        ),
                        "selected": plan.action != "UNCHANGED",
                    }
                )
            except (RowError, DomainError, IntegrityError, HTTPException) as exc:
                if isinstance(exc, IntegrityError):
                    message = "Conflicts with existing data."
                elif isinstance(exc, HTTPException):
                    message = str(exc.detail)
                else:
                    message = str(exc)
                results.append(
                    {
                        "row": row_no,
                        **shown,
                        "severity": "ERROR",
                        "action": None,
                        "message": message,
                        "selected": False,
                    }
                )
        if apply and not any(r["severity"] == "ERROR" for r in results):
            outer.commit()
        else:
            outer.rollback()
    except Exception:
        if outer.is_active:
            outer.rollback()
        raise
    finally:
        del session.commit
    return results


def summarize(results: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        "total": len(results),
        "ready": sum(1 for r in results if r["severity"] == "READY"),
        "errors": sum(1 for r in results if r["severity"] == "ERROR"),
        "insert": sum(1 for r in results if r.get("action") == "INSERT"),
        "update": sum(1 for r in results if r.get("action") == "UPDATE"),
        "unchanged": sum(1 for r in results if r.get("action") == "UNCHANGED"),
    }


# ---------------------------------------------------------------------------- router


def create_exchange_router(
    app: FastAPI,
    database: Callable[..., Generator[Session, None, None]],
    authenticated: Callable[..., Claims],
    has_role: Callable[[Claims, Sequence[str]], bool],
) -> APIRouter:
    """``/v1/exchange`` — catalog, export, template, preview, commit, error report."""
    router = APIRouter(tags=["data-exchange"])

    def dataset_for(key: str, claims: Claims, *, write: bool) -> Dataset:
        dataset = DATASETS.get(key)
        if dataset is None:
            raise DomainError("not_found", f"Unknown dataset {key}.")
        roles = dataset.import_roles if write else dataset.export_roles
        if write and not dataset.importable:
            raise DomainError(
                "forbidden", f"{dataset.label} is export-only. {dataset.note}".strip()
            )
        if not has_role(claims, roles):
            raise DomainError("forbidden", "Your role cannot do this.")
        return dataset

    def context(session: Session, claims: Claims) -> Context:
        return Context(session, claims, make_invoker(app, database, authenticated, session, claims))

    def audit(
        session: Session, claims: Claims, action: str, key: str, detail: dict[str, Any]
    ) -> None:
        session.add(
            AuditRow(
                occurred_at=datetime.now(UTC),
                actor_id=str(claims.subject),
                action=action,
                entity_type="DataExchange",
                entity_id=key,
                changes={k: {"old": None, "new": v} for k, v in detail.items()},
            )
        )

    def columns_for(dataset: Dataset, rows: Sequence[Mapping[str, Any]]) -> tuple[Column, ...]:
        return dataset.columns or auto_columns(rows)

    @router.get("/v1/exchange")
    def catalog(claims: Annotated[Claims, Depends(authenticated)]) -> dict[str, Any]:
        """Datasets this user may export / import, with their column layout."""
        return {
            "datasets": [
                {
                    "key": d.key,
                    "label": d.label,
                    "screen": d.screen,
                    "importable": d.importable and has_role(claims, d.import_roles),
                    "key_columns": list(d.key_columns),
                    "columns": [
                        {"name": c.name, "label": c.label, "required": c.required, "kind": c.kind}
                        for c in d.columns
                    ],
                    "note": d.note,
                }
                for d in DATASETS.values()
                if has_role(claims, d.export_roles)
            ],
            "legacy": LEGACY_IMPORTS,
        }

    @router.get("/v1/exchange/{key}/export.xlsx")
    def export(
        key: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> Response:
        dataset = dataset_for(key, claims, write=False)
        ctx = context(session, claims)
        rows = dataset.exporter(ctx)
        data = build_workbook(dataset, columns_for(dataset, rows), rows)
        audit(session, claims, "export", key, {"rows": len(rows)})
        stamp = datetime.now(UTC).strftime("%Y%m%d")
        return Response(
            data,
            media_type=XLSX,
            headers={
                "Content-Disposition": f'attachment; filename="{key}-{stamp}.xlsx"',
                "Cache-Control": "no-store",
                "X-Rows": str(len(rows)),
            },
        )

    @router.get("/v1/exchange/{key}/template.xlsx")
    def template(key: str, claims: Annotated[Claims, Depends(authenticated)]) -> Response:
        dataset = dataset_for(key, claims, write=True)
        example = {c.name: c.example for c in dataset.columns}
        data = build_workbook(dataset, dataset.columns, [example])
        return Response(
            data,
            media_type=XLSX,
            headers={"Content-Disposition": f'attachment; filename="{key}-template.xlsx"'},
        )

    @router.post("/v1/exchange/{key}/preview")
    async def preview(
        key: str,
        file: Annotated[UploadFile, File()],
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        mode: Annotated[Mode, Query()] = "upsert",
    ) -> dict[str, Any]:
        """Validate and dry-run the file; nothing is saved."""
        dataset = dataset_for(key, claims, write=True)
        records = parse_workbook(dataset, await file.read())
        results = run_import(dataset, context(session, claims), records, mode=mode, apply=False)
        return {
            "file_name": file.filename,
            "mode": mode,
            "summary": summarize(results),
            "rows": results,
        }

    @router.post("/v1/exchange/{key}/commit")
    def commit(
        key: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        rows: Annotated[list[dict[str, Any]], Body(embed=True, max_length=MAX_ROWS)],
        mode: Annotated[Mode, Body(embed=True)] = "upsert",
    ) -> dict[str, Any]:
        """Re-validate the selected rows and save them all, or none."""
        dataset = dataset_for(key, claims, write=True)
        chosen = [r for r in rows if r.get("selected", True)]
        if not chosen:
            raise DomainError("nothing_selected", "Select at least one row to import.")
        results = run_import(dataset, context(session, claims), chosen, mode=mode, apply=True)
        summary = summarize(results)
        committed = summary["errors"] == 0
        if committed:
            audit(session, claims, "import", key, summary)
        else:
            session.rollback()
        return {
            "committed": committed,
            "imported": summary["insert"] if committed else 0,
            "updated": summary["update"] if committed else 0,
            "unchanged": summary["unchanged"],
            "summary": summary,
            "rows": results,
            "message": ""
            if committed
            else "Nothing was saved: fix the rows marked Error and retry.",
        }

    @router.post("/v1/exchange/{key}/errors.xlsx")
    def error_report(
        key: str,
        claims: Annotated[Claims, Depends(authenticated)],
        rows: Annotated[list[dict[str, Any]], Body(embed=True, max_length=MAX_ROWS)],
    ) -> Response:
        """The preview rows as a workbook with an Error column, ready to fix and re-upload."""
        # Same role gate as preview/commit — the error report carries import data.
        dataset = dataset_for(key, claims, write=True)
        bad = [{**r, "error": r.get("message", "")} for r in rows if r.get("severity") == "ERROR"]
        data = build_workbook(
            dataset, dataset.columns or auto_columns(rows), bad, extra=("row", "error")
        )
        return Response(
            data,
            media_type=XLSX,
            headers={"Content-Disposition": f'attachment; filename="{key}-errors.xlsx"'},
        )

    return router
