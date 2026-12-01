"""Fixed-EMI loans: every instalment is the chosen EMI and the last one is the remainder."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from airfare_management.domain.models import ValidationError
from airfare_management.domain.services import (
    ExcessSettlementOption,
    build_amortization_schedule,
    installments_for_payment,
    resolve_loan_terms,
    settle_excess_ticket,
)
from tests.helpers import advance_ticket, create_employee, create_ticket

pytestmark = pytest.mark.integration

D = Decimal


class TestFixedEmiTerms:
    """Pure domain rules."""

    def test_fixed_emi_last_instalment_is_remainder(self) -> None:
        terms = resolve_loan_terms(D("435.21"), D("0"), fixed_payment=D("50"))
        assert terms.basis == "emi"
        assert terms.installments == 9
        assert terms.payment == D("50.00")
        assert terms.last_payment == D("35.21")
        assert terms.total_payable == D("435.21")

    def test_exact_multiple_has_no_short_last_instalment(self) -> None:
        terms = resolve_loan_terms(D("300"), D("0"), fixed_payment=D("50"))
        assert (terms.installments, terms.last_payment) == (6, D("50.00"))

    def test_emi_above_principal_is_single_instalment(self) -> None:
        terms = resolve_loan_terms(D("40"), D("0"), fixed_payment=D("50"))
        assert (terms.installments, terms.payment, terms.last_payment) == (1, D("40.00"), D("40.00"))

    def test_schedule_uses_fixed_payment_until_last(self) -> None:
        schedule = build_amortization_schedule(
            D("435.21"), D("0"), 9, date(2026, 12, 1), payment=D("50")
        )
        assert [part.payment for part in schedule[:-1]] == [D("50.00")] * 8
        assert schedule[-1].payment == D("35.21")
        assert schedule[-1].closing_balance == D("0.00")
        assert schedule[-1].due_date == date(2027, 8, 1)

    def test_fixed_emi_with_interest_clears_balance(self) -> None:
        terms = resolve_loan_terms(D("1000"), D("12"), fixed_payment=D("100"))
        schedule = build_amortization_schedule(
            D("1000"), D("12"), terms.installments, date(2026, 1, 1), payment=D("100")
        )
        assert schedule[-1].closing_balance == D("0.00")
        assert all(part.payment == D("100.00") for part in schedule[:-1])
        assert D("0") < schedule[-1].payment <= D("100.00")
        assert terms.total_interest > 0

    def test_emi_not_covering_interest_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            installments_for_payment(D("10000"), D("24"), D("150"))

    def test_emi_needing_too_many_months_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            installments_for_payment(D("1000"), D("0"), D("1"))

    def test_tenure_mode_is_unchanged(self) -> None:
        terms = resolve_loan_terms(D("100"), D("0"), installments=3)
        assert terms.basis == "tenure"
        assert (terms.installments, terms.payment, terms.last_payment) == (3, D("33.33"), D("33.34"))

    def test_settlement_with_emi_amount(self) -> None:
        result = settle_excess_ticket(
            D("585.21"), D("150"), ExcessSettlementOption.CONVERT_TO_LOAN, None, D("50")
        )
        assert result.loan_principal == D("435.21")
        assert result.emi == D("50.00")
        assert result.tenure_months == 9
        assert result.last_installment == D("35.21")
        assert result.repayment_basis == "emi"


class TestFixedEmiLoansApi:
    """Loans screen endpoints."""

    def _create(self, client: TestClient, headers: dict[str, str], **terms: object) -> dict:
        employee = create_employee(client, headers)
        response = client.post(
            "/v1/loans",
            headers=headers,
            json={
                "employee_id": str(employee["id"]),
                "principal": "435.21",
                "annual_rate": "0",
                "first_due_date": "2026-12-01",
                **terms,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    def test_preview_returns_months_and_last_instalment(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        response = client.post(
            "/v1/loans/preview",
            headers=admin_headers,
            json={"principal": "435.21", "annual_rate": "0", "emi_amount": "50"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["installments"] == 9
        assert D(str(body["monthly_installment"])) == D("50")
        assert D(str(body["last_installment"])) == D("35.21")
        assert body["repayment_basis"] == "emi"
        tenure = client.post(
            "/v1/loans/preview",
            headers=admin_headers,
            json={"principal": "1200", "annual_rate": "0", "installments": 12},
        ).json()
        assert D(str(tenure["monthly_installment"])) == D("100")
        assert tenure["repayment_basis"] == "tenure"

    def test_preview_requires_months_or_emi(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        response = client.post(
            "/v1/loans/preview",
            headers=admin_headers,
            json={"principal": "100", "annual_rate": "0"},
        )
        assert response.status_code == 422

    def test_create_with_emi_builds_fixed_schedule(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        loan = self._create(client, admin_headers, emi_amount="50")
        assert loan["installments"] == 9
        assert loan["repayment_basis"] == "emi"
        schedule = client.get(f"/v1/loans/{loan['id']}/schedule", headers=admin_headers).json()
        assert [D(str(row["payment"])) for row in schedule] == [D("50")] * 8 + [D("35.21")]
        listed = client.get("/v1/loans?limit=200", headers=admin_headers).json()
        row = next(item for item in listed if item["id"] == loan["id"])
        assert row["repayment_basis"] == "emi"
        assert row["remaining_installments"] == 9
        assert D(str(row["last_installment"])) == D("35.21")
        assert row["end_date"] == "2027-08-01"

    def test_payment_keeps_emi_and_reduces_remaining(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        loan = self._create(client, admin_headers, emi_amount="50")
        paid = client.post(
            f"/v1/loans/{loan['id']}/payments",
            headers=admin_headers,
            json={"amount": "100", "paid_on": date.today().isoformat(), "reference": "R"},
        )
        assert paid.status_code == 201, paid.text
        listed = client.get("/v1/loans?limit=200", headers=admin_headers).json()
        row = next(item for item in listed if item["id"] == loan["id"])
        assert row["remaining_installments"] == 7
        assert D(str(row["monthly_installment"])) == D("50")

    def test_defer_keeps_emi_and_recounts_months(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        loan = self._create(client, admin_headers, emi_amount="50")
        client.post(
            f"/v1/loans/{loan['id']}/payments",
            headers=admin_headers,
            json={"amount": "135.21", "paid_on": date.today().isoformat(), "reference": "R"},
        )
        current = next(
            item
            for item in client.get("/v1/loans?limit=200", headers=admin_headers).json()
            if item["id"] == loan["id"]
        )
        until = (date.today() + timedelta(days=40)).isoformat()
        deferred = client.post(
            f"/v1/loans/{loan['id']}/defer",
            headers={**admin_headers, "If-Match": str(current["version"])},
            json={"deferred_until": until},
        )
        assert deferred.status_code == 200, deferred.text
        schedule = client.get(f"/v1/loans/{loan['id']}/schedule", headers=admin_headers).json()
        assert [D(str(row["payment"])) for row in schedule] == [D("50")] * 6
        assert schedule[0]["due_date"] == until

    def test_restructure_switches_to_fixed_emi(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        loan = self._create(client, admin_headers, installments=3)
        restructured = client.post(
            f"/v1/loans/{loan['id']}/restructure",
            headers={**admin_headers, "If-Match": str(loan["version"])},
            json={"annual_rate": "0", "emi_amount": "100", "first_due_date": "2027-01-01"},
        )
        assert restructured.status_code == 200, restructured.text
        body = restructured.json()
        assert body["installments"] == 5
        assert body["repayment_basis"] == "emi"
        assert D(str(body["last_installment"])) == D("35.21")


class TestFixedEmiTickets:
    """Ticket edit and the reports keep the fixed EMI."""

    def test_ticket_edit_with_emi_creates_fixed_loan(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        employee = create_employee(client, admin_headers)
        ticket = create_ticket(
            client,
            admin_headers,
            str(employee["id"]),
            ticket_cost="900",
            entitlement="600",
            company_paid="600",
            excess_handling="CONVERT_TO_LOAN",
        )
        ticket = advance_ticket(client, admin_headers, ticket, "submitted", "approved")
        current = next(
            item
            for item in client.get("/v1/tickets?limit=50", headers=admin_headers).json()
            if item["id"] == ticket["id"]
        )
        payload = {
            "travel_date": current["travel_date"],
            "origin_code": current["origin_code"],
            "destination_code": current["destination_code"],
            "ticket_cost": "935",
            "entitlement": "600",
            "company_paid": "600",
            "excess_handling": "CONVERT_TO_LOAN",
            "emi_amount": "40",
            "notes": "",
        }
        updated = client.put(
            f"/v1/tickets/{current['id']}",
            headers={**admin_headers, "If-Match": str(current["version"])},
            json=payload,
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["tenure_months"] == 9
        assert body["loan_repayment_basis"] == "emi"
        assert D(str(body["loan_emi"])) == D("40")
        schedule = client.get(
            f"/v1/loans/{body['loan_id']}/schedule", headers=admin_headers
        ).json()
        assert D(str(schedule[-1]["payment"])) == D("15")

        # A client that only sends the months keeps the same loan and EMI.
        again = client.put(
            f"/v1/tickets/{current['id']}",
            headers={**admin_headers, "If-Match": str(body["version"])},
            json={**payload, "emi_amount": None, "tenure_months": 9},
        )
        assert again.status_code == 200, again.text
        assert again.json()["loan_id"] == body["loan_id"]
        assert again.json()["loan_revised"] is False

    def test_reports_show_basis_last_instalment_and_end_date(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        employee = create_employee(client, admin_headers)
        created = client.post(
            "/v1/loans",
            headers=admin_headers,
            json={
                "employee_id": str(employee["id"]),
                "principal": "435.21",
                "annual_rate": "0",
                "emi_amount": "50",
                "first_due_date": "2026-12-01",
            },
        )
        assert created.status_code == 201, created.text
        for report in ("loan-outstanding", "liability-projections"):
            detail = client.get(f"/v1/reports/detail/{report}", headers=admin_headers)
            assert detail.status_code == 200, detail.text
            body = detail.json()
            columns = body["columns"]
            for name in ("Repayment basis", "Last installment", "End date"):
                assert name in columns
            mine = [row for row in body["rows"] if employee["code"] in str(row)]
            assert mine, body["rows"]
            row = mine[0]
            values = row if isinstance(row, list) else [row.get(c) for c in columns]
            assert values[columns.index("Repayment basis")] == "Fixed EMI"
            assert D(str(values[columns.index("Last installment")])) == D("35.21")
            assert values[columns.index("End date")] == "2027-08-01"
