"""Integration V&V for New Ticket (Pending) dashboard desk."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from tests.helpers import advance_ticket, create_employee, create_ticket

pytestmark = pytest.mark.integration


class TestPendingTicketTracker:
    def test_shape_and_upcoming_only(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        employee = create_employee(client, admin_headers)
        future = (date.today() + timedelta(days=14)).isoformat()
        ticket = create_ticket(
            client, admin_headers, str(employee["id"]), travel_date=future
        )
        ticket = advance_ticket(client, admin_headers, ticket, "submitted")

        response = client.get(
            "/v1/pending-tickets/tracker?ahead_days=365", headers=admin_headers
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert "as_of" in body and "counts" in body and "items" in body
        assert set(body["counts"]) >= {"submitted", "approved", "rejected"}
        match = next((row for row in body["items"] if row["ticket_id"] == ticket["id"]), None)
        assert match is not None
        assert match["application_status"] == "submitted"
        assert isinstance(match["version"], int)
        # Leave status is a desk key (localizable), not an English label.
        assert match["leave_status"] in {
            "",
            "upcoming",
            "on_leave",
            "due_back",
            "overdue",
            "returned",
            "cancelled",
        }

    def test_employee_forbidden(
        self, client: TestClient, employee_headers: dict[str, str]
    ) -> None:
        response = client.get(
            "/v1/pending-tickets/tracker", headers=employee_headers
        )
        assert response.status_code in {401, 403, 422}

    def test_ahead_days_bound(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        response = client.get(
            "/v1/pending-tickets/tracker?ahead_days=366", headers=admin_headers
        )
        assert response.status_code == 422

    def test_past_days_bound(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        response = client.get(
            "/v1/pending-tickets/tracker?past_days=366", headers=admin_headers
        )
        assert response.status_code == 422

    def test_paid_not_listed(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        employee = create_employee(client, admin_headers)
        future = (date.today() + timedelta(days=10)).isoformat()
        ticket = create_ticket(
            client, admin_headers, str(employee["id"]), travel_date=future
        )
        ticket = advance_ticket(
            client, admin_headers, ticket, "submitted", "approved", "paid"
        )
        response = client.get(
            "/v1/pending-tickets/tracker?ahead_days=365", headers=admin_headers
        )
        assert response.status_code == 200
        ids = {row["ticket_id"] for row in response.json()["items"]}
        assert ticket["id"] not in ids
