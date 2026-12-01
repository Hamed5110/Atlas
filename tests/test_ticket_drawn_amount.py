"""A ticket draws only the entitlement it uses (review F1 / scenario S11).

The stored ``TicketRow.entitlement`` is the amount drawn from the employee's pot and is
summed as spend by every balance reader. A cheaper ticket must leave the unused
remainder in the pot instead of burning the whole available balance.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.domain.services import ticket_drawn_amount
from airfare_management.infrastructure.security import issue_access_token

ISSUE_DATE = "2026-07-31"
# Opening 75 + Jan-Jul accrual on the 30/360 calendar (review scenario S11).
AVAILABLE_AT_ISSUE = Decimal("118.96")


def _client() -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="a" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
    )
    app = create_app(settings)
    token = issue_access_token(uuid4(), {"admin", "hr", "manager", "finance"}, settings)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    seeded = client.put(
        "/v1/settings",
        headers=headers,
        json={"settings": {"cycle_reset_basis": "calendar", "entitlement_method": "calendar"}},
    )
    assert seeded.status_code == 200, seeded.text
    return client, headers


def _employee(client: TestClient, headers: dict[str, str], code: str) -> str:
    created = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": code,
            "full_name": f"Employee {code}",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2019-01-01",
            "custom_airfare_rate": "150",
            "max_entitlement_cap_rate": "150",
        },
    )
    assert created.status_code == 201, created.text
    employee_id = str(UUID(str(created.json()["id"])))
    opening = client.post(
        "/v1/opening-balances",
        headers=headers,
        json={
            "employee_id": employee_id,
            "balance_year": 2026,
            "opening_days": "30",
            "opening_amount": "75",
            "maximum_payout": "150",
        },
    )
    assert opening.status_code == 201, opening.text
    return employee_id


def _issue(
    client: TestClient,
    headers: dict[str, str],
    employee_id: str,
    amount: str,
    option: str,
    **extra: int | str,
) -> dict[str, Any]:
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee_id,
            "as_of_date": ISSUE_DATE,
            "requested_ticket_amount": amount,
            "excess_option": option,
            "origin_code": "BAH",
            "destination_code": "DXB",
            "manager_approval": "HR Manager",
            **extra,
        },
    )
    assert issued.status_code == 201, issued.text
    body = issued.json()
    assert Decimal(body["final_entitlement_amount"]) == AVAILABLE_AT_ISSUE
    return body


def _ticket(client: TestClient, headers: dict[str, str], employee_id: str) -> dict[str, Any]:
    listed = client.get("/v1/tickets", headers=headers)
    assert listed.status_code == 200, listed.text
    rows = [row for row in listed.json() if row["employee_id"] == employee_id]
    assert len(rows) == 1
    return rows[0]


def _funds(client: TestClient, headers: dict[str, str], employee_id: str, as_of: str) -> Decimal:
    preview = client.post(
        "/v1/allocations/preview",
        headers=headers,
        json={"employee_id": employee_id, "as_of_date": as_of},
    )
    assert preview.status_code == 200, preview.text
    return Decimal(preview.json()["total_available_funds"])


def test_ticket_drawn_amount_is_capped_by_cost_and_entitlement() -> None:
    """Drawn amount is min(ticket cost, entitlement), never negative."""
    assert ticket_drawn_amount(Decimal("80"), Decimal("118.96")) == Decimal("80")
    assert ticket_drawn_amount(Decimal("200"), Decimal("118.96")) == Decimal("118.96")
    assert ticket_drawn_amount(Decimal("50"), Decimal("0")) == Decimal("0")


def test_s11_cheaper_ticket_leaves_unused_balance_in_the_pot() -> None:
    """S11: 118.96 available, 80 ticket -> 70.42 (not 31.46) on 31 Dec."""
    client, headers = _client()
    partial = _employee(client, headers, "S11-PART")
    full = _employee(client, headers, "S11-FULL")
    _issue(client, headers, partial, "80", "SELF_PAID")
    _issue(client, headers, full, str(AVAILABLE_AT_ISSUE), "SELF_PAID")

    ticket = _ticket(client, headers, partial)
    assert Decimal(ticket["entitlement"]) == Decimal("80")
    # Company cash is 0: the pot funds the whole fare (Net = drawn + company pays).
    assert Decimal(ticket["company_paid"]) == Decimal("0")
    assert Decimal(ticket["ticket_cost"]) == Decimal("80")

    partial_dec = _funds(client, headers, partial, "2026-12-31")
    full_dec = _funds(client, headers, full, "2026-12-31")
    assert partial_dec - full_dec == AVAILABLE_AT_ISSUE - Decimal("80")
    assert partial_dec == Decimal("70.42")
    assert full_dec == Decimal("31.46")


def test_payable_report_agrees_with_preview_after_partial_claim() -> None:
    """Airfare Payable utilises the drawn amount and closes at the preview balance."""
    client, headers = _client()
    employee_id = _employee(client, headers, "S11-PAY")
    _issue(client, headers, employee_id, "80", "SELF_PAID")
    report = client.get(
        "/v1/reports/detail/airfare-payable-summary",
        headers=headers,
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    )
    assert report.status_code == 200, report.text
    body = report.json()
    columns = body["columns"]
    row = next(r for r in body["rows"] if r[0] == "S11-PAY")
    paid = Decimal(str(row[columns.index("Already Paid Amount")]))
    closing = Decimal(str(row[columns.index("Closing Balance")]))
    assert paid == Decimal("80")
    assert closing == _funds(client, headers, employee_id, "2026-12-31") == Decimal("70.42")


def test_company_paid_funds_the_fare_outside_the_pot() -> None:
    """Fully company paid draws nothing: airfare balance deduction = 0, company pays all."""
    client, headers = _client()
    cheap = _employee(client, headers, "CP-CHEAP")
    dear = _employee(client, headers, "CP-DEAR")
    _issue(client, headers, cheap, "80", "COMPANY_PAID")
    _issue(client, headers, dear, "200", "COMPANY_PAID")

    cheap_ticket = _ticket(client, headers, cheap)
    assert Decimal(cheap_ticket["entitlement"]) == Decimal("0")
    assert Decimal(cheap_ticket["company_paid"]) == Decimal("80")

    # The company covering the whole fare must not consume any entitlement; the
    # fare−pot gap is stored only as a marker so Ticket Cost can rebuild funds.
    dear_ticket = _ticket(client, headers, dear)
    assert Decimal(dear_ticket["entitlement"]) == Decimal("0")
    assert Decimal(dear_ticket["company_paid"]) == Decimal("200")
    assert Decimal(dear_ticket["ticket_cost"]) == Decimal("200")
    assert Decimal(dear_ticket["excess_cost"]) == Decimal("200") - AVAILABLE_AT_ISSUE

    # No draw: both employees keep the untouched year-end balance, capped at 150.
    assert _funds(client, headers, cheap, "2026-12-31") == Decimal("150.00")
    assert _funds(client, headers, dear, "2026-12-31") == Decimal("150.00")


def test_entitlement_amount_caps_ticket_and_draws_the_cap() -> None:
    """Entitlement amount keeps Allocation fare; company payout / draw use the pot."""
    client, headers = _client()
    dear = _employee(client, headers, "EA-DEAR")
    cheap = _employee(client, headers, "EA-CHEAP")
    _issue(client, headers, dear, "200", "ENTITLEMENT_AMOUNT")
    _issue(client, headers, cheap, "80", "ENTITLEMENT_AMOUNT")

    dear_ticket = _ticket(client, headers, dear)
    # Ticket amount stays the Allocation fare; the draw uses the pot and the company
    # tops up the rest — Net = drawn 118.96 + company pays 81.04 = fare 200.
    assert Decimal(dear_ticket["ticket_cost"]) == Decimal("200")
    assert Decimal(dear_ticket["entitlement"]) == AVAILABLE_AT_ISSUE
    assert Decimal(dear_ticket["company_paid"]) == Decimal("200") - AVAILABLE_AT_ISSUE

    # Cheaper fare is never raised up to the entitlement — and needs no top-up.
    cheap_ticket = _ticket(client, headers, cheap)
    assert Decimal(cheap_ticket["ticket_cost"]) == Decimal("80")
    assert Decimal(cheap_ticket["entitlement"]) == Decimal("80")
    assert Decimal(cheap_ticket["company_paid"]) == Decimal("0")
    assert _funds(client, headers, cheap, "2026-12-31") == Decimal("70.42")


def test_loan_above_entitlement_still_draws_full_entitlement() -> None:
    """A fare above the entitlement draws it all; only the excess becomes a loan."""
    client, headers = _client()
    employee_id = _employee(client, headers, "LOAN-01")
    body = _issue(client, headers, employee_id, "200", "LOAN", tenure_months=6)

    ticket = _ticket(client, headers, employee_id)
    assert Decimal(ticket["entitlement"]) == AVAILABLE_AT_ISSUE
    # Employee pays 0 at the counter; the fare−pot gap is the loan, so company cash is 0.
    assert Decimal(ticket["company_paid"]) == Decimal("0")
    assert Decimal(body["loan_principal"]) == Decimal("200") - AVAILABLE_AT_ISSUE
    assert _funds(client, headers, employee_id, "2026-12-31") == Decimal("31.46")


def test_manual_ticket_create_and_edit_store_the_drawn_amount() -> None:
    """Manual ticket create/edit store min(cost, entered entitlement) as the draw."""
    client, headers = _client()
    employee_id = _employee(client, headers, "MAN-01")
    created = client.post(
        "/v1/tickets",
        headers=headers,
        json={
            "employee_id": employee_id,
            "travel_date": ISSUE_DATE,
            "origin_code": "BAH",
            "destination_code": "DXB",
            "ticket_cost": "80",
            "entitlement": str(AVAILABLE_AT_ISSUE),
            "company_paid": "80",
            "excess_handling": "SELF_PAID",
        },
    )
    assert created.status_code == 201, created.text
    assert Decimal(created.json()["entitlement"]) == Decimal("80")

    edited = client.put(
        f"/v1/tickets/{created.json()['id']}",
        headers={**headers, "If-Match": str(created.json()["version"])},
        json={
            "travel_date": ISSUE_DATE,
            "origin_code": "BAH",
            "destination_code": "DXB",
            "ticket_cost": "90",
            "entitlement": str(AVAILABLE_AT_ISSUE),
            "company_paid": "90",
            "excess_handling": "SELF_PAID",
        },
    )
    assert edited.status_code == 200, edited.text
    assert Decimal(edited.json()["entitlement"]) == Decimal("90")
    # Edit recomputes the split: fare 90 sits inside the 118.96 pot ⇒ company cash 0.
    assert Decimal(edited.json()["company_paid"]) == Decimal("0")
