"""Unit tests for unified punch-miss / leave→attendance / OT process helpers."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from airfare_management.application.tt_workplace import (
    absence_type_for_leave_code,
    create_ot_request,
    decide_ot_request,
)
from airfare_management.domain.models import DomainError


@pytest.mark.parametrize(
    "code,expected",
    [
        ("ANNUAL", "annual"),
        ("SICK", "sick"),
        ("UNPAID", "unpaid"),
        ("AIRFARE", "airfare_leave"),
        ("OTHER", "other"),
        (None, "other"),
    ],
)
def test_absence_type_for_leave_code(code: str | None, expected: str) -> None:
    assert absence_type_for_leave_code(code) == expected


class _OtSession:
    def __init__(self) -> None:
        self._store: dict[str, object] = {}
        self.added: list[object] = []
        self._calls = 0
        self._day = SimpleNamespace(
            overtime_minutes=45, approved_overtime_minutes=0, computed_at=None
        )
        self._emp = SimpleNamespace(
            id=uuid4(), company_id="0001", deleted_at=None, code="E1"
        )

    def get(self, model: type, key: object) -> object | None:
        name = getattr(model, "__name__", "")
        if "Employee" in name:
            return self._emp if str(key) == str(self._emp.id) else None
        return self._store.get(str(key))

    def scalar(self, _q: object) -> object | None:
        # create_ot_request: 1st = pending check (None), 2nd = attendance day
        # decide_ot_request: attendance day for mirror
        self._calls += 1
        if self._calls == 1:
            return None
        return self._day

    def add(self, row: object) -> None:
        self.added.append(row)
        rid = getattr(row, "id", None)
        if rid:
            self._store[str(rid)] = row

    def flush(self) -> None:
        return None


def test_create_ot_rejects_short_reason() -> None:
    session = _OtSession()
    with pytest.raises(DomainError):
        create_ot_request(
            session,  # type: ignore[arg-type]
            company_id="0001",
            employee_id=str(session._emp.id),
            work_date=date(2026, 3, 1),
            requested_minutes=60,
            reason="no",
            requester="ess",
        )


def test_decide_ot_approve_mirrors_minutes() -> None:
    session = _OtSession()
    row = create_ot_request(
        session,  # type: ignore[arg-type]
        company_id="0001",
        employee_id=str(session._emp.id),
        work_date=date(2026, 3, 1),
        requested_minutes=90,
        reason="Project go-live",
        requester="ess",
    )
    session._store[row.id] = row
    decided = decide_ot_request(
        session,  # type: ignore[arg-type]
        request_id=row.id,
        company_id="0001",
        decision="approve",
        actor="manager1",
    )
    assert decided.status == "approved"
    assert decided.approved_minutes == 90
    # Calculated OT stays separate; payable OT lands on approved_overtime_minutes.
    assert session._day.overtime_minutes == 45
    assert session._day.approved_overtime_minutes == 90
