"""Editing or deleting a paid EMI rebalances the loan, reverses the ledger and is audited."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from airfare_management.config import Settings
from airfare_management.infrastructure.finance_ledger import finance_journals
from airfare_management.infrastructure.security import issue_access_token
from tests.helpers import create_employee, create_loan

pytestmark = pytest.mark.integration


def _pay(client: TestClient, headers: dict[str, str], loan_id: str, amount: str) -> dict:
    response = client.post(
        f"/v1/loans/{loan_id}/payments",
        headers=headers,
        json={"amount": amount, "paid_on": date.today().isoformat(), "reference": "PAY-1"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _history(client: TestClient, headers: dict[str, str], loan_id: str) -> list[dict]:
    response = client.get(f"/v1/loans/{loan_id}/payments", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _loan(client: TestClient, headers: dict[str, str], employee_id: str) -> dict:
    return client.get(f"/v1/loans?employee_id={employee_id}", headers=headers).json()[0]


def _cash_net(client: TestClient, headers: dict[str, str]) -> Decimal:
    report = client.get("/v1/finance/trial-balance", headers=headers).json()
    assert report["balanced"] is True
    return sum(
        (Decimal(row["net"]) for row in report["accounts"] if row["code"] == "1000"),
        Decimal("0"),
    )


def test_edit_paid_emi_rebalances_loan_and_schedule(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """150 corrected to 100: outstanding, history, schedule and paid total all follow."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="500", installments=5)
    _pay(client, admin_headers, loan["id"], "150")
    payment = _history(client, admin_headers, loan["id"])[0]
    assert payment["version"] == 1

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    edited = client.put(
        f"/v1/loans/{loan['id']}/payments/{payment['id']}",
        headers=admin_headers,
        json={
            "amount": "100",
            "paid_on": yesterday,
            "reference": "PAY-1 corrected",
            "reason": "Payroll deducted 100 not 150",
            "version": 1,
        },
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert Decimal(str(body["loan"]["outstanding"])) == Decimal("400")
    assert body["payment"]["version"] == 2

    history = _history(client, admin_headers, loan["id"])
    assert [(Decimal(str(p["amount"])), p["paid_on"], p["reference"]) for p in history] == [
        (Decimal("100"), yesterday, "PAY-1 corrected")
    ]
    schedule = client.get(f"/v1/loans/{loan['id']}/schedule", headers=admin_headers).json()
    assert [row["status"] for row in schedule[:2]][0] == "paid"
    assert schedule[1]["status"] != "partial"
    assert Decimal(str(_loan(client, admin_headers, employee["id"])["paid_amount"])) == Decimal(
        "100"
    )


def test_edit_rejects_stale_version_future_date_overpayment_and_missing_reason(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Guard rails: concurrent edits, future dates, overpayment and a blank reason."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="500", installments=5)
    _pay(client, admin_headers, loan["id"], "100")
    payment = _history(client, admin_headers, loan["id"])[0]
    url = f"/v1/loans/{loan['id']}/payments/{payment['id']}"
    base = {"amount": "100", "paid_on": date.today().isoformat(), "reference": "", "reason": "fix"}

    stale = client.put(url, headers=admin_headers, json={**base, "amount": "90", "version": 9})
    assert stale.status_code == 409
    future = (date.today() + timedelta(days=3)).isoformat()
    ahead = client.put(url, headers=admin_headers, json={**base, "paid_on": future, "version": 1})
    assert ahead.status_code == 422
    assert ahead.json()["code"] == "paid_on_in_future"
    over = client.put(url, headers=admin_headers, json={**base, "amount": "501", "version": 1})
    assert over.status_code == 422
    assert "500" in over.json()["detail"]
    no_reason = client.put(url, headers=admin_headers, json={**base, "reason": "", "version": 1})
    assert no_reason.status_code == 422


def test_edit_to_full_balance_settles_and_delete_reopens(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Editing up to the full balance settles; deleting that payment reopens the loan."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="300", installments=3)
    _pay(client, admin_headers, loan["id"], "100")
    payment = _history(client, admin_headers, loan["id"])[0]
    url = f"/v1/loans/{loan['id']}/payments/{payment['id']}"

    settled = client.put(
        url,
        headers=admin_headers,
        json={
            "amount": "300",
            "paid_on": date.today().isoformat(),
            "reference": "FULL",
            "reason": "Employee cleared the loan",
            "version": 1,
        },
    )
    assert settled.status_code == 200, settled.text
    assert settled.json()["loan"]["status"] == "settled"

    removed = client.request(
        "DELETE",
        url,
        headers=admin_headers,
        json={"reason": "Bank returned the transfer", "version": 2},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["loan"]["status"] == "active"
    assert Decimal(str(removed.json()["loan"]["outstanding"])) == Decimal("300")
    assert _history(client, admin_headers, loan["id"]) == []

    again = client.request(
        "DELETE", url, headers=admin_headers, json={"reason": "twice", "version": 3}
    )
    assert again.status_code == 404


def test_ledger_follows_edits_and_deletes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Cash in the trial balance always equals the payments still on file."""
    engine = client.app.state.session_factory.kw["bind"]
    finance_journals.metadata.create_all(bind=engine)
    employee = create_employee(client, admin_headers)
    before = _cash_net(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="400", installments=4)
    _pay(client, admin_headers, loan["id"], "120")
    payment = _history(client, admin_headers, loan["id"])[0]
    url = f"/v1/loans/{loan['id']}/payments/{payment['id']}"
    disbursed = _cash_net(client, admin_headers) - before - Decimal("120")

    client.put(
        url,
        headers=admin_headers,
        json={
            "amount": "80",
            "paid_on": date.today().isoformat(),
            "reference": "",
            "reason": "Wrong amount keyed",
            "version": 1,
        },
    )
    assert _cash_net(client, admin_headers) - before == disbursed + Decimal("80")

    client.request("DELETE", url, headers=admin_headers, json={"reason": "Duplicate", "version": 2})
    assert _cash_net(client, admin_headers) - before == disbursed


def test_only_admin_or_finance_can_change_paid_emi(
    client: TestClient, admin_headers: dict[str, str], settings: Settings
) -> None:
    """HR without finance rights cannot change a paid EMI."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="300", installments=3)
    _pay(client, admin_headers, loan["id"], "100")
    payment = _history(client, admin_headers, loan["id"])[0]
    hr = {"Authorization": f"Bearer {issue_access_token(uuid4(), {'hr'}, settings)}"}
    response = client.request(
        "DELETE",
        f"/v1/loans/{loan['id']}/payments/{payment['id']}",
        headers=hr,
        json={"reason": "not allowed", "version": 1},
    )
    assert response.status_code == 403


def test_ledger_keeps_reversed_payment_with_its_history(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """A reversed EMI stays readable in the ledger with who / why; the default list hides it."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="500", installments=5)
    _pay(client, admin_headers, loan["id"], "150")
    payment = _history(client, admin_headers, loan["id"])[0]
    url = f"/v1/loans/{loan['id']}/payments/{payment['id']}"
    edited = client.put(
        url,
        headers=admin_headers,
        json={
            "amount": "120",
            "paid_on": date.today().isoformat(),
            "reference": "PAY-1",
            "reason": "Payroll amount was 120",
            "version": 1,
        },
    )
    assert edited.status_code == 200, edited.text
    reversed_ = client.request(
        "DELETE", url, headers=admin_headers, json={"reason": "Duplicate posting", "version": 2}
    )
    assert reversed_.status_code == 200, reversed_.text

    assert _history(client, admin_headers, loan["id"]) == []
    ledger = client.get(
        f"/v1/loans/{loan['id']}/payments?include_reversed=true", headers=admin_headers
    )
    assert ledger.status_code == 200, ledger.text
    [row] = ledger.json()
    assert row["reversed"] is True
    assert Decimal(str(row["amount"])) == Decimal("120")
    assert [event["action"] for event in row["history"]] == ["edited", "reversed"]
    assert row["history"][0]["reason"] == "Payroll amount was 120"
    change = row["history"][0]["amount"]
    assert (Decimal(change["old"]), Decimal(change["new"])) == (Decimal("150"), Decimal("120"))
    assert row["history"][1]["reason"] == "Duplicate posting"
    assert all(event["by"] for event in row["history"])


def test_future_dated_payment_keeps_its_date_but_cannot_move_further(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """A payment already dated ahead can have its amount fixed without changing the date."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="500", installments=5)
    ahead = (date.today() + timedelta(days=30)).isoformat()
    posted = client.post(
        f"/v1/loans/{loan['id']}/payments",
        headers=admin_headers,
        json={"amount": "10", "paid_on": ahead, "reference": "EARLY"},
    )
    assert posted.status_code == 201, posted.text
    payment = _history(client, admin_headers, loan["id"])[0]
    url = f"/v1/loans/{loan['id']}/payments/{payment['id']}"
    base = {"paid_on": ahead, "reference": "EARLY", "reason": "Wrong amount keyed"}

    fixed = client.put(url, headers=admin_headers, json={**base, "amount": "20", "version": 1})
    assert fixed.status_code == 200, fixed.text
    assert Decimal(str(fixed.json()["loan"]["outstanding"])) == Decimal("480")
    further = (date.today() + timedelta(days=60)).isoformat()
    moved = client.put(
        url, headers=admin_headers, json={**base, "amount": "20", "paid_on": further, "version": 2}
    )
    assert moved.status_code == 422
    assert moved.json()["code"] == "paid_on_in_future"


def test_self_service_employee_never_sees_reversals_or_correction_notes(
    client: TestClient, admin_headers: dict[str, str], settings: Settings
) -> None:
    """ESS-scoped callers get live payments only, without staff names or reasons."""
    from airfare_management.infrastructure.schema import UserRow

    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="500", installments=5)
    _pay(client, admin_headers, loan["id"], "100")
    _pay(client, admin_headers, loan["id"], "50")
    first, second = _history(client, admin_headers, loan["id"])
    edited = client.put(
        f"/v1/loans/{loan['id']}/payments/{first['id']}",
        headers=admin_headers,
        json={
            "amount": "40",
            "paid_on": first["paid_on"],
            "reference": "",
            "reason": "Internal payroll note",
            "version": 1,
        },
    )
    assert edited.status_code == 200, edited.text
    removed = client.request(
        "DELETE",
        f"/v1/loans/{loan['id']}/payments/{second['id']}",
        headers=admin_headers,
        json={"reason": "Internal duplicate note", "version": 1},
    )
    assert removed.status_code == 200, removed.text

    user_id = str(uuid4())
    with client.app.state.session_factory() as session:
        session.add(
            UserRow(
                id=user_id,
                username=f"ess-{user_id[:8]}",
                password_hash="x",
                display_name="ESS user",
                roles=["employee"],
                employee_id=UUID(str(employee["id"])),
            )
        )
        session.commit()
    ess = {"Authorization": f"Bearer {issue_access_token(user_id, {'employee'}, settings)}"}

    response = client.get(f"/v1/loans/{loan['id']}/payments?include_reversed=true", headers=ess)
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == [first["id"]]
    assert rows[0]["history"] == []
    assert "Internal" not in response.text


def test_loan_list_counts_reversed_payment_entries(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """A loan whose only payment was reversed still reports its payment entries."""
    employee = create_employee(client, admin_headers)
    loan = create_loan(client, admin_headers, str(employee["id"]), principal="500", installments=5)
    _pay(client, admin_headers, loan["id"], "100")
    payment = _history(client, admin_headers, loan["id"])[0]
    removed = client.request(
        "DELETE",
        f"/v1/loans/{loan['id']}/payments/{payment['id']}",
        headers=admin_headers,
        json={"reason": "Posted in error", "version": 1},
    )
    assert removed.status_code == 200, removed.text
    listed = _loan(client, admin_headers, employee["id"])
    assert Decimal(str(listed["paid_amount"])) == Decimal("0")
    assert listed["payment_entries"] == 1
