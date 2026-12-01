"""Opening loans bring forward a part-paid balance without posting cash."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from tests.helpers import create_employee

pytestmark = pytest.mark.integration

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _book(headers: list[str], rows: list[list[object]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_opening_loan_posts_the_balance_not_the_cash(  # noqa: D103
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def spy(_session: object, fn: object, **_kwargs: object) -> None:
        calls.append(getattr(fn, "__name__", ""))

    monkeypatch.setattr("airfare_management.infrastructure.finance_ledger.safe_post", spy)
    employee = create_employee(client, admin_headers)
    created = client.post(
        "/v1/loans/opening",
        headers=admin_headers,
        json={
            "employee_id": employee["id"],
            "principal": "1000",
            "already_paid": "250",
            "annual_rate": "0",
            "installments": 10,
            "first_due_date": "2026-01-01",
            "as_of": "2026-11-01",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert Decimal(str(body["outstanding"])) == Decimal("750")
    assert Decimal(str(body["already_paid"])) == Decimal("250")
    assert calls == ["post_loan_opening"]

    listed = client.get("/v1/loans", headers=admin_headers).json()
    mine = next(row for row in listed if row["id"] == body["id"])
    assert Decimal(str(mine["paid_amount"])) == Decimal("250")
    assert Decimal(str(mine["outstanding"])) == Decimal("750")

    payments = client.get(f"/v1/loans/{body['id']}/payments", headers=admin_headers).json()
    receipt = payments[0] if isinstance(payments, list) else payments["payments"][0]
    removed = client.request(
        "DELETE",
        f"/v1/loans/{body['id']}/payments/{receipt['id']}",
        headers=admin_headers,
        json={"reason": "correct the opening", "version": receipt["version"]},
    )
    assert removed.status_code == 422
    assert removed.json()["code"] == "opening_balance_locked"

    again = client.post(
        "/v1/loans/opening",
        headers=admin_headers,
        json={
            "employee_id": employee["id"],
            "principal": "1000",
            "already_paid": "250",
            "annual_rate": "0",
            "installments": 10,
            "first_due_date": "2026-01-01",
        },
    )
    assert again.status_code == 409
    assert again.json()["code"] == "duplicate_opening_loan"

    settled = client.post(
        "/v1/loans/opening",
        headers=admin_headers,
        json={
            "employee_id": employee["id"],
            "principal": "1000",
            "already_paid": "1000",
            "annual_rate": "0",
            "installments": 10,
            "first_due_date": "2026-02-01",
        },
    )
    assert settled.status_code == 422
    assert settled.json()["code"] == "nothing_outstanding"

    sheet = _book(
        [
            "employee_code",
            "principal",
            "already_paid",
            "annual_rate",
            "installments",
            "first_due_date",
        ],
        [[employee["code"], 1000, 250, 0, 10, date(2026, 1, 1)]],
    )
    preview = client.post(
        "/v1/exchange/opening-loans/preview",
        headers=admin_headers,
        files={"file": ("loans.xlsx", sheet, _XLSX)},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["rows"][0]["action"] == "UNCHANGED"

    fresh = _book(
        ["employee_code", "principal", "already_paid", "emi_amount", "first_due_date"],
        [[employee["code"], 600, 100, 100, date(2026, 3, 1)]],
    )
    preview = client.post(
        "/v1/exchange/opening-loans/preview",
        headers=admin_headers,
        files={"file": ("loans.xlsx", fresh, _XLSX)},
    )
    assert preview.json()["rows"][0]["action"] == "INSERT"
    committed = client.post(
        "/v1/exchange/opening-loans/commit",
        headers=admin_headers,
        json={"rows": preview.json()["rows"], "mode": "upsert"},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["committed"] is True
    assert "post_loan_disbursement" not in calls
