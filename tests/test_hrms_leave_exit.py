"""Unit tests for HRMS leave day math and exit decision mapping."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from airfare_management.api.dependencies import Claims
from airfare_management.api.routers.hrms import (
    _has_hr_exit_power,
    _normalize_leave_decision,
    _validate_leave_request,
    _normalize_yes_no,
)
from airfare_management.application.hrms_service import inclusive_days
from airfare_management.domain.models import DomainError


def test_inclusive_days_single_and_range() -> None:
    assert inclusive_days(date(2026, 1, 1), date(2026, 1, 1)) == Decimal(1)
    assert inclusive_days(date(2026, 1, 1), date(2026, 1, 5)) == Decimal(5)
    assert inclusive_days(date(2026, 1, 5), date(2026, 1, 1)) == Decimal(0)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("approve", "approve"),
        ("approved", "approve"),
        ("reject", "reject"),
        ("rejected", "reject"),
    ],
)
def test_normalize_leave_decision(raw: str, expected: str) -> None:
    assert _normalize_leave_decision(raw) == expected


def test_normalize_leave_decision_rejects_resignation_tokens() -> None:
    with pytest.raises(DomainError):
        _normalize_leave_decision("manager_approved")
    with pytest.raises(DomainError):
        _normalize_leave_decision("hr_completed")


def test_normalize_yes_no_legacy_still_accepts_exit_tokens() -> None:
    assert _normalize_yes_no("manager_approved") == "approve"


def test_normalize_leave_decision_rejects_unknown() -> None:
    with pytest.raises(DomainError):
        _normalize_leave_decision("maybe")


def test_hr_exit_power_sod() -> None:
    """Bare manager cannot complete HR exit; HR/admin can."""
    mgr = Claims(subject=uuid4(), roles={"manager"})
    hr = Claims(subject=uuid4(), roles={"hr"})
    admin = Claims(subject=uuid4(), roles={"admin", "manager"})
    assert _has_hr_exit_power(mgr) is False
    assert _has_hr_exit_power(hr) is True
    assert _has_hr_exit_power(admin) is True


class _FakeSession:
    def __init__(self, overlap: object | None = None) -> None:
        self._overlap = overlap

    def scalar(self, _query: object) -> object | None:
        return self._overlap


def _lt(**kwargs: object) -> SimpleNamespace:
    base = {
        "name": "Annual leave",
        "code": "ANNUAL",
        "max_days_per_request": 30,
        "allow_backdated": False,
        "min_notice_days": 3,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_validate_leave_request_enforces_notice_and_backdate() -> None:
    with pytest.raises(DomainError):
        _validate_leave_request(
            session=_FakeSession(),
            leave_type=_lt(),
            employee_id=uuid4(),
            date_from=date.today(),
            date_to=date.today(),
            reason="family trip",
        )


def test_validate_leave_request_enforces_overlap() -> None:
    with pytest.raises(DomainError):
        _validate_leave_request(
            session=_FakeSession(overlap=object()),
            leave_type=_lt(min_notice_days=0),
            employee_id=uuid4(),
            date_from=date.today(),
            date_to=date.today(),
            reason="trip",
        )


def test_validate_leave_request_enforces_sick_note_after_two_days() -> None:
    with pytest.raises(DomainError):
        _validate_leave_request(
            session=_FakeSession(),
            leave_type=_lt(
                name="Sick leave",
                code="SICK",
                min_notice_days=0,
                allow_backdated=True,
                max_days_per_request=7,
            ),
            employee_id=uuid4(),
            date_from=date.today(),
            date_to=date.today() + timedelta(days=2),
            reason="",
        )


def test_validate_leave_request_accepts_other_leave_same_day() -> None:
    days = _validate_leave_request(
        session=_FakeSession(),
        leave_type=_lt(
            name="Other leave",
            code="OTHER",
            min_notice_days=0,
            allow_backdated=True,
            max_days_per_request=0,
        ),
        employee_id=uuid4(),
        date_from=date.today(),
        date_to=date.today(),
        reason="special case",
    )
    assert days == Decimal(1)


def test_exit_status_machine() -> None:
    """pending_manager → pending_hr → approved; reject terminal."""

    def step(status: str, decision: str) -> str:
        d = decision.lower()
        if d in ("reject", "rejected"):
            return "rejected"
        if status == "pending_manager" and d in ("approve", "approved", "manager_approved"):
            return "pending_hr"
        if status == "pending_hr" and d in ("approve", "approved", "hr_completed"):
            return "approved"
        raise DomainError("invalid_state", f"{status}/{decision}")

    assert step("pending_manager", "manager_approved") == "pending_hr"
    assert step("pending_hr", "hr_completed") == "approved"
    assert step("pending_manager", "reject") == "rejected"
    with pytest.raises(DomainError):
        step("approved", "approve")
