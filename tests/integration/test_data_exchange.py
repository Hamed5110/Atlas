"""Generic Excel import / export (``/v1/exchange``) — every screen's spreadsheet contract."""

from __future__ import annotations

from io import BytesIO
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from airfare_management.api.data_exchange import DATASETS, LOOKUP_COLUMNS
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token
from tests.helpers import create_employee

pytestmark = pytest.mark.integration

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _book(headers: list[str], rows: list[list[Any]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    for line in sheet.iter_rows(min_row=2):
        for cell in line:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _rows(data: bytes) -> list[tuple]:
    sheet = load_workbook(BytesIO(data)).worksheets[0]
    return list(sheet.iter_rows(values_only=True))


def _preview(
    client: TestClient, headers: dict[str, str], key: str, data: bytes, mode: str = "upsert"
) -> dict[str, Any]:
    response = client.post(
        f"/v1/exchange/{key}/preview",
        params={"mode": mode},
        headers=headers,
        files={"file": ("upload.xlsx", data, _XLSX)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _commit(
    client: TestClient, headers: dict[str, str], key: str, rows: list[dict], mode: str = "upsert"
) -> dict[str, Any]:
    response = client.post(
        f"/v1/exchange/{key}/commit", headers=headers, json={"rows": rows, "mode": mode}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _token(settings: Settings, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_access_token(uuid4(), set(roles), settings)}"}


def _lookups(client: TestClient, headers: dict[str, str], kind: str) -> list[dict]:
    response = client.get(f"/v1/lookups/{kind}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return body if isinstance(body, list) else body.get("rows", body.get("items", []))


# ------------------------------------------------------------------ catalog / exports


def test_catalog_lists_every_dataset_for_admin(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.get("/v1/exchange", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    keys = {d["key"] for d in body["datasets"]}
    assert keys == set(DATASETS)
    assert {"employees", "opening-balances", "commissions"} <= set(body["legacy"])
    lookups = next(d for d in body["datasets"] if d["key"] == "lookups")
    assert lookups["importable"] is True
    assert lookups["key_columns"] == ["lookup_type", "code"]


def test_catalog_hides_admin_datasets_from_auditor(client: TestClient, settings: Settings) -> None:
    body = client.get("/v1/exchange", headers=_token(settings, "auditor")).json()
    keys = {d["key"] for d in body["datasets"]}
    assert not keys & {"users", "roles", "companies", "audit"}
    assert {"lookups", "tickets", "loans"} <= keys
    assert all(d["importable"] is False for d in body["datasets"])


_MSSQL_ONLY = {"entitlement-rules"}  # table created by migrations, not by model metadata


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(k, marks=pytest.mark.skip(reason="MSSQL-only table"))
        if k in _MSSQL_ONLY
        else k
        for k in sorted(DATASETS)
    ],
)
def test_every_dataset_exports_a_workbook(
    client: TestClient, admin_headers: dict[str, str], key: str
) -> None:
    create_employee(client, admin_headers)
    response = client.get(f"/v1/exchange/{key}/export.xlsx", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == _XLSX
    assert response.headers["x-rows"].isdigit()
    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames[0] == "Data"
    assert "Instructions" in workbook.sheetnames


@pytest.mark.parametrize("key", sorted(k for k, d in DATASETS.items() if d.importable))
def test_template_has_required_headers_and_previews_cleanly(
    client: TestClient, admin_headers: dict[str, str], key: str
) -> None:
    response = client.get(f"/v1/exchange/{key}/template.xlsx", headers=admin_headers)
    assert response.status_code == 200, response.text
    sheet = load_workbook(BytesIO(response.content))["Data"]
    header = [cell.value for cell in sheet[1]]
    assert header == [c.name for c in DATASETS[key].columns]
    for cell, column in zip(sheet[1], DATASETS[key].columns, strict=True):
        assert (cell.fill.fgColor.rgb or "").endswith("C00000") == column.required


def test_export_only_dataset_refuses_template_and_import(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    template = client.get("/v1/exchange/loans/template.xlsx", headers=admin_headers)
    assert template.status_code == 403
    assert "export-only" in template.json()["detail"]
    commit = client.post(
        "/v1/exchange/loans/commit", headers=admin_headers, json={"rows": [{"a": 1}]}
    )
    assert commit.status_code == 403


def test_unknown_dataset_is_404(client: TestClient, admin_headers: dict[str, str]) -> None:
    assert client.get("/v1/exchange/nope/export.xlsx", headers=admin_headers).status_code == 404


def test_users_export_never_contains_password_hashes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    data = client.get("/v1/exchange/users/export.xlsx", headers=admin_headers).content
    header = _rows(data)[0]
    assert not any("password" in str(h).lower() for h in header)


# ------------------------------------------------------------------ lookups round trip


def test_lookup_import_preview_commit_round_trip(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    data = _book(
        ["lookup_type", "code", "name", "active"],
        [["departments", "XFIN", "Finance X", "Yes"], ["Departments", "XOPS", "Ops X", ""]],
    )
    preview = _preview(client, admin_headers, "lookups", data)
    assert preview["summary"] == {
        "total": 2,
        "ready": 2,
        "errors": 0,
        "insert": 2,
        "update": 0,
        "unchanged": 0,
    }
    assert not [r for r in _lookups(client, admin_headers, "departments") if r["code"] == "XFIN"]

    result = _commit(client, admin_headers, "lookups", preview["rows"])
    assert result["committed"] is True and result["imported"] == 2
    codes = {r["code"]: r for r in _lookups(client, admin_headers, "departments")}
    assert codes["XFIN"]["name"] == "Finance X"

    exported = client.get("/v1/exchange/lookups/export.xlsx", headers=admin_headers).content
    again = _preview(client, admin_headers, "lookups", exported)
    mine = [r for r in again["rows"] if r["code"] in {"XFIN", "XOPS"}]
    assert {r["action"] for r in mine} == {"UNCHANGED"}
    assert all(r["selected"] is False for r in mine)

    renamed = _book(["List", "Code", "Name"], [["departments", "xfin", "Finance Renamed"]])
    update = _preview(client, admin_headers, "lookups", renamed)
    assert update["rows"][0]["action"] == "UPDATE"
    assert update["rows"][0]["changes"] == ["name"]
    assert _commit(client, admin_headers, "lookups", update["rows"])["updated"] == 1
    codes = {r["code"]: r for r in _lookups(client, admin_headers, "departments")}
    assert codes["XFIN"]["name"] == "Finance Renamed"


def test_commit_is_all_or_nothing(client: TestClient, admin_headers: dict[str, str]) -> None:
    rows = [
        {"row": 2, "lookup_type": "departments", "code": "GOOD1", "name": "Good"},
        {"row": 3, "lookup_type": "departments", "code": "", "name": "Missing code"},
    ]
    result = _commit(client, admin_headers, "lookups", rows)
    assert result["committed"] is False
    assert result["imported"] == 0
    assert "Nothing was saved" in result["message"]
    assert [r["severity"] for r in result["rows"]] == ["READY", "ERROR"]
    assert not [r for r in _lookups(client, admin_headers, "departments") if r["code"] == "GOOD1"]


def test_duplicate_keys_in_one_file_are_flagged(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    data = _book(
        ["lookup_type", "code", "name"],
        [["departments", "DUP1", "One"], ["departments", "dup1", "Two"]],
    )
    rows = _preview(client, admin_headers, "lookups", data)["rows"]
    assert rows[0]["severity"] == "READY"
    assert rows[1]["severity"] == "ERROR"
    assert "row 2" in rows[1]["message"]


def test_insert_only_and_update_only_modes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    seed = _book(["lookup_type", "code", "name"], [["departments", "MODE1", "Seed"]])
    _commit(
        client, admin_headers, "lookups", _preview(client, admin_headers, "lookups", seed)["rows"]
    )

    data = _book(
        ["lookup_type", "code", "name"],
        [["departments", "MODE1", "Changed"], ["departments", "MODE2", "New"]],
    )
    insert_only = _preview(client, admin_headers, "lookups", data, mode="insert_only")["rows"]
    assert [r["action"] for r in insert_only] == ["UNCHANGED", "INSERT"]
    assert "skipped" in insert_only[0]["message"]

    update_only = _preview(client, admin_headers, "lookups", data, mode="update_only")["rows"]
    assert update_only[0]["action"] == "UPDATE"
    assert update_only[1]["severity"] == "ERROR"


def test_invalid_cells_explain_the_problem(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    data = _book(
        ["lookup_type", "code", "name", "active"],
        [["planets", "P1", "Mars", "maybe"]],
    )
    row = _preview(client, admin_headers, "lookups", data)["rows"][0]
    assert row["severity"] == "ERROR"
    assert "List must be one of" in row["message"]
    assert "Active must be Yes or No" in row["message"]


def test_missing_required_column_and_bad_file_are_rejected(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    missing = _book(["lookup_type", "name"], [["departments", "x"]])
    response = client.post(
        "/v1/exchange/lookups/preview",
        headers=admin_headers,
        files={"file": ("x.xlsx", missing, _XLSX)},
    )
    assert response.status_code in {400, 422}
    assert "code" in response.json()["detail"]
    garbage = client.post(
        "/v1/exchange/lookups/preview",
        headers=admin_headers,
        files={"file": ("x.xlsx", b"not a workbook", _XLSX)},
    )
    assert garbage.status_code in {400, 422}


def test_role_gates_on_import(client: TestClient, settings: Settings) -> None:
    data = _book(["lookup_type", "code", "name"], [["departments", "ROLE1", "Role"]])
    auditor = _token(settings, "auditor")
    response = client.post(
        "/v1/exchange/lookups/preview",
        headers=auditor,
        files={"file": ("x.xlsx", data, _XLSX)},
    )
    assert response.status_code == 403
    assert client.get("/v1/exchange/lookups/export.xlsx", headers=auditor).status_code == 200
    assert client.get("/v1/exchange/users/export.xlsx", headers=auditor).status_code == 403
    finance = _token(settings, "finance")
    assert client.get("/v1/exchange/lookups/template.xlsx", headers=finance).status_code == 403
    assert (
        client.get("/v1/exchange/entitlement-rates/template.xlsx", headers=finance).status_code
        == 200
    )


# ------------------------------------------------------------------ safety


def test_formula_cells_are_exported_as_plain_text(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    payload = '=HYPERLINK("http://evil","x")'
    data = _book(["lookup_type", "code", "name"], [["departments", "EVIL", payload]])
    _commit(
        client, admin_headers, "lookups", _preview(client, admin_headers, "lookups", data)["rows"]
    )
    exported = client.get("/v1/exchange/lookups/export.xlsx", headers=admin_headers).content
    sheet = load_workbook(BytesIO(exported))["Data"]
    cells = [row[2] for row in sheet.iter_rows(min_row=2) if row[1].value == "EVIL"]
    assert cells and cells[0].value == payload
    assert cells[0].data_type == "s"


def test_error_report_contains_only_failed_rows(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    data = _book(
        ["lookup_type", "code", "name"],
        [["departments", "OK1", "Fine"], ["galaxies", "BAD1", "Wrong"]],
    )
    rows = _preview(client, admin_headers, "lookups", data)["rows"]
    response = client.post(
        "/v1/exchange/lookups/errors.xlsx", headers=admin_headers, json={"rows": rows}
    )
    assert response.status_code == 200
    table = _rows(response.content)
    assert list(table[0]) == [c.name for c in LOOKUP_COLUMNS] + ["row", "error"]
    assert len(table) == 2
    assert table[1][1] == "BAD1" and "List must be one of" in table[1][-1]


def test_export_and_import_are_audited(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.get("/v1/exchange/lookups/export.xlsx", headers=admin_headers)
    data = _book(["lookup_type", "code", "name"], [["departments", "AUD1", "Audited"]])
    _commit(
        client, admin_headers, "lookups", _preview(client, admin_headers, "lookups", data)["rows"]
    )
    audit = client.get("/v1/audit", headers=admin_headers, params={"entity_type": "DataExchange"})
    assert audit.status_code == 200, audit.text
    entries = audit.json()["events"]
    actions = {(e.get("entity_type"), e.get("action")) for e in entries}
    assert ("DataExchange", "export") in actions
    assert ("DataExchange", "import") in actions


# ------------------------------------------------------------------ other importable screens


def test_entitlement_rate_import_round_trip(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    data = _book(
        ["scope_type", "scope_id", "amount", "effective_from", "cap_amount"],
        [["global", "", 175.5, "01-Mar-2031", ""]],
    )
    preview = _preview(client, admin_headers, "entitlement-rates", data)
    assert preview["rows"][0]["severity"] == "READY", preview["rows"]
    assert preview["rows"][0]["action"] == "INSERT"
    assert _commit(client, admin_headers, "entitlement-rates", preview["rows"])["committed"]

    again = _preview(
        client,
        admin_headers,
        "entitlement-rates",
        client.get("/v1/exchange/entitlement-rates/export.xlsx", headers=admin_headers).content,
    )
    mine = [r for r in again["rows"] if r["effective_from"] == "2031-03-01"]
    assert mine and mine[0]["action"] == "UNCHANGED", again["rows"]

    changed = _book(["scope_type", "amount", "effective_from"], [["global", 180, "2031-03-01"]])
    update = _preview(client, admin_headers, "entitlement-rates", changed)
    assert update["rows"][0]["action"] == "UPDATE", update["rows"]
    assert update["rows"][0]["changes"] == ["amount"]
    assert _commit(client, admin_headers, "entitlement-rates", update["rows"])["updated"] == 1


def test_shift_roster_and_calendar_import(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    employee = create_employee(client, admin_headers)
    shifts = _book(
        ["code", "name", "start_time", "end_time", "grace_minutes", "weekly_off_days"],
        [["XGEN", "General", "08:00", "17:00", 10, "FRI"]],
    )
    preview = _preview(client, admin_headers, "tt-shifts", shifts)
    assert preview["rows"][0]["severity"] == "READY", preview["rows"]
    assert _commit(client, admin_headers, "tt-shifts", preview["rows"])["committed"]

    exported = client.get("/v1/exchange/tt-shifts/export.xlsx", headers=admin_headers).content
    again = [r for r in _preview(client, admin_headers, "tt-shifts", exported)["rows"]]
    mine = [r for r in again if r["code"] == "XGEN"]
    assert mine and mine[0]["action"] == "UNCHANGED", again

    longer = _book(
        ["code", "name", "start_time", "end_time"], [["xgen", "General", "07:30", "17:00"]]
    )
    update = _preview(client, admin_headers, "tt-shifts", longer)["rows"][0]
    assert update["action"] == "UPDATE" and update["changes"] == ["start_time"], update
    assert _commit(client, admin_headers, "tt-shifts", [update])["updated"] == 1

    roster = _book(
        ["employee_code", "shift_code", "effective_from"],
        [[employee["code"], "XGEN", "2031-01-01"], ["NOPE-1", "XGEN", "2031-01-01"]],
    )
    rows = _preview(client, admin_headers, "tt-roster", roster)["rows"]
    assert rows[0]["severity"] == "READY", rows
    assert rows[1]["severity"] == "ERROR" and "not found" in rows[1]["message"]
    assert _commit(client, admin_headers, "tt-roster", [rows[0]])["committed"]
    rerun = _preview(client, admin_headers, "tt-roster", roster)["rows"][0]
    assert rerun["action"] == "UNCHANGED", rerun

    calendar = _book(
        ["exception_date", "exception_type", "label"],
        [["2031-12-16", "holiday", "National Day"]],
    )
    rows = _preview(client, admin_headers, "tt-calendar", calendar)["rows"]
    assert rows[0]["action"] == "INSERT", rows
    assert _commit(client, admin_headers, "tt-calendar", rows)["committed"]
    relabel = _book(
        ["exception_date", "exception_type", "label"],
        [["16-Dec-2031", "holiday", "National Day (observed)"]],
    )
    rows = _preview(client, admin_headers, "tt-calendar", relabel)["rows"]
    assert rows[0]["action"] == "UPDATE", rows[0]["message"]
    assert rows[0]["changes"] == ["label"], rows
    assert _commit(client, admin_headers, "tt-calendar", rows)["updated"] == 1
