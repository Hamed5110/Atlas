"""Shift master rules: route type, weekly off days, overtime; and deleting all assignments."""

from __future__ import annotations

from datetime import date, datetime, time
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.domain.time_attendance import (
    OvertimeRule,
    PunchEvent,
    compute_day,
    format_weekly_off,
    late_after_setting,
    parse_weekly_off,
    shift_from_strings,
    should_enqueue_late_wa,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.security import issue_access_token
from airfare_management.infrastructure.time_tracking_schema import TtEmployeeShiftRow, TtShiftRow

THURSDAY = date(2026, 10, 29)
FRIDAY = date(2026, 10, 30)


def office(*, ot: OvertimeRule | None = None, off: str = "FRI"):
    return shift_from_strings("08:00", "17:00", grace_minutes=15, half_day_minutes=540, weekly_off_days=off, overtime=ot)


def day(work_date: date, clock_in: time, clock_out: time, window) -> object:
    punches = [
        PunchEvent("IN", datetime.combine(work_date, clock_in)),
        PunchEvent("OUT", datetime.combine(work_date, clock_out)),
    ]
    return compute_day(work_date=work_date, punches=punches, shift=window, calendar_type=None)


FOCUS_OT = OvertimeRule(enabled=True, min_minutes=30, max_minutes=900, after_minutes=540)


def test_late_after_15_minutes_counts_from_shift_start() -> None:
    """08:00 shift, 15 minute rule: on time up to 08:15:59; 08:16 is 16 minutes late (Focus counts the same)."""
    window = office()
    assert day(THURSDAY, time(8, 15, 59), time(17, 30), window).status == "Present"
    assert day(THURSDAY, time(8, 15, 59), time(17, 30), window).late_minutes == 0
    late = day(THURSDAY, time(8, 16), time(17, 30), window)
    assert (late.status, late.late_minutes) == ("Late", 16)
    assert day(THURSDAY, time(8, 40), time(17, 30), window).late_minutes == 40
    assert day(THURSDAY, time(7, 50), time(17, 30), window).late_minutes == 0
    assert late_after_setting(None) == 15 and late_after_setting(0) == 0


def test_weekly_off_days_parse_and_format() -> None:
    assert parse_weekly_off("FRI, sat") == frozenset({4, 5})
    assert parse_weekly_off("") == frozenset()
    assert format_weekly_off({5, 4}) == "FRI,SAT"


def test_shift_weekly_off_is_a_weekly_off_without_alerts() -> None:
    result = compute_day(work_date=FRIDAY, punches=[], shift=office(), calendar_type=None)
    assert result.status == "Weekly Off"
    assert not should_enqueue_late_wa(
        now_local=datetime(2026, 10, 30, 12), fire_at=datetime(2026, 10, 30, 8, 30),
        status=result.status, late_minutes=0, first_in=None,
    )
    assert compute_day(work_date=THURSDAY, punches=[], shift=office(), calendar_type=None).status == "Absent"


def test_overtime_counts_after_the_working_minutes_from_shift_start() -> None:
    result = day(THURSDAY, time(7, 30), time(18, 20), office(ot=FOCUS_OT))
    assert result.status == "Present" and result.overtime_minutes == 80  # 08:00-18:20 is 620, minus 540

    early = OvertimeRule(enabled=True, min_minutes=30, max_minutes=900, after_minutes=540, before_shift=True)
    assert day(THURSDAY, time(7, 30), time(18, 20), office(ot=early)).overtime_minutes == 110


def test_overtime_minimum_cap_and_disabled() -> None:
    assert day(THURSDAY, time(8), time(17, 20), office(ot=FOCUS_OT)).overtime_minutes == 0  # 20 < 30 minimum
    capped = OvertimeRule(enabled=True, min_minutes=30, max_minutes=60, after_minutes=540)
    assert day(THURSDAY, time(8), time(20), office(ot=capped)).overtime_minutes == 60
    assert day(THURSDAY, time(8), time(20), office()).overtime_minutes == 0
    after_shift_length = OvertimeRule(enabled=True, min_minutes=0)
    assert day(THURSDAY, time(8), time(17, 45), office(ot=after_shift_length)).overtime_minutes == 45


def test_work_on_the_weekly_off_is_all_overtime() -> None:
    result = day(FRIDAY, time(9), time(13), office(ot=FOCUS_OT))
    assert (result.status, result.worked_minutes, result.overtime_minutes) == ("Weekly Off", 240, 240)
    assert day(FRIDAY, time(9), time(13), office()).overtime_minutes == 0


def _client() -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="a" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
    )
    client = TestClient(create_app(settings))
    return client, {"Authorization": f"Bearer {issue_access_token(uuid4(), {'admin'}, settings)}"}


def test_api_saves_route_weekly_off_and_overtime() -> None:
    client, headers = _client()
    body = {
        "company_id": DEFAULT_COMPANY_ID, "code": "OTS", "name": "OT Showroom", "start_time": "08:00",
        "end_time": "17:00", "grace_minutes": 15, "half_day_minutes": 540, "shift_type": "regular",
        "weekly_off_days": ["SAT", "FRI"], "ot_enabled": True, "ot_min_minutes": 30, "ot_max_minutes": 900,
        "ot_after_minutes": 540, "ot_before_shift": False,
    }
    created = client.post("/v1/time-tracking/shifts", headers=headers, json=body)
    assert created.status_code == 201, created.text
    route = client.post(
        "/v1/time-tracking/shifts", headers=headers,
        json={**body, "code": "RTE", "name": "(R) Showroom", "end_time": "13:00", "shift_type": "route", "ot_enabled": False},
    )
    assert route.status_code == 201, route.text
    rule = client.get("/v1/time-tracking/alert-settings", headers=headers, params={"company_id": DEFAULT_COMPANY_ID}).json()
    assert rule["late_after_minutes"] == 15
    saved = client.put(
        "/v1/time-tracking/alert-settings", headers=headers,
        json={"company_id": DEFAULT_COMPANY_ID, "late_after_minutes": 10, "alert_buffer_minutes": 0},
    )
    assert saved.status_code == 200, saved.text
    rule = client.get("/v1/time-tracking/alert-settings", headers=headers, params={"company_id": DEFAULT_COMPANY_ID}).json()
    assert (rule["late_after_minutes"], rule["alert_buffer_minutes"]) == (10, 0)
    listed = {s["code"]: s for s in client.get("/v1/time-tracking/shifts", headers=headers, params={"company_id": DEFAULT_COMPANY_ID}).json()}
    assert listed["OTS"]["weekly_off_days"] == ["FRI", "SAT"]
    assert (listed["OTS"]["ot_enabled"], listed["OTS"]["ot_max_minutes"], listed["OTS"]["ot_after_minutes"]) == (True, 900, 540)
    assert listed["RTE"]["shift_type"] == "route"
    bad = client.post("/v1/time-tracking/shifts", headers=headers, json={**body, "code": "BAD", "weekly_off_days": ["FRIDAY"]})
    assert bad.status_code == 422


def test_delete_all_assignments_needs_the_phrase_and_can_take_route_days_only() -> None:
    client, headers = _client()
    factory = client.app.state.session_factory
    with factory() as session:
        regular = TtShiftRow(company_id=DEFAULT_COMPANY_ID, code="REG", name="Showroom", start_time="08:00", end_time="17:00")
        route = TtShiftRow(company_id=DEFAULT_COMPANY_ID, code="RTE", name="(R) Showroom", start_time="08:00", end_time="13:00", shift_type="route")
        stamp = datetime(2026, 1, 1)
        emp = EmployeeRow(
            id=uuid4(), company_id=DEFAULT_COMPANY_ID, code="T001", full_name="Test Employee",
            join_date=date(2020, 1, 1), created_at=stamp, updated_at=stamp,
        )
        session.add_all([regular, route, emp])
        session.flush()
        session.add_all(
            [
                TtEmployeeShiftRow(company_id=DEFAULT_COMPANY_ID, employee_id=emp.id, shift_id=regular.id, effective_from=date(2026, 10, 25)),
                TtEmployeeShiftRow(company_id=DEFAULT_COMPANY_ID, employee_id=emp.id, shift_id=route.id, effective_from=THURSDAY, effective_to=THURSDAY),
                TtEmployeeShiftRow(company_id=DEFAULT_COMPANY_ID, employee_id=emp.id, shift_id=route.id, effective_from=date(2026, 11, 5), effective_to=date(2026, 11, 5)),
            ]
        )
        session.commit()

    url = "/v1/time-tracking/employee-shifts/delete-all"
    refused = client.post(url, headers=headers, json={"company_id": DEFAULT_COMPANY_ID, "scope": "all", "confirm": "yes"})
    assert refused.status_code >= 400

    routes = client.post(url, headers=headers, json={"company_id": DEFAULT_COMPANY_ID, "scope": "route", "confirm": "DELETE"})
    assert routes.status_code == 200, routes.text
    assert routes.json()["removed"] == 2
    left = client.get("/v1/time-tracking/employee-shifts", headers=headers, params={"company_id": DEFAULT_COMPANY_ID}).json()
    assert [(a["shift_code"], a["shift_type"]) for a in left] == [("REG", "regular")]

    everything = client.post(url, headers=headers, json={"company_id": DEFAULT_COMPANY_ID, "scope": "all", "confirm": "delete"})
    assert everything.json()["removed"] == 1
    with factory() as session:
        rows = list(session.scalars(select(TtEmployeeShiftRow)))
        assert len(rows) == 3 and all(r.deleted_at is not None for r in rows)
