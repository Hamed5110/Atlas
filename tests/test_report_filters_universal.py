"""Universal per-report filter framework: every report honors its declared spec.

Covers the declarative REPORT_FILTERS map (exposed via /v1/reports/filters/{name}),
OR-within / AND-across semantics on non-commission reports, safe handling of
undeclared or malformed filters, aggregate-tile scoping, and export inheritance.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from airfare_management.application.reporting import REPORT_ALIASES, REPORT_FILTERS
from tests.helpers import advance_ticket, create_employee, create_loan, create_ticket

pytestmark = pytest.mark.integration

ALL_REPORTS = [
    "employee-master",
    "opening-balances",
    "entitlements",
    "entitlement-balance-summary",
    "ticket-register",
    "booking-register",
    "loan-outstanding",
    "loan-statement",
    "loan-recovery-ledger",
    "commission-details",
    "commission-summary",
    "commission-bi",
    "liability-projections",
    "excess-recovery",
    "airfare-payable",
    "airfare-payable-summary",
    "airfare-payable-exceptions",
    "airfare-amount-balance",
    "hcm-attendance",
    "tt-latecomers",
    "tt-absences",
    "tt-missing-punch",
    "tt-employee-summary",
    "tt-department-summary",
]


@pytest.fixture
def seed(client: TestClient, admin_headers: dict[str, str]) -> dict[str, object]:
    """Employees across departments/pay groups, balances, rates, tickets, loans."""
    emp_a = create_employee(
        client, admin_headers, full_name="Aisha Saleem",
        department="Sales", emp_department="Transfers", pay_group="Monthly",
        designation="Manager",
    )
    emp_b = create_employee(
        client, admin_headers, full_name="Bilal Kareem",
        department="Ops", emp_department="Transfers", pay_group="Weekly",
        designation="Technician",
    )
    emp_c = create_employee(
        client, admin_headers, full_name="Celine Dsouza",
        department="Sales", emp_department="Direct", pay_group="Weekly",
        designation="Analyst",
    )
    for emp, year in ((emp_a, 2026), (emp_b, 2025), (emp_c, 2026)):
        response = client.post(
            "/v1/opening-balances",
            headers=admin_headers,
            json={
                "employee_id": emp["id"],
                "balance_year": year,
                "opening_days": "10",
                "paid_days": "1",
                "opening_amount": "500",
                "maximum_payout": "1500",
            },
        )
        assert response.status_code == 201, response.text
    # Distinct scopes so the effective-dated supersede logic keeps both rates.
    for payload in (
        {"scope_type": "global", "scope_id": "", "amount": "1200",
         "effective_from": "2026-01-01", "cap_amount": "1500"},
        {"scope_type": "pay_group", "scope_id": "Monthly", "amount": "900",
         "effective_from": "2024-01-01", "effective_to": "2024-12-31"},
    ):
        response = client.post("/v1/entitlement-rates", headers=admin_headers, json=payload)
        assert response.status_code == 201, response.text
    ticket_a = create_ticket(
        client, admin_headers, str(emp_a["id"]),
        travel_date="2026-06-15", ticket_cost="500", entitlement="400", company_paid="400",
    )
    ticket_b = create_ticket(
        client, admin_headers, str(emp_b["id"]),
        travel_date="2026-07-10", ticket_cost="500", entitlement="400", company_paid="500",
    )
    ticket_c = create_ticket(
        client, admin_headers, str(emp_c["id"]),
        travel_date="2026-08-05", ticket_cost="450", entitlement="400", company_paid="450",
    )
    advance_ticket(client, admin_headers, ticket_b, "submitted", "approved")
    advance_ticket(client, admin_headers, ticket_c, "submitted", "approved", "paid")
    loan_a = create_loan(client, admin_headers, str(emp_a["id"]), principal="1200")
    loan_b = create_loan(client, admin_headers, str(emp_b["id"]), principal="600")
    return {
        "a": emp_a, "b": emp_b, "c": emp_c,
        "ticket_a": ticket_a, "ticket_b": ticket_b, "ticket_c": ticket_c,
        "loan_a": loan_a, "loan_b": loan_b,
    }


# --- Meta endpoint ----------------------------------------------------------


@pytest.mark.parametrize("report", ALL_REPORTS)
def test_filter_meta_endpoint_declares_spec(
    client: TestClient, admin_headers: dict[str, str], report: str
) -> None:
    response = client.get(f"/v1/reports/filters/{report}", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    canonical = REPORT_ALIASES.get(report, report)
    assert body["report"] == report
    assert body["filters"] == list(REPORT_FILTERS[canonical])
    assert body["filters"], f"{report} declares no filters"


def test_filter_meta_requires_auth(client: TestClient) -> None:
    assert client.get("/v1/reports/filters/employee-master").status_code in {401, 403}


# --- employee-master --------------------------------------------------------


def test_employee_master_department_pay_group_designation(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    sales = client.get(
        "/v1/reports/detail/employee-master?departments=Sales", headers=admin_headers
    ).json()
    assert {row[0] for row in sales["rows"]} == {seed["a"]["code"], seed["c"]["code"]}

    weekly = client.get(
        "/v1/reports/detail/employee-master?pay_groups=Weekly", headers=admin_headers
    ).json()
    assert {row[0] for row in weekly["rows"]} == {seed["b"]["code"], seed["c"]["code"]}

    # AND across dimensions: Sales AND Weekly → only Celine.
    both = client.get(
        "/v1/reports/detail/employee-master?departments=Sales&pay_groups=Weekly",
        headers=admin_headers,
    ).json()
    assert [row[0] for row in both["rows"]] == [seed["c"]["code"]]

    mgr = client.get(
        "/v1/reports/detail/employee-master?designation=Manager", headers=admin_headers
    ).json()
    assert [row[0] for row in mgr["rows"]] == [seed["a"]["code"]]


def test_emp_departments_filter_is_separate_dimension(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    """emp_departments (transfer-unit master) never merges with classic Department."""
    # Meta declares the dimension on employee-master.
    meta = client.get("/v1/reports/filters/employee-master", headers=admin_headers).json()
    assert "emp_departments" in meta["filters"]
    assert "departments" in meta["filters"]

    transfers = client.get(
        "/v1/reports/detail/employee-master?emp_departments=Transfers",
        headers=admin_headers,
    ).json()
    assert {row[0] for row in transfers["rows"]} == {seed["a"]["code"], seed["b"]["code"]}

    # AND across: departments=Sales AND emp_departments=Transfers → only Aisha.
    both = client.get(
        "/v1/reports/detail/employee-master?departments=Sales&emp_departments=Transfers",
        headers=admin_headers,
    ).json()
    assert [row[0] for row in both["rows"]] == [seed["a"]["code"]]

    # OR within the dimension.
    everyone = client.get(
        "/v1/reports/detail/employee-master?emp_departments=Transfers,Direct",
        headers=admin_headers,
    ).json()
    assert everyone["count"] == 3

    # Ticket register honors emp_departments too (tickets from Transfers employees).
    register = client.get(
        "/v1/reports/detail/ticket-register?emp_departments=Transfers",
        headers=admin_headers,
    ).json()
    assert {row[1] for row in register["rows"]} == {seed["a"]["code"], seed["b"]["code"]}
    assert "Emp. Department" in register["columns"]


def test_employee_master_status_maps_active_flag(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    active = client.get(
        "/v1/reports/detail/employee-master?status=active", headers=admin_headers
    ).json()
    assert active["count"] == 3
    inactive = client.get(
        "/v1/reports/detail/employee-master?status=inactive", headers=admin_headers
    ).json()
    assert inactive["count"] == 0
    # Unknown status values are ignored safely (no silent zero-row trap).
    bogus = client.get(
        "/v1/reports/detail/employee-master?status=bogus", headers=admin_headers
    ).json()
    assert bogus["count"] == 3


# --- opening-balances -------------------------------------------------------


def test_opening_balances_year_employee_department(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    by_year = client.get(
        "/v1/reports/detail/opening-balances?year=2026", headers=admin_headers
    ).json()
    assert {row[0] for row in by_year["rows"]} == {seed["a"]["code"], seed["c"]["code"]}

    emp_b = seed["b"]
    by_emp = client.get(
        f"/v1/reports/detail/opening-balances?employee_ids={emp_b['id']}",
        headers=admin_headers,
    ).json()
    assert [row[0] for row in by_emp["rows"]] == [emp_b["code"]]

    # AND across: year 2026 AND departments=Sales → Aisha + Celine.
    both = client.get(
        "/v1/reports/detail/opening-balances?year=2026&departments=Sales",
        headers=admin_headers,
    ).json()
    assert {row[0] for row in both["rows"]} == {seed["a"]["code"], seed["c"]["code"]}

    tile = client.get(
        "/v1/reports/data/opening-balances?year=2025", headers=admin_headers
    ).json()
    assert tile["value"] == 1


def test_opening_balances_alias_shares_filters(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    body = client.get(
        "/v1/reports/detail/entitlement-balance-summary?year=2025", headers=admin_headers
    ).json()
    assert body["count"] == 1
    assert body["rows"][0][0] == seed["b"]["code"]


# --- entitlements -----------------------------------------------------------


def test_entitlements_effective_window_overlap(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    all_rates = client.get("/v1/reports/detail/entitlements", headers=admin_headers).json()
    assert all_rates["count"] == 2

    # Window inside 2024 → only the expired 2024 rate.
    old = client.get(
        "/v1/reports/detail/entitlements?date_from=2024-06-01&date_to=2024-06-30",
        headers=admin_headers,
    ).json()
    assert old["count"] == 1
    assert old["rows"][0][2] in ("900", "900.0") or str(old["rows"][0][2]).startswith("900")

    # date_from beyond the expired rate's end → only the open-ended 2026 rate.
    current = client.get(
        "/v1/reports/detail/entitlements?date_from=2026-06-01", headers=admin_headers
    ).json()
    assert current["count"] == 1
    assert str(current["rows"][0][2]).startswith("1200")


# --- ticket-register / booking-register -------------------------------------


def test_ticket_register_status_date_employee_filters(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    approved = client.get(
        "/v1/reports/detail/ticket-register?statuses=approved", headers=admin_headers
    ).json()
    assert [row[1] for row in approved["rows"]] == [seed["b"]["code"]]

    # OR within statuses: draft + paid → Aisha + Celine.
    multi = client.get(
        "/v1/reports/detail/ticket-register?statuses=draft,paid", headers=admin_headers
    ).json()
    assert {row[1] for row in multi["rows"]} == {seed["a"]["code"], seed["c"]["code"]}

    # Date range on travel_date (AND with status).
    window = client.get(
        "/v1/reports/detail/ticket-register?date_from=2026-07-01&date_to=2026-07-31",
        headers=admin_headers,
    ).json()
    assert [row[1] for row in window["rows"]] == [seed["b"]["code"]]

    # Month range maps onto travel_date.
    june = client.get(
        "/v1/reports/detail/ticket-register?month=2026-06", headers=admin_headers
    ).json()
    assert [row[1] for row in june["rows"]] == [seed["a"]["code"]]

    # Departments OR within, AND across with status.
    both = client.get(
        "/v1/reports/detail/ticket-register?departments=Sales,Ops&statuses=paid",
        headers=admin_headers,
    ).json()
    assert [row[1] for row in both["rows"]] == [seed["c"]["code"]]

    # Alias shares the canonical filter set.
    alias = client.get(
        "/v1/reports/detail/booking-register?statuses=approved", headers=admin_headers
    ).json()
    assert alias["count"] == 1

    tile = client.get(
        "/v1/reports/data/ticket-register?statuses=draft,paid", headers=admin_headers
    ).json()
    assert tile["value"] == 2


# --- loan reports -----------------------------------------------------------


def test_loan_outstanding_status_employee_pay_group(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    active = client.get(
        "/v1/reports/detail/loan-outstanding?statuses=active", headers=admin_headers
    ).json()
    assert active["count"] == 2

    deferred = client.get(
        "/v1/reports/detail/loan-outstanding?statuses=deferred", headers=admin_headers
    ).json()
    assert deferred["count"] == 0

    emp_a = seed["a"]
    by_emp = client.get(
        f"/v1/reports/detail/loan-outstanding?employee_ids={emp_a['id']}",
        headers=admin_headers,
    ).json()
    assert [row[0] for row in by_emp["rows"]] == [emp_a["code"]]

    weekly = client.get(
        "/v1/reports/detail/loan-outstanding?pay_groups=Weekly", headers=admin_headers
    ).json()
    assert [row[0] for row in weekly["rows"]] == [seed["b"]["code"]]

    tile = client.get(
        "/v1/reports/data/loan-outstanding?departments=Sales", headers=admin_headers
    ).json()
    assert str(tile["value"]).startswith("1200")


def test_loan_statement_employee_and_status(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    emp_b = seed["b"]
    body = client.get(
        f"/v1/reports/detail/loan-statement?employee_ids={emp_b['id']}",
        headers=admin_headers,
    ).json()
    assert body["count"] > 0
    assert {row[0] for row in body["rows"]} == {emp_b["code"]}

    none = client.get(
        "/v1/reports/detail/loan-statement?statuses=settled", headers=admin_headers
    ).json()
    assert none["count"] == 0

    alias = client.get(
        f"/v1/reports/detail/loan-recovery-ledger?employee_ids={emp_b['id']}",
        headers=admin_headers,
    ).json()
    assert {row[0] for row in alias["rows"]} == {emp_b["code"]}


def test_liability_projections_status_and_semantics(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    base = client.get("/v1/reports/detail/liability-projections", headers=admin_headers).json()
    assert base["count"] == 2

    # AND with the active/deferred base predicate: settled matches nothing.
    settled = client.get(
        "/v1/reports/detail/liability-projections?statuses=settled", headers=admin_headers
    ).json()
    assert settled["count"] == 0

    ops = client.get(
        "/v1/reports/detail/liability-projections?departments=Ops", headers=admin_headers
    ).json()
    assert [row[0] for row in ops["rows"]] == [seed["b"]["code"]]


# --- excess-recovery --------------------------------------------------------


def test_excess_recovery_status_and_date_range(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    base = client.get("/v1/reports/detail/excess-recovery", headers=admin_headers).json()
    assert base["count"] == 2  # tickets B (approved) and C (paid) exceeded entitlement

    paid_only = client.get(
        "/v1/reports/detail/excess-recovery?statuses=paid", headers=admin_headers
    ).json()
    assert [row[1] for row in paid_only["rows"]] == [seed["c"]["code"]]

    july = client.get(
        "/v1/reports/detail/excess-recovery?date_from=2026-07-01&date_to=2026-07-31",
        headers=admin_headers,
    ).json()
    assert [row[1] for row in july["rows"]] == [seed["b"]["code"]]

    tile = client.get(
        "/v1/reports/data/excess-recovery?statuses=paid", headers=admin_headers
    ).json()
    assert str(tile["value"]).startswith("50")


# --- guardrails -------------------------------------------------------------


@pytest.mark.parametrize(
    "report",
    ["employee-master", "ticket-register", "loan-outstanding", "excess-recovery"],
)
def test_invalid_employee_ids_rejected_422(
    client: TestClient, admin_headers: dict[str, str], report: str
) -> None:
    response = client.get(
        f"/v1/reports/detail/{report}?employee_ids=not-a-uuid", headers=admin_headers
    )
    assert response.status_code == 422
    assert response.json()["code"] == "bad_request"


def test_undeclared_filter_ignored_safely(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    """A param outside the report's declared spec is accepted but not applied."""
    base = client.get("/v1/reports/detail/loan-outstanding", headers=admin_headers).json()
    with_extra = client.get(
        "/v1/reports/detail/loan-outstanding?currencies=BHD&voucher_no=CM-000001",
        headers=admin_headers,
    ).json()
    assert with_extra["count"] == base["count"] == 2


def test_oversized_multi_list_rejected(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    huge = ",".join(["Sales"] * 201)
    response = client.get(
        f"/v1/reports/detail/employee-master?departments={huge}", headers=admin_headers
    )
    assert response.status_code == 422


def test_exports_inherit_standard_filters(
    client: TestClient, admin_headers: dict[str, str], seed: dict[str, object]
) -> None:
    xlsx = client.get(
        "/v1/reports/export/ticket-register.xlsx?statuses=approved&departments=Ops",
        headers=admin_headers,
    )
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    pdf = client.get(
        "/v1/reports/export/ticket-register.pdf?statuses=approved&departments=Ops",
        headers=admin_headers,
    )
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    xlsx = client.get(
        "/v1/reports/export/loan-outstanding.xlsx?statuses=active&pay_groups=Weekly",
        headers=admin_headers,
    )
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
