"""Rolling go-live: start from the imported opening balance, else zero on 1 January."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token

GO_LIVE = "2026-07-31"
# No opening balance: Jan-Jul accrual on the 30/360 calendar.
CALENDAR_AT_GO_LIVE = Decimal("43.96")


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
    _settings(client, headers, cycle_reset_basis="calendar", entitlement_method="calendar")
    return client, headers


def _settings(client: TestClient, headers: dict[str, str], **values: object) -> None:
    saved = client.put("/v1/settings", headers=headers, json={"settings": values})
    assert saved.status_code == 200, saved.text


def _employee(
    client: TestClient, headers: dict[str, str], code: str, *, opening: bool = False
) -> str:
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
    if opening:
        saved = client.post(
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
        assert saved.status_code == 201, saved.text
    return employee_id


def _preview(
    client: TestClient, headers: dict[str, str], employee_id: str, as_of: str
) -> dict[str, object]:
    preview = client.post(
        "/v1/allocations/preview",
        headers=headers,
        json={"employee_id": employee_id, "as_of_date": as_of},
    )
    assert preview.status_code == 200, preview.text
    return preview.json()


def _funds(client: TestClient, headers: dict[str, str], employee_id: str, as_of: str) -> Decimal:
    return Decimal(str(_preview(client, headers, employee_id, as_of)["total_available_funds"]))


def _go_rolling(client: TestClient, headers: dict[str, str]) -> None:
    _settings(
        client,
        headers,
        entitlement_method="rolling",
        max_balance_days=60,
        rolling_start_date=GO_LIVE,
    )


def test_without_opening_balance_accrual_counts_from_1_january() -> None:
    """No opening balance: zero on 1 January of the go-live year; before go-live, calendar."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-01")
    before = _funds(client, headers, employee_id, "2026-06-30")
    assert _funds(client, headers, employee_id, GO_LIVE) == CALENDAR_AT_GO_LIVE

    _go_rolling(client, headers)
    on_go_live = _preview(client, headers, employee_id, GO_LIVE)
    # 210 service days (17.5 days) since 1 Jan at 2.50 a day.
    assert Decimal(str(on_go_live["total_available_funds"])) == Decimal("43.75")
    assert Decimal(str(on_go_live["opening_balance_days"])) == Decimal("0")
    assert Decimal(str(on_go_live["accrued_days"])) == Decimal("17.5")
    assert on_go_live["accrual_start"] == "2026-01-01"
    assert _funds(client, headers, employee_id, "2026-06-30") == before
    assert _funds(client, headers, employee_id, "2026-10-31") == Decimal("62.50")
    # No 1 January wipe: the balance keeps growing until the 60-day cap.
    assert _funds(client, headers, employee_id, "2027-07-31") == Decimal("118.75")


def test_ticket_after_go_live_keeps_leftover_and_restarts_from_travel_date() -> None:
    """A ticket after go-live draws its days; the rest is kept and earning restarts."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-02")
    _go_rolling(client, headers)
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee_id,
            "as_of_date": "2026-09-15",
            "requested_ticket_amount": "40",
            "excess_option": "SELF_PAID",
            "origin_code": "BAH",
            "destination_code": "DXB",
            "manager_approval": "HR Manager",
        },
    )
    assert issued.status_code == 201, issued.text
    assert Decimal(issued.json()["final_entitlement_amount"]) == Decimal("53.13")
    # 21.25 days - 16 drawn = 5.25 kept, + 45 service days (3.75 days) to 31 Oct.
    assert _funds(client, headers, employee_id, "2026-10-31") == Decimal("22.50")


def test_loan_choice_within_the_balance_issues_without_a_loan() -> None:
    """Every option can be picked; with no excess the balance pays and no loan is made."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-07")
    _go_rolling(client, headers)
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee_id,
            "as_of_date": "2026-09-15",
            "requested_ticket_amount": "40",
            "excess_option": "CONVERT_TO_LOAN",
            "tenure_months": 6,
            "origin_code": "BAH",
            "destination_code": "DXB",
            "manager_approval": "HR Manager",
        },
    )
    assert issued.status_code == 201, issued.text
    ticket = client.get(f"/v1/tickets/{issued.json()['id']}", headers=headers).json()
    # Within the balance: the pot covers the fare, so the cash top-up is zero.
    assert Decimal(str(ticket["entitlement"])) == Decimal("40")
    assert Decimal(str(ticket["company_paid"])) == Decimal("0")
    assert Decimal(str(ticket["company_payout"])) == Decimal("0")
    loans = client.get("/v1/loans", headers=headers).json()
    assert not [loan for loan in loans if loan.get("employee_id") == employee_id]


def test_full_self_paid_ticket_keeps_the_airfare_balance() -> None:
    """The employee pays the whole ticket: nothing is drawn, the balance is unchanged."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-06")
    _go_rolling(client, headers)
    before = _funds(client, headers, employee_id, "2026-10-31")
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee_id,
            "as_of_date": "2026-09-15",
            "requested_ticket_amount": "40",
            "excess_option": "SELF_PAID_FULL",
            "origin_code": "BAH",
            "destination_code": "DXB",
            "manager_approval": "HR Manager",
        },
    )
    assert issued.status_code == 201, issued.text
    ticket = client.get(f"/v1/tickets/{issued.json()['id']}", headers=headers).json()
    assert ticket["excess_handling"] == "SELF_PAID_FULL"
    assert Decimal(str(ticket["entitlement"])) == Decimal("0")
    assert Decimal(str(ticket["company_paid"])) == Decimal("0")
    after = _preview(client, headers, employee_id, "2026-10-31")
    assert Decimal(str(after["total_available_funds"])) == before
    assert after["tickets_taken"] == 1
    assert after["register_last_ticket_date"] == "2026-09-15"
    # Issue lands waiting-for-approval; the register reflects the submitted ticket.
    assert after["register_last_ticket_status"] == "submitted"


def test_preview_records_service_length_and_tickets_taken() -> None:
    """Service since joining and the lifetime ticket count are shown for the record."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-05")
    before = _preview(client, headers, employee_id, "2026-10-31")
    assert (before["service_years"], before["service_months"]) == (7, 9)
    assert (before["service_days"], before["tickets_earned"]) == (2820, 3)
    assert before["tickets_taken"] == 0
    assert before["last_leave_end_date"] is None
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee_id,
            "as_of_date": "2026-09-15",
            "requested_ticket_amount": "40",
            "excess_option": "SELF_PAID",
            "origin_code": "BAH",
            "destination_code": "DXB",
            "manager_approval": "HR Manager",
            "leave_start_date": "2026-09-14",
            "leave_end_date": "2026-10-10",
        },
    )
    assert issued.status_code == 201, issued.text
    after = _preview(client, headers, employee_id, "2026-10-31")
    assert after["tickets_taken"] == 1
    assert (after["last_leave_start_date"], after["last_leave_end_date"]) == (
        "2026-09-14",
        "2026-10-10",
    )
    assert after["total_available_funds"] != before["total_available_funds"]
    eve = _preview(client, headers, employee_id, "2026-12-31")
    anniversary = _preview(client, headers, employee_id, "2027-01-01")
    assert (eve["service_years"], eve["service_months"]) == (7, 11)
    # 1 Jan 2019 to 31 Dec 2026 is eight full years: 2880 days / 30 / 24 = 4 tickets.
    assert (eve["service_days"], eve["tickets_earned"]) == (2880, 4)
    assert (anniversary["service_years"], anniversary["service_months"]) == (8, 0)


def test_imported_opening_balance_is_the_starting_point() -> None:
    """HR's opening statement stays the starting point after go-live."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-04", opening=True)
    _go_rolling(client, headers)
    preview = _preview(client, headers, employee_id, "2026-10-30")
    # 30 opening days + 300 service days (25 days) since 1 Jan.
    assert Decimal(str(preview["total_available_funds"])) == Decimal("137.50")
    assert Decimal(str(preview["opening_balance_days"])) == Decimal("30")
    assert Decimal(str(preview["starting_balance_days"])) == Decimal("30")
    assert preview["starting_balance_date"] == "2026-01-01"


def test_blank_go_live_counts_from_the_opening_statement() -> None:
    """Without a go-live date rolling starts from the latest opening statement."""
    client, headers = _client()
    employee_id = _employee(client, headers, "GL-03", opening=True)
    _settings(client, headers, entitlement_method="rolling", max_balance_days=60)
    # 30 opening days + 300 service days (25 days) since 1 Jan.
    assert _funds(client, headers, employee_id, "2026-10-30") == Decimal("137.50")
