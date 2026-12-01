"""Safe Excel interchange and PDF reporting services."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from xml.sax.saxutils import escape as _xml_escape
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from airfare_management.company_ids import DEFAULT_COMPANY_ID as DEFAULT_TEMPLATE_COMPANY_ID

PDF_LAYOUT_VERSION = "V3-ONELINE-DATE"
PDF_CREATOR = f"ATLAS-HCM-PDF-{PDF_LAYOUT_VERSION}"

# Screen-matched status tones for Excel / PDF (hex without #).
# Leave status follows Dashboard Leave Tracker Badge variants
# (atlas-next/lib/leave-status.ts): overdue destructive, due_back warning,
# on_leave info, upcoming secondary, returned success, cancelled outline.
_STATUS_COLUMN_NAMES = frozenset(
    {
        "one-way status",
        "leave status",
        "status",
        "application status",
    }
)

# value (lower) -> (fill_hex, font_hex) ≈ Badge muted + emphasis
_STATUS_TONES: dict[str, tuple[str, str]] = {
    # One-way status (travel-summary) — destructive / info
    "cancellation": ("FFE5E3", "9C2B24"),
    "return booked later": ("E0F2F7", "0A5C6B"),
    "return booked late": ("E0F2F7", "0A5C6B"),
    # Leave status — Dashboard VARIANT map
    "returned": ("DCF5E0", "0A3D1F"),
    "overdue": ("FFE5E3", "9C2B24"),
    "due back": ("FFF0D6", "6B3A00"),
    "due_back": ("FFF0D6", "6B3A00"),
    "on leave": ("E0F2F7", "0A5C6B"),
    "on_leave": ("E0F2F7", "0A5C6B"),
    "upcoming": ("E8EEF5", "5A6575"),  # secondary / muted-foreground
    "employee cancel": ("F7F8FA", "1A2332"),  # outline
    "cancelled": ("F7F8FA", "1A2332"),
    "canceled": ("F7F8FA", "1A2332"),
    # Generic ticket workflow
    "draft": ("E8EEF5", "5A6575"),
    "submitted": ("FFF0D6", "6B3A00"),
    "approved": ("FFF0D6", "6B3A00"),  # Waiting for payment
    "pending": ("FFF0D6", "6B3A00"),
    "rejected": ("FFE5E3", "9C2B24"),
    "paid": ("DCF5E0", "0A3D1F"),
    "issued": ("E0F2F7", "0A5C6B"),
    "waiting for approval": ("FFF0D6", "6B3A00"),
    "waiting for payment": ("FFF0D6", "6B3A00"),
    "active": ("DCF5E0", "0A3D1F"),
    "closed": ("E8EEF5", "5A6575"),
}


def _status_tone_for(value: object) -> tuple[str, str] | None:
    """Return (fill_hex, font_hex) for a status cell value, or None."""
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text in _STATUS_TONES:
        return _STATUS_TONES[text]
    # Prefix / contains fallbacks for localized or compound labels
    if "cancellation" in text or text == "final":
        return _STATUS_TONES["cancellation"]
    if "return" in text and ("later" in text or "late" in text):
        return _STATUS_TONES["return booked later"]
    if "overdue" in text:
        return _STATUS_TONES["overdue"]
    if "due back" in text or "due_back" in text:
        return _STATUS_TONES["due back"]
    if "on leave" in text or "on_leave" in text:
        return _STATUS_TONES["on leave"]
    if "employee cancel" in text or text in {"cancelled", "canceled"}:
        return _STATUS_TONES["cancelled"]
    if text.startswith("returned"):
        return _STATUS_TONES["returned"]
    if text.startswith("upcoming"):
        return _STATUS_TONES["upcoming"]
    if "waiting" in text and "approval" in text:
        return _STATUS_TONES["waiting for approval"]
    if text == "paid":
        return _STATUS_TONES["paid"]
    return None


def _is_status_column(name: object) -> bool:
    return str(name or "").strip().lower() in _STATUS_COLUMN_NAMES


class WorkbookError(ValueError):
    """An uploaded workbook is unreadable or lacks the expected columns (message is user-facing)."""


def _open_workbook(content: bytes, *, read_only: bool) -> Workbook:
    try:
        return load_workbook(BytesIO(content), read_only=read_only, data_only=True)
    except Exception as exc:  # openpyxl surfaces zip, XML and format errors as many types
        raise WorkbookError(
            "This file is not a readable Excel workbook (.xlsx). Open it in Excel, choose "
            "File > Save As > Excel Workbook (.xlsx), then upload it again."
        ) from exc


_PRINT_ASSETS = Path(__file__).resolve().parent / "print_assets"
_ATLAS_LOGO = _PRINT_ASSETS / "atlas_logo.png"
_ATLAS_FOOTER = _PRINT_ASSETS / "atlas_footer.png"
_ATLAS_WATERMARK = _PRINT_ASSETS / "atlas_watermark.png"

EMPLOYEE_COLUMNS = (
    "code",
    "full_name",
    "arabic_name",
    "gender",
    "date_of_birth",
    "nationality",
    "origin_country",
    "cpr_no",
    "email",
    "company_id",
    "join_date",
    "department",
    "emp_department",
    "branch",
    "pay_group",
    "repair_center",
    "designation",
    "sub_section",
    "grade",
    "contract_type",
    "employment_status",
    "basic_salary",
    "hra",
    "special_duty_allowance",
    "monthly_salary",
    "probation_end_date",
    "passport_no",
    "passport_expiry",
    "visa_no",
    "visa_expiry",
    "airline_sector",
    "travel_class",
    "last_airticket_date",
    "custom_airfare_rate",
    "max_entitlement_cap_rate",
    "reporting_officer_id",
)

EMPLOYEE_REQUIRED_COLUMNS = ("code", "full_name", "join_date")

# Focus Soft / ATLAS Aluminum "Employee Information" export headers → canonical fields.
EMPLOYEE_ALIASES: dict[str, tuple[str, ...]] = {
    "code": ("code", "employee_code", "emp_code", "employeecode", "code_general"),
    "full_name": ("full_name", "name", "employee_name", "emp_name", "name_general"),
    "join_date": (
        "join_date",
        "date_of_joining",
        "joining_date",
        "doj",
        "date_of_joining_general",
    ),
    "grade": (
        "grade",
        "job_bandcode",
        "job_band_code",
        "band_code",
        "jobbandcode",
        "job_bandcode_general",
    ),
    "cpr_no": (
        "cpr_no",
        "cpr",
        "bahrain_id",
        "national_identifier",
        "national_identifier_bahrain_id",
        "national_identifier_bahrain_id_general",
    ),
    "designation": ("designation", "designation_general", "job_title", "title"),
    "nationality": (
        "nationality",
        "nationality_personal_information",
        "nationality_personal",
    ),
    "pay_group": ("pay_group", "paygroup", "pay_group_general"),
    "sub_section": ("sub_section", "subsection", "sub_section_general"),
    "reporting_officer_id": (
        "reporting_officer_id",
        "reporting_to",
        "report_to",
        "reporting_to_general",
        "reporting_officer",
    ),
    "department": (
        "department",
        "department_general",
        "dept",
    ),
    # Focus Soft "Emp Department" is an org/transfer unit — first-class field,
    # kept separate from both Department and Branch (Lookups → Emp Departments).
    "emp_department": (
        "emp_department",
        "emp_department_general",
        "emp_department_general_information",
    ),
    "branch": (
        "branch",
        "location",
    ),
    "arabic_name": ("arabic_name", "name_arabic", "arabic"),
    "gender": ("gender", "sex"),
    "date_of_birth": ("date_of_birth", "dob", "birth_date"),
    "email": ("email", "e_mail", "work_email"),
    "company_id": ("company_id", "company", "company_code", "company_general"),
    "passport_no": (
        "passport_no",
        "passport",
        "passport_number",
        "passport_number_personal_information",
        "passport_number_personal",
    ),
    "origin_country": ("origin_country", "country_of_origin"),
    "contract_type": ("contract_type", "employment_type"),
    "employment_status": ("employment_status", "status", "emp_status"),
    "basic_salary": ("basic_salary", "basic", "basic_pay"),
    "hra": ("hra", "housing_allowance", "house_rent_allowance"),
    "special_duty_allowance": (
        "special_duty_allowance",
        "special_duty",
        "sda",
        "special_allowance",
    ),
    "monthly_salary": ("monthly_salary", "salary", "gross_salary", "total_salary"),
}


def _normalize_employee_header(header: str) -> str:
    """Normalize Excel / Focus Soft headers (strip [Section] tags)."""
    text = re.sub(r"\[[^\]]*\]", "", str(header or ""))
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


def _map_employee_header(header: str) -> str | None:
    """Return canonical employee field for a workbook header, if known."""
    normalized = _normalize_employee_header(header)
    if normalized in EMPLOYEE_COLUMNS:
        return normalized
    for canonical, aliases in EMPLOYEE_ALIASES.items():
        if normalized in aliases:
            return canonical
    return None


def _find_employee_header_row(rows: list[tuple[Any, ...]], scan_limit: int = 40) -> int:
    """Locate the header row in Focus Soft title-banded exports."""
    for index, values in enumerate(rows[:scan_limit]):
        mapped = {_map_employee_header(str(v)) for v in values if v is not None and str(v).strip()}
        if "code" in mapped and "full_name" in mapped:
            return index
    return 0


# Aliases are compared without separators and must not overlap between fields; earlier
# aliases win when several columns map to the same field (e.g. "Code" beats "Employee").
OPENING_BALANCE_ALIASES: dict[str, tuple[str, ...]] = {
    "employee_code": (
        "employee_code", "code", "emp_code", "emp_no", "employee_no", "employee_number",
        "staff_code", "staff_no", "emp_id", "employee_id", "employee",
    ),
    "employee_name": ("employee_name", "full_name", "name"),
    "balance_year": ("balance_year", "year", "fiscal_year", "fy"),
    "opening_days": (
        "opening_days", "opening_balance_days", "balance_days", "carry_forward_days",
        "cf_days", "opening_balance", "days",
    ),
    "paid_days": ("paid_days", "used_days", "availed_days", "days_paid", "paid"),
    "opening_amount": (
        "opening_amount", "opening_bhd", "opening_balance_amount", "balance_amount", "amount",
        "bhd",
    ),
    "maximum_payout": ("maximum_payout", "max_payout", "airfare_rate", "ticket_rate", "rate"),
}
OPENING_BALANCE_REQUIRED = ("employee_code", "opening_days")
_HEADER_SCAN_ROWS = 15


COMMISSION_IMPORT_ALIASES: dict[str, tuple[str, ...]] = {
    "employee_code": ("employee_code", "code", "emp_code", "employeecode", "employee", "empcode"),
    "amount": ("amount", "commission", "commission_amount", "commissionamount", "bhd"),
    "remarks": ("remarks", "remark", "note", "notes", "description"),
    "period_month": ("period_month", "periodmonth", "month", "period", "commission_month"),
    "voucher_date": ("voucher_date", "voucherdate", "date"),
    "voucher_group": ("voucher_group", "vouchergroup", "group", "batch", "voucher", "voucher_no"),
}

COMMISSION_IMPORT_REQUIRED = ("employee_code", "amount")


def parse_commission_workbook(content: bytes, max_rows: int = 2_000) -> list[dict[str, Any]]:
    """Parse a commission-lines XLSX: one row per employee, optional grouping columns."""
    workbook = _open_workbook(content, read_only=True)
    sheet = workbook.active
    assert sheet is not None
    rows = sheet.iter_rows(values_only=True)
    try:
        headers = tuple(str(value or "").strip().lower() for value in next(rows))
    except StopIteration as exc:
        raise WorkbookError("The workbook is empty.") from exc
    header_map: dict[str, str] = {}
    for header in headers:
        normalized = header.strip().lower().replace(" ", "_")
        for canonical, aliases in COMMISSION_IMPORT_ALIASES.items():
            if normalized in aliases:
                header_map.setdefault(canonical, header)
                break
    missing = [field for field in COMMISSION_IMPORT_REQUIRED if field not in header_map]
    if missing:
        raise WorkbookError(
            "Missing required columns: "
            f"{', '.join(sorted(missing))}. "
            "Expected the commissions template headers (employee_code, amount, …)."
        )
    result: list[dict[str, Any]] = []
    for row_number, values in enumerate(rows, start=2):
        if row_number > max_rows + 1:
            raise WorkbookError(f"Import exceeds the {max_rows} row limit.")
        if not any(value is not None and str(value).strip() != "" for value in values):
            continue
        raw = dict(zip(headers, values, strict=False))
        record: dict[str, Any] = {}
        for canonical in COMMISSION_IMPORT_ALIASES:
            source_header = header_map.get(canonical)
            if source_header is None or source_header not in raw:
                continue
            value = raw[source_header]
            if value is None or (isinstance(value, str) and value.strip() == ""):
                continue
            record[canonical] = value
        record["_row"] = row_number
        result.append(record)
    return result


def _compact_header(value: object) -> str:
    """Lower-case a header and drop every non-alphanumeric character ("Emp. Code" -> "empcode")."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())


_OPENING_BALANCE_ALIAS_RANK: dict[str, tuple[str, int]] = {
    _compact_header(alias): (canonical, rank)
    for canonical, aliases in OPENING_BALANCE_ALIASES.items()
    for rank, alias in enumerate(aliases)
}


def _opening_balance_header_map(values: Sequence[Any]) -> dict[str, int]:
    """Map canonical opening-balance fields to column indexes for one candidate header row."""
    best: dict[str, tuple[int, int]] = {}
    for index, value in enumerate(values):
        match = _OPENING_BALANCE_ALIAS_RANK.get(_compact_header(value))
        if match is None:
            continue
        canonical, rank = match
        if canonical not in best or rank < best[canonical][0]:
            best[canonical] = (rank, index)
    return {canonical: index for canonical, (_, index) in best.items()}


def _import_code(value: object) -> str:
    """Excel stores numeric codes as floats; 1001.0 must match employee code "1001"."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value or "").strip()


def _import_year(value: object) -> object:
    if value is None or (isinstance(value, str) and not value.strip()):
        return datetime.now(UTC).year
    if isinstance(value, (datetime, date)):
        return value.year
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def export_workbook(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
    *,
    row_kinds: Sequence[str] | None = None,
) -> bytes:
    """Build a styled XLSX workbook entirely in memory."""
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = title[:31]
    sheet.append(list(columns))
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    status_col_indexes = [i for i, col in enumerate(columns) if _is_status_column(col)]
    for row in rows:
        values: list[Any] = []
        for column in columns:
            value = row.get(column, "")
            if isinstance(value, str) and value[:1] in {"=", "+", "-", "@"}:
                value = f"'{value}"
            values.append(value)
        sheet.append(values)
        if status_col_indexes:
            excel_row = sheet.max_row
            for col_idx in status_col_indexes:
                tone = _status_tone_for(row.get(columns[col_idx]))
                if tone is None:
                    continue
                fill_hex, font_hex = tone
                cell = sheet.cell(row=excel_row, column=col_idx + 1)
                cell.fill = PatternFill("solid", fgColor=fill_hex)
                cell.font = Font(color=font_hex, bold=True)
    if row_kinds:
        for offset, kind in enumerate(row_kinds, start=2):
            if kind == "group":
                for cell in sheet[offset]:
                    cell.font = Font(bold=True, color="1F4E78")
                    cell.fill = PatternFill("solid", fgColor="DCE6F1")
            elif kind in {"subtotal", "total"}:
                for cell in sheet[offset]:
                    cell.font = Font(bold=True)
                    cell.border = Border(top=Side(style="thin", color="1F4E78"))
    # Grand-total row convention: bold with a rule above (financial reports).
    if sheet.max_row and sheet.max_row > 1:
        first_cell = sheet.cell(row=sheet.max_row, column=1).value
        if isinstance(first_cell, str) and first_cell.strip() == "Total":
            for cell in sheet[sheet.max_row]:
                cell.font = Font(bold=True)
                cell.border = Border(top=Side(style="thin", color="1F4E78"))
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for column_number, column_cells in enumerate(sheet.columns, start=1):
        width = min(50, max(12, *(len(str(cell.value or "")) + 2 for cell in column_cells)))
        sheet.column_dimensions[get_column_letter(column_number)].width = width
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def parse_employee_workbook(content: bytes, max_rows: int = 10_000) -> list[dict[str, Any]]:
    """Parse employee XLSX — HCM template or Focus Soft Employee Information export.

    Focus Soft exports are often sparse; read_only mode drops trailing empty
    cells mid-row and collapses header detection to a single column. Load fully.
    """
    workbook = _open_workbook(content, read_only=False)
    sheet = workbook.active
    assert sheet is not None
    raw_rows = [
        tuple(sheet.cell(row=r, column=c).value for c in range(1, (sheet.max_column or 1) + 1))
        for r in range(1, (sheet.max_row or 0) + 1)
    ]
    if not raw_rows:
        raise WorkbookError("The workbook is empty.")

    header_index = _find_employee_header_row(raw_rows)
    header_values = raw_rows[header_index]
    canonical_headers: list[str | None] = []
    for value in header_values:
        if value is None or str(value).strip() == "":
            canonical_headers.append(None)
        else:
            canonical_headers.append(_map_employee_header(str(value)))

    present = {h for h in canonical_headers if h}
    missing = set(EMPLOYEE_REQUIRED_COLUMNS) - present
    if missing:
        raise WorkbookError(
            "Missing required columns: "
            f"{', '.join(sorted(missing))}. "
            "Expected HCM template headers or a Focus Soft Employee Information export "
            "(Code, Name, Date of Joining)."
        )

    allowed = set(EMPLOYEE_COLUMNS)
    result: list[dict[str, Any]] = []
    for offset, values in enumerate(raw_rows[header_index + 1 :], start=header_index + 2):
        if len(result) >= max_rows:
            raise WorkbookError(f"Import exceeds the {max_rows} row limit.")
        if not any(value is not None and str(value).strip() != "" for value in values):
            continue
        record: dict[str, Any] = {}
        for header, value in zip(canonical_headers, values, strict=False):
            if header is None or header not in allowed:
                continue
            if value is None or (isinstance(value, str) and value.strip() == ""):
                continue
            # First mapped column wins (Department before Emp Department / Company name kept).
            if header in record:
                continue
            if header == "reporting_officer_id" and isinstance(value, str):
                record[header] = value.strip()[:200]
            elif header == "company_id" and isinstance(value, str):
                record[header] = value.strip()
            else:
                record[header] = value
        if not record.get("code") or not record.get("full_name"):
            continue
        # Legacy Focus Soft sheets without a Department column: fall back to the
        # org unit (Branch, else Emp Department) so department is never silently lost.
        if not record.get("department"):
            fallback = record.get("branch") or record.get("emp_department")
            if fallback:
                record["department"] = fallback
        if not record.get("company_id"):
            record["company_id"] = DEFAULT_TEMPLATE_COMPANY_ID
        # Focus Soft dates often arrive as datetime.
        join = record.get("join_date")
        if hasattr(join, "date"):
            record["join_date"] = join.date()
        for date_key in (
            "date_of_birth",
            "passport_expiry",
            "visa_expiry",
            "last_airticket_date",
            "probation_end_date",
        ):
            raw_date = record.get(date_key)
            if hasattr(raw_date, "date"):
                record[date_key] = raw_date.date()
        record["_row"] = offset
        result.append(record)
    return result


def parse_opening_balance_workbook(content: bytes, max_rows: int = 10_000) -> list[dict[str, Any]]:
    """Parse an opening-balance XLSX (cached values, not formulas).

    Finds the header row on any sheet (active first) within the first rows, so title
    rows, an "Instructions" tab left active, or headers like "Emp Code" still import.
    A missing balance-year column defaults to the current year.
    """
    workbook = _open_workbook(content, read_only=False)
    sheets = [workbook.active, *(ws for ws in workbook.worksheets if ws is not workbook.active)]
    for sheet in sheets:
        if sheet is None:
            continue
        rows = list(sheet.iter_rows(values_only=True))
        for header_index, header_values in enumerate(rows[:_HEADER_SCAN_ROWS]):
            columns = _opening_balance_header_map(header_values)
            if all(field in columns for field in OPENING_BALANCE_REQUIRED):
                return _opening_balance_records(rows, header_index, columns, max_rows)
    raise WorkbookError(
        "Could not find the opening-balance columns. The sheet needs a header row with "
        "Employee Code and Opening Days (optional: Balance Year, Paid Days, Opening Amount, "
        "Maximum Payout). Download the template from this screen for the expected layout."
    )


def _opening_balance_records(
    rows: list[tuple[Any, ...]], header_index: int, columns: dict[str, int], max_rows: int
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row_number, values in enumerate(rows[header_index + 1 :], start=header_index + 2):
        if not any(value is not None and str(value).strip() != "" for value in values):
            continue
        if len(result) >= max_rows:
            raise WorkbookError(f"Import exceeds the {max_rows} row limit.")
        record: dict[str, Any] = {}
        for canonical, index in columns.items():
            value = values[index] if index < len(values) else None
            if isinstance(value, str):
                value = value.strip() or None
            record[canonical] = value
        record["employee_code"] = _import_code(record.get("employee_code"))
        record["balance_year"] = _import_year(record.get("balance_year"))
        record["_row"] = row_number
        result.append(record)
    return result


@dataclass(frozen=True, slots=True)
class ImportTemplateSpec:
    """Workbook template metadata for a screen or report."""

    title: str
    sheet_name: str
    columns: tuple[str, ...]
    sample_rows: tuple[tuple[Any, ...], ...]
    instructions: tuple[str, ...]


def _template_specs(company_id: str) -> dict[str, ImportTemplateSpec]:
    """Return screen templates with contextual sample values."""
    today = date.today().isoformat()
    year = date.today().year
    return {
        "employees": ImportTemplateSpec(
            title="Employee Master Import",
            sheet_name="Employees",
            columns=EMPLOYEE_COLUMNS,
            sample_rows=(
                (
                    "EMP001",
                    "Jane Doe",
                    "جين دو",
                    "female",
                    "1990-05-12",
                    "Bahraini",
                    "Bahrain",
                    "900512123",
                    "jane.doe@example.com",
                    company_id,
                    "2024-01-15",
                    "Finance",
                    "Head Office",
                    "HQ",
                    "PG1",
                    "HQ",
                    "Officer",
                    "General",
                    "G5",
                    "unlimited",
                    "active",
                    650,
                    "2024-04-15",
                    "P1234567",
                    "2030-01-01",
                    "V998877",
                    "2027-06-30",
                    "BAH-DXB",
                    "Economy",
                    "2025-11-01",
                    150,
                    150,
                ),
                (
                    "EMP002",
                    "John Smith",
                    "",
                    "male",
                    "1988-09-20",
                    "Indian",
                    "India",
                    "880920456",
                    "john.smith@example.com",
                    company_id,
                    "2025-06-01",
                    "Operations",
                    "Atlas Transfer 1",
                    "Branch A",
                    "PG2",
                    "HQ",
                    "Supervisor",
                    "Production",
                    "G6",
                    "limited",
                    "active",
                    720,
                    "2025-09-01",
                    "P7654321",
                    "2029-12-31",
                    "V112233",
                    "2026-12-31",
                    "BAH-LHR",
                    "Economy",
                    "",
                    "",
                    150,
                ),
            ),
            instructions=(
                "Required columns: code, full_name, company_id, join_date.",
                "Optional Focus-style columns match the New Employee form: identity, employment, travel docs, airfare.",
                "Dates use YYYY-MM-DD. Leave optional cells blank when unknown.",
                "Existing employee codes UPDATE on import; new codes INSERT.",
                "Use the bootstrap company_id unless importing for another company.",
            ),
        ),
        "commissions": ImportTemplateSpec(
            title="Commission Voucher Import",
            sheet_name="Commissions",
            columns=(
                "employee_code",
                "amount",
                "remarks",
                "period_month",
                "voucher_date",
                "voucher_group",
            ),
            sample_rows=(
                ("EMP001", 25.0, "Sales incentive", f"{year}-01", today, "A"),
                ("EMP002", 40.5, "Overtime bonus", f"{year}-01", today, "A"),
                ("EMP001", 15.0, "February incentive", f"{year}-02", today, "B"),
            ),
            instructions=(
                "Required columns: employee_code, amount (BHD, greater than zero).",
                "Optional: remarks, period_month (YYYY-MM), voucher_date (YYYY-MM-DD), voucher_group.",
                "Rows sharing the same voucher_group + period_month import as ONE multi-employee voucher.",
                "Blank voucher_group defaults to '1'; blank period_month uses the month chosen on screen.",
                "Employee codes must already exist in Employee Master.",
                "Same employee twice in one group+month is rejected; in another voucher for the month warns.",
                "Import using Commissions → Import Excel → verify → select → import.",
            ),
        ),
        "opening-balances": ImportTemplateSpec(
            title="Opening Balance Import",
            sheet_name="Opening Balances",
            columns=(
                "employee_code",
                "balance_year",
                "opening_days",
                "paid_days",
                "opening_amount",
                "maximum_payout",
            ),
            sample_rows=(
                ("EMP001", year, 20, 0, 8.22, 150),
                ("EMP002", year, 15, 5, 6.16, 150),
            ),
            instructions=(
                "Required columns: employee_code, balance_year, opening_days.",
                "Employee codes must already exist in Employee Master.",
                "Leave opening_amount blank to calculate from global rate/days preferences.",
                "Import using Opening Balances → Import Excel → verify → select → import.",
            ),
        ),
        "tickets": ImportTemplateSpec(
            title="Ticket Register Template",
            sheet_name="Tickets",
            columns=(
                "employee_code",
                "travel_date",
                "origin_code",
                "destination_code",
                "ticket_cost",
                "entitlement",
                "company_paid",
                "excess_handling",
                "notes",
            ),
            sample_rows=(
                ("EMP001", today, "BAH", "DXB", 120, 100, 120, "SELF_PAID", "Sample ticket"),
                ("EMP002", today, "BAH", "LHR", 450, 150, 300, "CONVERT_TO_LOAN", "Excess sample"),
            ),
            instructions=(
                "Use this template as a bulk-entry reference for ticket records.",
                "excess_handling must be SELF_PAID, SELF_PAID_FULL, COMPANY_PAID, "
                "CONVERT_TO_LOAN, or ENTITLEMENT_AMOUNT.",
                "Create tickets individually in the Tickets screen or via API.",
            ),
        ),
        "loans": ImportTemplateSpec(
            title="Loan Register Template",
            sheet_name="Loans",
            columns=(
                "employee_code",
                "principal",
                "annual_rate",
                "installments",
                "first_due_date",
                "notes",
            ),
            sample_rows=(
                ("EMP002", 250, 0.05, 12, today, "Airfare excess recovery"),
            ),
            instructions=(
                "Use employee_code values from Employee Master.",
                "annual_rate is decimal (0.05 = 5%).",
                "Loans are normally created from ticket excess conversion.",
            ),
        ),
        "ess-requests": ImportTemplateSpec(
            title="ESS Request Template",
            sheet_name="ESS Requests",
            columns=(
                "employee_code",
                "request_type",
                "travel_date",
                "origin_code",
                "destination_code",
                "notes",
            ),
            sample_rows=(
                ("EMP001", "airfare", today, "BAH", "DXB", "Annual leave travel"),
                ("EMP001", "ticket", today, "BAH", "CAI", "Family visit"),
            ),
            instructions=(
                "request_type must be airfare, ticket, or loan.",
                "Submit requests individually in Employee Self Service.",
            ),
        ),
        "lookups": ImportTemplateSpec(
            title="Lookup Values Template",
            sheet_name="Lookups",
            columns=("lookup_type", "code", "name"),
            sample_rows=(
                ("departments", "FIN", "Finance"),
                ("pay_groups", "PG1", "Pay Group 1"),
                ("repair_centers", "HQ", "Head Office"),
            ),
            instructions=(
                "lookup_type examples: departments, emp_departments, pay_groups, repair_centers.",
                "Add lookup values in Administration or via API.",
            ),
        ),
        "entitlement-rates": ImportTemplateSpec(
            title="Entitlement Rate Template",
            sheet_name="Entitlement Rates",
            columns=(
                "scope_type",
                "scope_id",
                "amount",
                "effective_from",
                "effective_to",
                "cap_amount",
            ),
            sample_rows=(
                ("global", "", 150, f"{year}-01-01", "", 150),
                ("company", "DEFAULT", 180, f"{year}-01-01", "", 180),
                ("pay_group", "PG1", 150, f"{year}-01-01", "", 150),
                ("employee", "EMP001", 200, f"{year}-06-01", "", 200),
            ),
            instructions=(
                "scope_type must be global, company, pay_group, or employee.",
                "Leave effective_to blank for open-ended rates.",
                "Allocation resolves employee → pay group → company → global on the ticket date.",
            ),
        ),
        "entitlement-preview": ImportTemplateSpec(
            title="Entitlement Preview Template",
            sheet_name="Entitlement Preview",
            columns=(
                "scenario",
                "target_date",
                "allocation_year",
                "opening_days",
                "paid_days",
                "maximum_payout",
                "join_date",
                "previous_allocation_date",
                "current_working_days",
                "carry_forward_cap",
            ),
            sample_rows=(
                (
                    "existing",
                    today,
                    year,
                    20,
                    0,
                    150,
                    "",
                    "",
                    360,
                    30,
                ),
            ),
            instructions=(
                "scenario: existing, new_joiner, mid_year_allocation, carry_forward.",
                "Use the Airfare Allocation screen to calculate entitlement and issue tickets.",
            ),
        ),
        "allocation-preview": ImportTemplateSpec(
            title="Allocation Engine Template",
            sheet_name="Allocation Preview",
            columns=(
                "employee_code",
                "as_of_date",
                "date_of_joining",
                "last_ticket_date",
                "opening_balance_days",
                "opening_balance_amount",
                "requested_ticket_amount",
                "excess_option",
                "tenure_months",
            ),
            sample_rows=(
                ("EMP001", today, "2024-01-15", "", 20, 40, 180, "LOAN", 6),
            ),
            instructions=(
                "ATLAS 30/360 engine: daily rate = max payout / 60.",
                "excess_option: LOAN, COMPANY_PAID, SELF_PAID, or ENTITLEMENT_AMOUNT.",
                "Use the Airfare Allocation screen for live entitlement review, preview and issue.",
            ),
        ),
        "report-employee-master": ImportTemplateSpec(
            title="Employee Master Report",
            sheet_name="Employee Master",
            columns=("Code", "Employee", "Department", "Branch", "Join date", "Email", "Status"),
            sample_rows=(("EMP001", "Jane Doe", "Finance", "HQ", "2024-01-15", "jane@example.com", "Active"),),
            instructions=("Export live data from Reports → Employee Master → Excel.",),
        ),
        "report-opening-balances": ImportTemplateSpec(
            title="Opening Balances Report",
            sheet_name="Opening Balances",
            columns=(
                "Employee",
                "Name",
                "Year",
                "Opening days",
                "Paid days",
                "Opening amount",
                "Maximum payout",
            ),
            sample_rows=(("EMP001", "Jane Doe", year, 20, 0, 8.22, 150),),
            instructions=("Export live data from Reports → Opening Balances → Excel.",),
        ),
        "report-entitlements": ImportTemplateSpec(
            title="Entitlement Rates Report",
            sheet_name="Entitlements",
            columns=("Scope", "Scope ID", "Amount", "Effective from", "Effective to", "Cap"),
            sample_rows=(("global", "", 150, f"{year}-01-01", "", 150),),
            instructions=("Export live entitlement rates from Reports → Entitlement Rates.",),
        ),
        "report-ticket-register": ImportTemplateSpec(
            title="Travel Summary Report",
            sheet_name="Travel Summary",
            columns=(
                "Sub Section",
                "Emp Code",
                "Employee Name",
                "Trip type",
                "Travel date",
                "Leave end date",
                "Duration",
                "Leave status",
                "Return / cancel on",
                "Application status",
            ),
            sample_rows=(
                (
                    "Plant A",
                    "EMP001",
                    "Sample Employee",
                    "Round trip",
                    today,
                    today,
                    14,
                    "Returned",
                    today,
                    "paid",
                ),
            ),
            instructions=(
                "Export live leave desk from Reports → Travel Summary "
                "(API report key: ticket-register). "
                "Duration = inclusive days travel date → leave end. "
                "Trip type after name; Status last. "
                "One-way purpose fills Leave end date (Cancellation / Return booked later).",
            ),
        ),
        "report-travel-summary": ImportTemplateSpec(
            title="New Ticket (Pending) Report",
            sheet_name="New Ticket Pending",
            columns=(
                "Sub Section",
                "Emp Code",
                "Employee Name",
                "Trip type",
                "Travel date",
                "Leave end date",
                "Duration",
                "Leave status",
                "Application status",
            ),
            sample_rows=(
                (
                    "Plant A",
                    "EMP001",
                    "Sample Employee",
                    "One way",
                    today,
                    "Cancellation",
                    "",
                    "",
                    "submitted",
                ),
                (
                    "Plant B",
                    "EMP002",
                    "Pending Round Trip",
                    "Round trip",
                    today,
                    today,
                    14,
                    "Upcoming",
                    "approved",
                ),
            ),
            instructions=(
                "Export from Reports → New Ticket (Pending) "
                "(API report key: travel-summary). "
                "Same columns as Travel Summary except Return / cancel on. "
                "Shows Waiting for approval (submitted), Waiting for payment "
                "(approved), and Rejected with upcoming travel only. "
                "Duration = travel date → leave end. Status last.",
            ),
        ),
        "report-ticket-cost": ImportTemplateSpec(
            title="Ticket Cost Report",
            sheet_name="Ticket Cost",
            columns=(
                "Emp Code",
                "Employee Name",
                "Ticket amount",
                "Total available fund",
                "Payment option",
                "Loan amount",
                "Employee pays (cash)",
                "Company pays",
                "Airfare balance deduction",
                "Net amount",
            ),
            sample_rows=(
                (
                    "EMP001",
                    "Sample Employee",
                    250.000,
                    200.000,
                    "Make loan",
                    50.000,
                    0.000,
                    0.000,
                    200.000,
                    200.000,
                ),
            ),
            instructions=(
                "Export live ticket costs from Reports → Ticket Cost. "
                "Airfare balance deduction then Net amount (last) match Allocation → Settlement "
                "(Net = deduction + company pays). "
                "Loan is EMI recovery, not cash at the counter.",
            ),
        ),
        "report-loan-outstanding": ImportTemplateSpec(
            title="Loan Outstanding Report",
            sheet_name="Loan Outstanding",
            columns=(
                "Employee Code",
                "Employee Name",
                "Department",
                "Sub Section",
                "Principal",
                "Outstanding",
                "Monthly installment",
                "Installments",
                "Status",
                "Repayment basis",
                "Remaining installments",
                "Last installment",
                "End date",
            ),
            sample_rows=(
                ("EMP002", "Sample Employee", "Ops", "Plant A", 250, 180, 25, 10, "active", "Fixed EMI", 8, 25, today),
            ),
            instructions=("Export live loan balances from Reports → Loan Outstanding.",),
        ),
        "report-excess-recovery": ImportTemplateSpec(
            title="Excess Recovery Report",
            sheet_name="Excess Recovery",
            columns=(
                "Travel date",
                "Employee",
                "Route",
                "Ticket cost",
                "Entitlement",
                "Excess",
                "Status",
            ),
            sample_rows=((today, "EMP002", "BAH-LHR", 450, 150, 300, "approved"),),
            instructions=("Export live excess recovery rows from Reports → Excess Recovery.",),
        ),
        "report-loan-statement": ImportTemplateSpec(
            title="Loan Statement Report",
            sheet_name="Loan Statement",
            columns=(
                "Employee",
                "Loan ID",
                "Date",
                "Description",
                "Debit",
                "Credit",
                "Installment #",
                "Due date",
                "Principal",
                "Interest",
                "Payment",
                "Outstanding",
            ),
            sample_rows=(
                (
                    "EMP002",
                    "loan-sample",
                    today,
                    "Loan opened",
                    250,
                    0,
                    "",
                    today,
                    250,
                    0,
                    0,
                    250,
                ),
                (
                    "EMP002",
                    "loan-sample",
                    today,
                    "EMI 1",
                    21.5,
                    0,
                    1,
                    today,
                    20.42,
                    1.08,
                    21.5,
                    229.58,
                ),
            ),
            instructions=(
                "Export the live loan statement from Reports → Loan Statement.",
                "Debit is the installment due; Credit is a posted recovery payment.",
            ),
        ),
    }


def list_import_templates() -> tuple[str, ...]:
    """Return supported workbook template identifiers."""
    return tuple(_template_specs(DEFAULT_TEMPLATE_COMPANY_ID))


def build_import_template(template_id: str, *, company_id: str = DEFAULT_TEMPLATE_COMPANY_ID) -> bytes:
    """Build a styled import/report template workbook with sample rows and instructions."""
    specs = _template_specs(company_id)
    if template_id not in specs:
        supported = ", ".join(sorted(specs))
        raise ValueError(f"Unknown template '{template_id}'. Supported templates: {supported}.")
    spec = specs[template_id]
    workbook = Workbook()
    data_sheet = workbook.active
    assert data_sheet is not None
    data_sheet.title = spec.sheet_name[:31]
    data_sheet.append(list(spec.columns))
    for cell in data_sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    for row in spec.sample_rows:
        values = [
            f"'{value}" if isinstance(value, str) and value[:1] in {"=", "+", "-", "@"} else value
            for value in row
        ]
        data_sheet.append(values)
    data_sheet.freeze_panes = "A2"
    data_sheet.auto_filter.ref = data_sheet.dimensions
    for column_number, column_cells in enumerate(data_sheet.columns, start=1):
        width = min(50, max(12, *(len(str(cell.value or "")) + 2 for cell in column_cells)))
        data_sheet.column_dimensions[get_column_letter(column_number)].width = width

    guide = workbook.create_sheet("Instructions")
    guide.append(["HCM Airfare Template"])
    guide.append([spec.title])
    guide.append([f"Generated {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}"])
    guide.append([])
    for line in spec.instructions:
        guide.append([line])
    guide.column_dimensions["A"].width = 100
    for row in guide.iter_rows(min_row=1, max_row=1):
        for cell in row:
            cell.font = Font(bold=True, size=14, color="1F4E78")

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _pdf_col_key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(header or "").lower())


def _pdf_col_weight(header: str) -> float:
    """Proportional width: long text columns get more space (prevents overlap)."""
    key = _pdf_col_key(header)
    if key in {"name", "employee", "reportingto", "department"}:
        return 2.4
    if key in {"nationality", "status", "shift", "shiftname"}:
        return 1.45
    # Date must fit DD-MM-YYYY on one line (operator: last digit wrapped).
    if key == "date":
        return 1.75
    if key in {"code", "day", "timein", "timeout", "late", "in", "out"}:
        return 1.15
    return 1.3


def _pdf_nowrap_col(header: str) -> bool:
    """Compact fields that must never soft-wrap mid-token (esp. Date)."""
    return _pdf_col_key(header) in {
        "date",
        "day",
        "code",
        "timein",
        "timeout",
        "late",
        "in",
        "out",
    }


def _pdf_min_col_width(header: str, font_size: float) -> float:
    """Minimum points so sample values fit without wrapping."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    key = _pdf_col_key(header)
    samples = {
        # Slash form — no hyphen wrap; pad for L/R cell padding.
        "date": "00/00/0000",
        "day": "Wed",
        "code": "000000",
        "timein": "00:00",
        "timeout": "00:00",
        "late": "00:00",
        "in": "00:00",
        "out": "00:00",
    }
    sample = samples.get(key)
    if not sample:
        return 0.0
    # L/R pad 4+4 on table + safety; Date must never wrap the final digit.
    pad = 32.0 if key == "date" else 12.0
    body = float(stringWidth(sample, "Helvetica", font_size) + pad)
    hdr = float(stringWidth(str(header or ""), "Helvetica-Bold", font_size) + pad)
    return max(body, hdr)


def _pdf_fit_col_widths(columns: Sequence[str], usable: float, font_size: float) -> list[float]:
    """Proportional widths with hard mins; Date reserved first (never stolen).

    Research escape from wrap loop (ReportLab docs + operator PDFs): proportional
    layout kept crushing Date below ``stringWidth(dd/mm/yyyy)``, so Paragraphs
    (and even tight strings) wrapped the last digit. Algorithm:
    1) lock nowrap mins (esp. Date),
    2) distribute remaining width to flexible columns only,
    3) re-assert mins.
    """
    n = len(columns)
    if n == 0:
        return []
    mins = [_pdf_min_col_width(c, font_size) for c in columns]
    weights = [_pdf_col_weight(c) for c in columns]
    # Reserve locked mins first.
    locked = sum(mins)
    remaining = max(0.0, usable - locked)
    flex_w = [
        (weights[i] if not mins[i] else max(0.15, weights[i] * 0.35))
        for i in range(n)
    ]
    wsum = sum(flex_w) or 1.0
    widths = [mins[i] + remaining * (flex_w[i] / wsum) for i in range(n)]
    # Final guard: Date/Day/Code never below min.
    for i, mn in enumerate(mins):
        if mn and widths[i] < mn:
            widths[i] = mn
    # If still over page, shrink only non-min columns.
    for _ in range(6):
        total = sum(widths)
        if total <= usable + 0.01:
            break
        overflow = total - usable
        flex_idx = [i for i, mn in enumerate(mins) if widths[i] > (mn or 12.0) + 0.5]
        if not flex_idx:
            break
        flex_sum = sum(widths[i] - (mins[i] or 12.0) for i in flex_idx) or 1.0
        for i in flex_idx:
            room = widths[i] - (mins[i] or 12.0)
            widths[i] = max(mins[i] or 12.0, widths[i] - overflow * (room / flex_sum))
    for i, mn in enumerate(mins):
        if mn and widths[i] < mn:
            widths[i] = mn
    return widths


def _pdf_date_cell_text(value: Any) -> str:
    """Date for PDF cells: slash form (no hyphen wrap points) + single-line contract.

    Operator screenshots showed ``15-09-202`` / ``6`` when ReportLab Paragraphs
    wrapped on ``-``. Plain ``dd/mm/yyyy`` removes break opportunities and matches
    caption dates. Legacy ``dd-mm-yyyy`` inputs are normalized.
    """
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    # Normalize NB hyphen then ASCII hyphen to slash.
    text = text.replace("\u2011", "-").replace("–", "-").replace("—", "-")
    m = re.fullmatch(r"(\d{2})-(\d{2})-(\d{4})", text)
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return text.replace("-", "/")


class _OneLineText(Flowable):
    """Table cell that always occupies one text line (never grows for wrap)."""

    def __init__(self, text: str, *, font_name: str = "Helvetica", font_size: float = 9) -> None:
        super().__init__()
        self.text = text or ""
        self.font_name = font_name
        self.font_size = font_size
        self._height = font_size + 3

    def wrap(self, availWidth: float, availHeight: float) -> tuple[float, float]:  # noqa: N803
        self.width = max(0.0, float(availWidth))
        self.height = self._height
        return self.width, self.height

    def draw(self) -> None:
        self.canv.setFont(self.font_name, self.font_size)
        # Baseline slightly above bottom; clip visually to cell — never wrap.
        self.canv.drawString(0, 1.5, self.text)


def build_pdf_report(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    company_name: str = "HCM Airfare Management",
    generated_at: datetime | None = None,
    subtitle: str | None = None,
    row_kinds: Sequence[str] | None = None,
) -> bytes:
    """Render a letterheaded, paginated landscape PDF report.

    Date cells use ``dd/mm/yyyy`` via ReportLab ``Preformatted`` (no wrap/split —
    ReportLab userguide ch9) + reserved Date column width so WhatsApp never shows
    ``15-09-202`` / ``6``.
    """
    output = BytesIO()
    timestamp = (
        (generated_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=22 * mm,
        bottomMargin=16 * mm,
        title=title,
        author=company_name,
        creator=PDF_CREATOR,
    )
    styles = getSampleStyleSheet()
    n_cols = max(1, len(columns))
    # Bigger readable type; wrap keeps cells from overlapping neighbors
    # Muster roll grids carry one column per day (up to 38 columns).
    body_size = 9 if n_cols <= 12 else 8 if n_cols <= 20 else 6
    head_size = body_size
    leading = body_size + 2
    header_style = ParagraphStyle(
        "pdf_hdr",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=head_size,
        leading=leading,
        textColor=colors.white,
        alignment=TA_LEFT,
        splitLongWords=0,
        wordWrap="LTR",
    )
    cell_style = ParagraphStyle(
        "pdf_cell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=body_size,
        leading=leading,
        textColor=colors.HexColor("#1A2332"),
        alignment=TA_LEFT,
        splitLongWords=1,
        wordWrap="LTR",
    )
    # Financial convention: numeric columns right-aligned so digits line up.
    cell_style_num = ParagraphStyle(
        "pdf_cell_num",
        parent=cell_style,
        alignment=TA_RIGHT,
    )
    pre_body = ParagraphStyle(
        "pdf_pre_body",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=body_size,
        leading=leading,
        textColor=colors.HexColor("#1A2332"),
    )
    pre_hdr = ParagraphStyle(
        "pdf_pre_hdr",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=head_size,
        leading=leading,
        textColor=colors.white,
    )

    def _cell(value: Any, *, header: bool = False, numeric: bool = False) -> Paragraph:
        text = _xml_escape(str(value if value is not None else "")).replace("\n", "<br/>")
        style = header_style if header else (cell_style_num if numeric else cell_style)
        return Paragraph(text or "&nbsp;", style)

    def _pre(text: str, *, header: bool = False) -> Preformatted:
        # Preformatted: no wrapping / line splitting (ReportLab research escape).
        return Preformatted(text or " ", pre_hdr if header else pre_body)

    def _header_cell(col: str) -> Any:
        if _pdf_nowrap_col(col):
            return _pre(str(col), header=True)
        return _cell(col, header=True)

    def _body_cell(col: str, value: Any, *, numeric: bool = False) -> Any:
        raw = "" if value is None else str(value)
        if _pdf_col_key(col) == "date":
            return _pre(_pdf_date_cell_text(raw))
        if _pdf_nowrap_col(col):
            return _pre(raw)
        return _cell(raw, numeric=numeric)

    data: list[list[Any]] = [[_header_cell(c) for c in columns]]
    row_list = list(rows)
    status_col_indexes = {i for i, c in enumerate(columns) if _is_status_column(c)}
    status_cell_styles: list[tuple[int, int, str, str]] = []  # (col, row, fill, font)
    numeric_cols: list[bool] = []
    for idx in range(n_cols):
        col_vals = [row[idx] for row in row_list if idx < len(row) and row[idx] not in (None, "")]
        numeric_cols.append(
            bool(col_vals)
            and all(
                isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)
                for v in col_vals
            )
        )
    totals_row_idx = 0
    if row_list and len(row_list[-1]) and str(row_list[-1][0]).strip() == "Total":
        totals_row_idx = len(data) + len(row_list) - 1
    if not row_list:
        data.append([_body_cell(columns[i], "No records" if i == 0 else "") for i in range(n_cols)])
    else:
        for row in row_list:
            vals = list(row)
            if len(vals) < n_cols:
                vals = vals + [""] * (n_cols - len(vals))
            pdf_row: list[Any] = []
            table_row_idx = len(data)
            for i in range(n_cols):
                if i in status_col_indexes:
                    tone = _status_tone_for(vals[i])
                    if tone is not None:
                        fill_hex, font_hex = tone
                        status_style = ParagraphStyle(
                            f"pdf_status_{table_row_idx}_{i}",
                            parent=cell_style,
                            fontName="Helvetica-Bold",
                            textColor=colors.HexColor(f"#{font_hex}"),
                        )
                        text = _xml_escape(str(vals[i] if vals[i] is not None else "")).replace(
                            "\n", "<br/>"
                        )
                        pdf_row.append(Paragraph(text or "&nbsp;", status_style))
                        status_cell_styles.append((i, table_row_idx, fill_hex, font_hex))
                        continue
                pdf_row.append(_body_cell(columns[i], vals[i], numeric=numeric_cols[i]))
            data.append(pdf_row)

    page_w, _page_h = landscape(A4)
    usable = page_w - document.leftMargin - document.rightMargin
    col_widths = _pdf_fit_col_widths(columns, usable, body_size)
    style_commands: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), head_size),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), body_size),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6F9")]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    # Status tones after ROWBACKGROUNDS so fills win over zebra striping.
    for col_i, row_i, fill_hex, _font_hex in status_cell_styles:
        style_commands.append(
            ("BACKGROUND", (col_i, row_i), (col_i, row_i), colors.HexColor(f"#{fill_hex}"))
        )
    if totals_row_idx:
        # Totals row: bold, soft band, rule above (single-rule convention).
        style_commands += [
            ("FONTNAME", (0, totals_row_idx), (-1, totals_row_idx), "Helvetica-Bold"),
            ("BACKGROUND", (0, totals_row_idx), (-1, totals_row_idx), colors.HexColor("#E8EEF5")),
            ("LINEABOVE", (0, totals_row_idx), (-1, totals_row_idx), 0.75, colors.HexColor("#1F4E78")),
        ]
    if row_kinds and row_list:
        for offset, kind in enumerate(row_kinds, start=1):
            if kind == "group":
                style_commands += [
                    ("SPAN", (0, offset), (-1, offset)),
                    ("FONTNAME", (0, offset), (-1, offset), "Helvetica-Bold"),
                    ("BACKGROUND", (0, offset), (-1, offset), colors.HexColor("#DCE6F1")),
                ]
            elif kind in {"subtotal", "total"}:
                style_commands += [
                    ("FONTNAME", (0, offset), (-1, offset), "Helvetica-Bold"),
                    ("BACKGROUND", (0, offset), (-1, offset), colors.HexColor("#E8EEF5")),
                    ("LINEABOVE", (0, offset), (-1, offset), 0.75, colors.HexColor("#1F4E78")),
                ]
    table = Table(data, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle(style_commands))

    def _letterhead(canvas: Any, doc: Any) -> None:  # noqa: ANN401
        canvas.saveState()
        width, height = landscape(A4)
        canvas.setFillColor(colors.HexColor("#1F4E78"))
        canvas.rect(0, height - 18 * mm, width, 18 * mm, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawString(12 * mm, height - 11 * mm, company_name)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width - 12 * mm, height - 11 * mm, title)
        canvas.setFillColor(colors.HexColor("#526579"))
        canvas.setFont("Helvetica", 8)
        canvas.drawString(12 * mm, 8 * mm, f"Generated {timestamp}")
        canvas.drawRightString(width - 12 * mm, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()

    story: list[Any] = [Paragraph(title, styles["Title"])]
    if subtitle:
        # Filter echo band (SSRS/Power BI convention: parameters printed under title).
        subtitle_style = ParagraphStyle(
            "pdf_subtitle",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#526579"),
        )
        story.append(Paragraph(_xml_escape(subtitle), subtitle_style))
    story += [Spacer(1, 4 * mm), table]
    document.build(
        story,
        onFirstPage=_letterhead,
        onLaterPages=_letterhead,
    )
    return output.getvalue()


def _fmt_money(value: Any, *, currency: str = "") -> str:
    """Format a decimal-like value for print forms (ASCII-safe)."""
    if value is None or value == "":
        return "-"
    try:
        amount = f"{Decimal(str(value)):,.2f}"
    except Exception:
        return str(value)
    code = (currency or "").strip().upper()
    return f"{code} {amount}" if code else amount


def _fmt_date(value: Any) -> str:
    """Format ISO or date values as DD/MM/YYYY for print forms."""
    if value is None or value == "":
        return "-"
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.strftime("%d/%m/%Y")
    text_value = str(value)
    try:
        return date.fromisoformat(text_value[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return text_value


def _fmt_text(value: Any, *, fallback: str = "-") -> str:
    """Normalize blank print values to a dash."""
    if value is None:
        return fallback
    text_value = str(value).strip()
    return text_value if text_value else fallback


def _draw_kv(
    canvas: Any,
    y: float,
    label: str,
    value: Any,
    *,
    label_x: float,
    value_x: float,
) -> None:
    """Draw a compact HCM label/value pair."""
    canvas.setFillColor(colors.HexColor("#526579"))
    canvas.setFont("Helvetica", 8)
    canvas.drawString(label_x, y, label)
    canvas.setFillColor(colors.HexColor("#1A2332"))
    canvas.setFont("Helvetica-Bold", 8)
    canvas.drawString(value_x, y, _fmt_text(value)[:46])


def _section_title(canvas: Any, y: float, title: str, width: float) -> float:
    """Draw a section band and return baseline Y below it."""
    canvas.setFillColor(colors.HexColor("#E8EEF5"))
    canvas.roundRect(36, y - 4, width - 72, 18, 3, fill=1, stroke=0)
    canvas.setFillColor(colors.HexColor("#1F4E78"))
    canvas.setFont("Helvetica-Bold", 8)
    canvas.drawString(44, y + 1, title.upper())
    return y - 22


def build_allocation_print_pdf(
    data: Mapping[str, Any],
    *,
    company_name: str = "Atlas Aluminum",
    company_name_ar: str = "",
    company_cr: str = "",
    company_address: str = "",
    currency: str = "BHD",
    prepared_by: str = "",
    generated_at: datetime | None = None,
    logo_path: str | Path | None = None,
    logo_bytes: bytes | None = None,
) -> bytes:
    """Render a professional one-page A4 airfare allocation slip from MSSQL data.

    Layout follows HR travel-authorization practice: letterhead, document control,
    employee identity, trip/settlement cost breakdown, entitlement ledger, and
    Prepared / Reviewed / Approved signature blocks.
    """
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas as pdf_canvas

    output = BytesIO()
    width, height = A4
    stamp = (generated_at or datetime.now(UTC)).astimezone()
    page = pdf_canvas.Canvas(output, pagesize=A4)
    page.setTitle("Airfare Allocation")
    page.setAuthor(company_name)

    navy = colors.HexColor("#1F4E78")
    slate = colors.HexColor("#526579")
    ink = colors.HexColor("#1A2332")
    line = colors.HexColor("#D5DEE8")
    soft = colors.HexColor("#F4F7FB")
    accent = colors.HexColor("#0E7C66")
    currency_code = (currency or "BHD").strip().upper() or "BHD"

    def money(value: Any) -> str:
        return _fmt_money(value, currency=currency_code)

    # Letterhead — logo from MSSQL bytes or uploaded branding file
    text_x = 28.0
    logo_drawn = False
    if logo_bytes:
        try:
            page.drawImage(
                ImageReader(BytesIO(logo_bytes)),
                28,
                height - 58,
                width=48,
                height=48,
                preserveAspectRatio=True,
                mask="auto",
            )
            logo_drawn = True
        except Exception:
            logo_drawn = False
    if not logo_drawn:
        logo = Path(logo_path) if logo_path else None
        if logo is not None and logo.exists():
            page.drawImage(
                str(logo),
                28,
                height - 58,
                width=48,
                height=48,
                preserveAspectRatio=True,
                mask="auto",
            )
            logo_drawn = True
    if logo_drawn:
        text_x = 88.0

    display_name = (company_name or "").strip() or "Company"
    page.setFillColor(ink)
    page.setFont("Helvetica-Bold", 13)
    page.drawString(text_x, height - 26, display_name)
    page.setFillColor(slate)
    page.setFont("Helvetica", 7.5)
    letterhead_bits = ["HCM Airfare Management"]
    if company_cr:
        letterhead_bits.append(f"CR {company_cr}")
    page.drawString(text_x, height - 38, "  |  ".join(letterhead_bits))
    if company_address:
        page.setFont("Helvetica", 7)
        page.drawString(text_x, height - 50, company_address[:78])
    elif company_name_ar:
        page.setFont("Helvetica", 7.5)
        page.drawString(text_x, height - 50, company_name_ar)

    page.setFillColor(ink)
    page.setFont("Helvetica-Bold", 14)
    page.drawRightString(width - 28, height - 26, "Airfare Allocation")
    page.setFont("Helvetica", 8)
    page.setFillColor(slate)
    subtitle = _fmt_text(data.get("scenario") or "Ticket Settlement").replace("_", " ").title()
    page.drawRightString(width - 28, height - 40, subtitle)
    page.drawRightString(width - 28, height - 52, f"Currency: {currency_code}")

    page.setStrokeColor(navy)
    page.setLineWidth(1.8)
    page.line(28, height - 62, width - 28, height - 62)

    # Document control strip
    page.setFillColor(soft)
    page.rect(0, height - 98, width, 36, fill=1, stroke=0)
    page.setStrokeColor(line)
    page.setLineWidth(0.6)
    page.line(0, height - 98, width, height - 98)

    doc_no = _fmt_text(data.get("ticket_code") or data.get("document_number"))
    as_of = _fmt_date(data.get("as_of_date") or stamp.date())
    travel = _fmt_date(data.get("travel_date") or data.get("as_of_date"))
    status = _fmt_text(data.get("status") or "APPROVED").upper()
    page.setFillColor(slate)
    page.setFont("Helvetica", 7)
    page.drawString(28, height - 76, "Document No.")
    page.drawString(128, height - 76, "Travel Date")
    page.drawString(228, height - 76, "As of Date")
    page.drawString(328, height - 76, "Status")
    page.drawString(428, height - 76, "Generated")
    page.setFillColor(ink)
    page.setFont("Helvetica-Bold", 9)
    page.drawString(28, height - 90, doc_no)
    page.drawString(128, height - 90, travel)
    page.drawString(228, height - 90, as_of)
    page.setFillColor(accent if status in {"APPROVED", "PAID"} else navy)
    page.drawString(328, height - 90, status)
    page.setFillColor(ink)
    page.drawString(428, height - 90, stamp.strftime("%d/%m/%Y %H:%M"))

    entitlement_amount = (
        data.get("entitlement_amount")
        or data.get("final_entitlement_amount")
        or data.get("airfare_entitlement_amount")
    )
    ticket_amount = data.get("ticket_cost") or data.get("requested_ticket_amount")
    origin = _fmt_text(data.get("origin_code")).upper()
    destination = _fmt_text(data.get("destination_code")).upper()
    route = f"{origin} → {destination}" if origin != "-" and destination != "-" else "-"

    excess_option = _fmt_text(
        data.get("excess_option") or data.get("excess_handling"), fallback="SELF_PAID"
    )
    loan_label = _fmt_text(data.get("loan_code"), fallback="")
    if not loan_label or loan_label == "-":
        tenure = data.get("tenure_months")
        if str(excess_option).upper() in {"CONVERT_TO_LOAN", "LOAN"} and tenure:
            loan_label = f"{tenure} mo · {money(data.get('excess_cost') or data.get('emi'))}"
        else:
            loan_label = money(data.get("emi")) if data.get("emi") not in (None, "") else "-"

    y = height - 120
    y = _section_title(page, y, "1. Employee Information", width)

    employee_left = [
        ("Employee ID", data.get("employee_code")),
        ("Employee Name", data.get("employee_name") or data.get("full_name")),
        ("Date of Joining", _fmt_date(data.get("join_date") or data.get("date_of_joining"))),
        ("Department", data.get("department")),
        ("Designation", data.get("designation")),
    ]
    employee_right = [
        ("Nationality", data.get("nationality")),
        ("Location", data.get("branch") or data.get("location")),
        ("Pay Group", data.get("pay_group")),
        ("Reporting To", data.get("reporting_officer") or data.get("reporting_to")),
        ("Email", data.get("email")),
    ]
    for index in range(max(len(employee_left), len(employee_right))):
        row_y = y - index * 13
        if index < len(employee_left):
            _draw_kv(
                page,
                row_y,
                employee_left[index][0],
                employee_left[index][1],
                label_x=44,
                value_x=140,
            )
        if index < len(employee_right):
            _draw_kv(
                page,
                row_y,
                employee_right[index][0],
                employee_right[index][1],
                label_x=310,
                value_x=400,
            )
    y = y - max(len(employee_left), len(employee_right)) * 13 - 14

    y = _section_title(page, y, "2. Ticket & Entitlement", width)

    page.setFillColor(colors.HexColor("#E8F6F1"))
    page.roundRect(36, y - 30, width - 72, 38, 4, fill=1, stroke=0)
    page.setStrokeColor(accent)
    page.setLineWidth(1.2)
    page.roundRect(36, y - 30, width - 72, 38, 4, fill=0, stroke=1)
    page.setFillColor(slate)
    page.setFont("Helvetica", 7)
    page.drawString(48, y - 6, "ENTITLEMENT AMOUNT")
    page.setFillColor(accent)
    page.setFont("Helvetica-Bold", 14)
    page.drawString(48, y - 24, money(entitlement_amount))
    page.setFillColor(slate)
    page.setFont("Helvetica", 7)
    page.drawString(230, y - 6, "TICKET AMOUNT")
    page.setFillColor(ink)
    page.setFont("Helvetica-Bold", 12)
    page.drawString(230, y - 24, money(ticket_amount))
    page.setFillColor(slate)
    page.setFont("Helvetica", 7)
    page.drawString(400, y - 6, "ROUTE")
    page.setFillColor(ink)
    page.setFont("Helvetica-Bold", 11)
    page.drawString(400, y - 24, route)
    y -= 46

    ticket_left = [
        ("Origin", origin),
        ("Destination", destination),
        ("Travel Date", travel),
        ("Rate Source", data.get("rate_source")),
        ("Per-day Rate", money(data.get("per_day_rate") or data.get("daily_rate"))),
        (
            "Maximum Payout",
            money(
                data.get("maximum_payout")
                or data.get("max_payout")
                or data.get("airfare_rate")
            ),
        ),
    ]
    _opt = str(excess_option or "").upper()
    _full_self = _opt in {"SELF_PAID_FULL", "EMPLOYEE_FULL"}
    _self_or_loan = _opt in {"SELF_PAID", "CONVERT_TO_LOAN", "LOAN"}
    _company_paid = _opt == "COMPANY_PAID"
    _entitlement_opt = _opt == "ENTITLEMENT_AMOUNT"
    _ticket_amt = data.get("ticket_cost") or data.get("requested_ticket_amount") or Decimal("0")
    _drawn = data.get("entitlement") or data.get("final_entitlement_amount") or Decimal("0")
    try:
        _ticket_d = Decimal(str(_ticket_amt))
        _drawn_d = Decimal(str(_drawn))
    except Exception:
        _ticket_d = Decimal("0")
        _drawn_d = Decimal("0")
    _gap = max(Decimal("0"), _ticket_d - _drawn_d)
    if _full_self or _self_or_loan:
        _company = Decimal("0")
    elif _company_paid:
        _company = _ticket_d
    elif _entitlement_opt:
        _company = _gap  # Settlement Company pays = top-up
    else:
        _company = data.get("company_payout") or data.get("company_paid")
    if _full_self:
        _employee = _ticket_d
    elif _self_or_loan:
        _employee = _gap
    elif _company_paid or _entitlement_opt:
        _employee = Decimal("0")
    else:
        _employee = data.get("employee_payable")
    _excess = (
        Decimal("0")
        if _full_self or _self_or_loan or _company_paid or _entitlement_opt
        else data.get("excess_cost")
    )
    ticket_right = [
        ("Company Payout", money(_company)),
        ("Employee Payable", money(_employee)),
        ("Excess", money(_excess)),
        ("Excess Option", excess_option),
        ("EMI / Loan", loan_label),
        ("Loan Status", data.get("loan_status") or "-"),
    ]
    for index in range(max(len(ticket_left), len(ticket_right))):
        row_y = y - index * 13
        if index < len(ticket_left):
            _draw_kv(
                page,
                row_y,
                ticket_left[index][0],
                ticket_left[index][1],
                label_x=44,
                value_x=150,
            )
        if index < len(ticket_right):
            _draw_kv(
                page,
                row_y,
                ticket_right[index][0],
                ticket_right[index][1],
                label_x=310,
                value_x=420,
            )
    y = y - max(len(ticket_left), len(ticket_right)) * 13 - 10

    notes = _fmt_text(data.get("notes"), fallback="")
    if notes:
        page.setFillColor(slate)
        page.setFont("Helvetica", 8)
        page.drawString(44, y, "Notes")
        page.setFillColor(ink)
        page.setFont("Helvetica", 8)
        page.drawString(90, y, notes[:95])
        y -= 14

    y = _section_title(page, y - 2, "3. Entitlement Balance Summary", width)

    headers = ("Metric", "Opening", "Earned", "Already Paid", "Entitlement", "Ticket")
    values = (
        "Airfare",
        money(data.get("opening_balance_amount")),
        money(data.get("current_year_earned_amount") or data.get("current_year_amount")),
        money(data.get("already_paid_amount")),
        money(entitlement_amount),
        money(ticket_amount),
    )
    table_width = width - 72
    col_w = table_width / len(headers)
    page.setFillColor(navy)
    page.roundRect(36, y - 4, table_width, 18, 2, fill=1, stroke=0)
    page.setFillColor(colors.white)
    page.setFont("Helvetica-Bold", 7)
    for index, header in enumerate(headers):
        page.drawString(42 + index * col_w, y + 1, header)
    y -= 18
    page.setFillColor(soft)
    page.rect(36, y - 4, table_width, 18, fill=1, stroke=0)
    page.setStrokeColor(line)
    page.setLineWidth(0.5)
    page.rect(36, y - 4, table_width, 18, fill=0, stroke=1)
    page.setFillColor(ink)
    page.setFont("Helvetica", 7.5)
    for index, value in enumerate(values):
        page.drawString(42 + index * col_w, y + 1, str(value)[:18])
    y -= 28

    # Settlement math strip
    page.setFillColor(colors.HexColor("#EEF3F9"))
    page.roundRect(36, y - 22, table_width, 28, 3, fill=1, stroke=0)
    page.setFillColor(slate)
    page.setFont("Helvetica", 7)
    page.drawString(44, y - 4, "SETTLEMENT")
    page.setFillColor(ink)
    page.setFont("Helvetica-Bold", 8)
    page.drawString(
        44,
        y - 16,
        (
            f"Company {money(_company)}"
            f"   ·   Employee {money(_employee)}"
            f"   ·   Excess {money(_excess)} via {excess_option}"
        )[:108],
    )
    y -= 36

    y = _section_title(page, y, "4. Approvals Remarks", width)
    page.setStrokeColor(line)
    page.setLineWidth(0.7)
    for _ in range(2):
        page.line(44, y, width - 44, y)
        y -= 14

    # Signature blocks (Prepared / Reviewed / Approved)
    prepared = prepared_by or _fmt_text(data.get("prepared_by") or data.get("username"))
    sig_y = 72
    page.setStrokeColor(line)
    page.setLineWidth(0.8)
    for label, name, x in (
        ("Prepared by", prepared, 44),
        ("Reviewed by", "", 230),
        ("Approved by", "", 416),
    ):
        page.line(x, sig_y + 18, x + 120, sig_y + 18)
        page.setFillColor(slate)
        page.setFont("Helvetica", 7)
        page.drawString(x, sig_y + 6, label)
        if name:
            page.setFillColor(ink)
            page.setFont("Helvetica-Bold", 8)
            page.drawString(x, sig_y - 6, str(name)[:28])

    page.setFillColor(slate)
    page.setFont("Helvetica-Oblique", 7)
    page.drawCentredString(
        width / 2,
        42,
        "*** Computer-generated allocation slip — retain with the ticket voucher. ***",
    )

    page.setStrokeColor(navy)
    page.setLineWidth(1.2)
    page.line(28, 30, width - 28, 30)
    page.setFillColor(slate)
    page.setFont("Helvetica", 6.5)
    page.drawCentredString(
        width / 2,
        16,
        (
            f"{display_name}  |  HCM Airfare Management  |  CONFIDENTIAL  |  "
            f"Page 1 of 1  |  {currency_code}"
        ),
    )

    page.showPage()
    page.save()
    return output.getvalue()
