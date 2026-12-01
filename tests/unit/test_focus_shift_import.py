"""Focus shift master -> Time Tracking shift master: field mapping, plan and apply."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.application.focus_shift_import import (
    FocusShift,
    apply_plan,
    decode_focus_time,
    existing_shifts,
    grace_from_late_mark,
    plan_import,
    to_hcm_values,
)
from airfare_management.config import Settings
from airfare_management.domain.time_attendance import PunchEvent, compute_day, shift_from_strings
from airfare_management.infrastructure.database import Base
from airfare_management.infrastructure.security import issue_access_token
from airfare_management.infrastructure.time_tracking_schema import TtShiftRow

COMPANY = "0001"


def packed(hour: int, minute: int = 0) -> int:
    return (hour << 16) | (minute << 8)


def focus_shift(
    shift_id: int, *, active: bool | None = True, start: int = 7, end: int = 16, mark: str = "5", full: str = "6"
) -> FocusShift:
    return FocusShift(
        shift_id=shift_id,
        name=f"  Shift   {shift_id} ",
        is_active=active,
        working_in=packed(start),
        working_out=packed(end),
        late_mark=Decimal(mark),
        full_day_hours=Decimal(full),
    )


def test_focus_times_decode_from_packed_integers() -> None:
    assert decode_focus_time(524288) == "08:00"
    assert decode_focus_time(1114112) == "17:00"
    assert decode_focus_time(packed(7, 30)) == "07:30"
    with pytest.raises(ValueError):
        decode_focus_time(None)
    with pytest.raises(ValueError):
        decode_focus_time(packed(25))


def test_grace_is_one_less_than_the_focus_late_mark() -> None:
    assert grace_from_late_mark(Decimal("16")) == 15
    assert grace_from_late_mark(Decimal("5")) == 4
    assert grace_from_late_mark(Decimal("0")) == 0
    assert grace_from_late_mark(None) == 0


def test_imported_shift_marks_late_from_the_same_minute_as_focus() -> None:
    """Focus mark 16 on an 08:00 shift: 08:15:59 is on time, 08:16:00 is late."""
    values = to_hcm_values(focus_shift(28, start=8, end=17, mark="16"))
    window = shift_from_strings(
        values["start_time"],
        values["end_time"],
        grace_minutes=values["grace_minutes"],
        half_day_minutes=values["half_day_minutes"],
        is_overnight=values["is_overnight"],
    )
    day = date(2026, 10, 24)

    def status(clock_in: time) -> str:
        punches = [PunchEvent("IN", datetime.combine(day, clock_in)), PunchEvent("OUT", datetime.combine(day, time(17)))]
        return compute_day(work_date=day, punches=punches, shift=window, calendar_type=None).status

    assert status(time(8, 15, 59)) == "Present"
    assert status(time(8, 16, 0)) == "Late"


def test_half_day_threshold_is_the_focus_full_day_minimum() -> None:
    short = to_hcm_values(focus_shift(35, start=8, end=13, full="2.5"))
    assert short["full_day_minutes"] == 150
    assert short["half_day_minutes"] == 75
    long = to_hcm_values(focus_shift(80, start=7, end=18, full="9"))
    assert long["full_day_minutes"] == 540
    assert long["half_day_minutes"] == 270
    unset = to_hcm_values(focus_shift(1, start=7, end=10, full="0"))
    assert unset["full_day_minutes"] == 180
    assert unset["half_day_minutes"] == 90


def test_values_clean_the_name_and_detect_overnight() -> None:
    values = to_hcm_values(focus_shift(90, start=22, end=6))
    assert values["name"] == "Shift 90"
    assert values["is_overnight"] is True
    assert to_hcm_values(focus_shift(91))["is_overnight"] is False


def test_route_type_weekly_off_and_overtime_come_from_focus() -> None:
    route = replace(focus_shift(35, start=8, end=13), name="(R) Showroom -JUL-24", calendar_name="Friday/Half-day ")
    values = to_hcm_values(route)
    assert (values["shift_type"], values["weekly_off_days"], values["ot_enabled"]) == ("route", "FRI", False)

    ot = replace(
        focus_shift(39, start=8, end=17), name="OT Showroom -SEP-24", calendar_name="Friday/Saturday off",
        min_ot_hours=Decimal("0.5"), max_ot_hours=Decimal("15"), min_working_for_ot_hours=Decimal("9"), ot_before_shift=True,
    )
    v = to_hcm_values(ot)
    assert (v["shift_type"], v["weekly_off_days"]) == ("regular", "FRI,SAT")
    assert (v["ot_enabled"], v["ot_min_minutes"], v["ot_max_minutes"], v["ot_after_minutes"], v["ot_before_shift"]) == (
        True, 30, 900, 540, True,
    )
    assert to_hcm_values(focus_shift(77))["weekly_off_days"] == "FRI"


def test_plan_imports_only_active_shifts() -> None:
    shifts = [focus_shift(72), focus_shift(57, active=False), focus_shift(30, active=None), focus_shift(5, start=8, end=8)]
    plan = {item.code: item for item in plan_import(shifts, {})}
    assert plan["FS072"].action == "create"
    assert plan["FS057"].action == "skip_inactive"
    assert plan["FS030"].action == "skip_inactive"
    assert plan["FS005"].action == "invalid"


def test_plan_keeps_hr_edits_unless_asked_and_never_revives_deleted_shifts() -> None:
    values = to_hcm_values(focus_shift(72))
    same = TtShiftRow(code="FS072", deleted_at=None, **values)
    assert plan_import([focus_shift(72)], {"FS072": same})[0].action == "unchanged"

    edited = TtShiftRow(code="FS072", deleted_at=None, **{**values, "grace_minutes": 10})
    kept = plan_import([focus_shift(72)], {"FS072": edited})[0]
    assert kept.action == "unchanged" and kept.changes == {"grace_minutes": (10, 4)}
    assert plan_import([focus_shift(72)], {"FS072": edited}, update_existing=True)[0].action == "update"

    deleted = TtShiftRow(code="FS072", deleted_at=datetime(2026, 1, 1), **values)
    assert plan_import([focus_shift(72)], {"FS072": deleted}, update_existing=True)[0].action == "skip_deleted"

    retired = TtShiftRow(code="FS057", deleted_at=None, **values)
    assert plan_import([focus_shift(57, active=False)], {"FS057": retired})[0].action == "skip_inactive"
    assert plan_import([focus_shift(57, active=False)], {"FS057": retired}, update_existing=True)[0].action == "deactivate"


def test_apply_writes_fs_codes_beside_hcm_shifts_and_a_rerun_changes_nothing() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    shifts = [focus_shift(72), focus_shift(81, start=5, end=14), focus_shift(57, active=False)]
    with Session(engine) as session:
        session.add(TtShiftRow(company_id=COMPANY, code="001", name="Labour", start_time="07:00", end_time="16:00"))
        session.flush()
        counts = apply_plan(session, COMPANY, plan_import(shifts, existing_shifts(session, COMPANY)))
        session.commit()
        assert counts == {"create": 2, "skip_inactive": 1}
        rows = {r.code: r for r in session.scalars(select(TtShiftRow))}
        assert set(rows) == {"001", "FS072", "FS081"}
        assert (rows["FS081"].start_time, rows["FS081"].end_time, rows["FS081"].is_active) == ("05:00", "14:00", True)
        assert rows["001"].name == "Labour"

        again = apply_plan(session, COMPANY, plan_import(shifts, existing_shifts(session, COMPANY)))
        assert again == {"unchanged": 2, "skip_inactive": 1}


def test_api_accepts_active_shifts_that_share_hours() -> None:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="a" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
    )
    client = TestClient(create_app(settings))
    headers = {"Authorization": f"Bearer {issue_access_token(uuid4(), {'admin'}, settings)}"}
    base = {
        "company_id": DEFAULT_COMPANY_ID,
        "start_time": "08:00",
        "end_time": "17:00",
        "grace_minutes": 15,
        "half_day_minutes": 360,
    }
    office = client.post("/v1/time-tracking/shifts", headers=headers, json={**base, "code": "OFF", "name": "Office"})
    showroom = client.post("/v1/time-tracking/shifts", headers=headers, json={**base, "code": "SHW", "name": "Showroom"})
    assert office.status_code == 201, office.text
    assert showroom.status_code == 201, showroom.text
    edited = client.put(
        f"/v1/time-tracking/shifts/{showroom.json()['id']}",
        headers=headers,
        json={**base, "code": "SHW", "name": "Showroom", "start_time": "07:00", "end_time": "16:00"},
    )
    assert edited.status_code == 200, edited.text
    listed = client.get("/v1/time-tracking/shifts", headers=headers, params={"company_id": DEFAULT_COMPANY_ID}).json()
    assert {s["code"] for s in listed if s["is_active"]} >= {"OFF", "SHW"}


def test_inactive_focus_shift_still_rostered_is_imported() -> None:
    shifts = [focus_shift(33, active=False), focus_shift(34, active=False), focus_shift(35, active=None)]
    plan = {item.code: item.action for item in plan_import(shifts, {}, in_use=frozenset({33, 35}))}
    assert plan == {"FS033": "create", "FS034": "skip_inactive", "FS035": "create"}
