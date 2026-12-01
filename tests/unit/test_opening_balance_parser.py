"""Opening-balance workbook parsing tolerates real-world layouts and rejects bad files clearly."""

from __future__ import annotations

from datetime import UTC, date, datetime
from io import BytesIO

import pytest
from openpyxl import Workbook

from airfare_management.infrastructure.documents import (
    WorkbookError,
    build_import_template,
    parse_opening_balance_workbook,
)


def _workbook(*sheets: tuple[str, list[list[object]]], active: int = 0) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets:
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    workbook.active = active
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_template_parses() -> None:
    """The downloadable template is accepted as-is."""
    content = build_import_template("opening-balances")
    assert isinstance(parse_opening_balance_workbook(content), list)


def test_instructions_sheet_active_and_title_rows() -> None:
    """Header row is found on a non-active sheet below title rows."""
    content = _workbook(
        ("Instructions", [["Fill the Opening Balances sheet"]]),
        (
            "Opening Balances",
            [
                ["Airfare opening balances"],
                [],
                ["Emp Code", "Year", "Opening Days", "Paid Days"],
                [1001.0, 2026.0, 12.5, None],
                [None, None, None, None],
                ["E-7", date(2025, 1, 1), "30", 2],
            ],
        ),
        active=0,
    )
    records = parse_opening_balance_workbook(content)
    assert [r["employee_code"] for r in records] == ["1001", "E-7"]
    assert records[0]["balance_year"] == 2026
    assert records[1]["balance_year"] == 2025
    assert records[0]["_row"] == 4
    assert records[1]["_row"] == 6


def test_alias_priority_and_default_year() -> None:
    """'Code' beats 'Employee' for the code column; a missing year defaults to this year."""
    content = _workbook(
        (
            "Sheet1",
            [
                ["Employee", "Code", "Carry Forward Days", "Rate"],
                ["Jane Doe", "A12", 10, 150],
            ],
        )
    )
    (record,) = parse_opening_balance_workbook(content)
    assert record["employee_code"] == "A12"
    assert record["opening_days"] == 10
    assert record["maximum_payout"] == 150
    assert record["balance_year"] == datetime.now(UTC).year


def test_missing_columns_is_workbook_error() -> None:
    """A sheet without code and days columns gives guidance, not a crash."""
    content = _workbook(("Sheet1", [["Name", "Salary"], ["X", 1]]))
    with pytest.raises(WorkbookError, match="Employee Code and Opening Days"):
        parse_opening_balance_workbook(content)


def test_not_an_xlsx_is_workbook_error() -> None:
    """A renamed .xls or CSV is reported as unreadable."""
    with pytest.raises(WorkbookError, match="not a readable Excel workbook"):
        parse_opening_balance_workbook(b"code,days\n1,2\n")
