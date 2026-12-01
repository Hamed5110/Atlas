"""Focus day-by-day roster -> Time Tracking shift assignments (active Focus shifts only)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from airfare_management.application.focus_roster_import import (
    LOOKAHEAD_DAYS,
    Segment,
    apply_roster,
    build_segments,
    focus_day,
    from_focus_day,
    plan_roster,
    resolve_day,
)
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.time_tracking_schema import TtEmployeeShiftRow, TtShiftRow

COMPANY = "0001"
START = date(2026, 10, 25)  # Sunday
UNTIL = date(2026, 12, 31)


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def weekly(base: int, thursday: int | None, start: date = START, end: date = UNTIL + timedelta(days=LOOKAHEAD_DAYS)) -> dict[date, int]:
    """Focus-style roster: base shift, a different one on Thursdays (weekday 3)."""
    return {d: (thursday if thursday is not None and d.weekday() == 3 else base) for d in days(start, end)}


def shift(code: str, *, active: bool = True) -> TtShiftRow:
    return TtShiftRow(id=f"id-{code}", company_id=COMPANY, code=code, name=code, start_time="08:00", end_time="17:00", is_active=active, deleted_at=None)


def employee(code: str) -> EmployeeRow:
    stamp = datetime(2026, 1, 1)
    return EmployeeRow(
        id=uuid4(), company_id=COMPANY, code=code, full_name=f"Employee {code}", join_date=date(2020, 1, 1),
        created_at=stamp, updated_at=stamp,
    )


def assignment(emp: EmployeeRow, shift_row: TtShiftRow, start: date, end: date | None = None) -> TtEmployeeShiftRow:
    return TtEmployeeShiftRow(
        id=f"as-{emp.code}-{start.isoformat()}", company_id=COMPANY, employee_id=emp.id, shift_id=shift_row.id,
        effective_from=start, effective_to=end, deleted_at=None,
    )


SHIFTS = {c: shift(c) for c in ("001", "FS028", "FS035", "FS072", "FS074", "FS055")}


def test_focus_dates_round_trip() -> None:
    assert focus_day(date(2023, 12, 26)) == 132582426
    assert from_focus_day(132582426) == date(2023, 12, 26)


def test_weekly_thursday_shift_becomes_one_base_plus_dated_thursdays() -> None:
    daily = {d: ("FS035" if d.weekday() == 3 else "FS028") for d in days(START, UNTIL + timedelta(days=LOOKAHEAD_DAYS))}
    segments = build_segments(daily, START, UNTIL, UNTIL + timedelta(days=LOOKAHEAD_DAYS))
    assert segments[0] == Segment(START, None, "FS028")
    thursdays = [s for s in segments[1:]]
    assert all(s.shift_code == "FS035" and s.start == s.end and s.start.weekday() == 3 for s in thursdays)
    assert len(thursdays) == sum(1 for d in days(START, UNTIL) if d.weekday() == 3)
    assert all(resolve_day(segments, d) == daily[d] for d in days(START, UNTIL))


def test_permanent_change_and_gaps_replay_exactly() -> None:
    change = date(2026, 11, 15)
    gap = set(days(date(2026, 12, 1), date(2026, 12, 3)))
    daily = {d: (None if d in gap else ("FS072" if d >= change else "FS028")) for d in days(START, UNTIL + timedelta(days=LOOKAHEAD_DAYS))}
    segments = build_segments(daily, START, UNTIL, UNTIL + timedelta(days=LOOKAHEAD_DAYS))
    assert segments[0] == Segment(START, change - timedelta(days=1), "FS028")
    assert all(resolve_day(segments, d) == daily[d] for d in days(START, UNTIL))


def test_plan_matches_focus_and_skips_inactive_shift_days() -> None:
    emps = {c: employee(c) for c in ("0015", "0086", "0003", "0288", "2009")}
    plan = plan_roster(
        start=START, until=UNTIL, employees=list(emps.values()),
        focus_codes={"0015", "0086", "0003", "0288"},
        focus_days={
            "0015": weekly(28, 35),
            "0086": weekly(33, 35),  # 33 is not active in Focus, so not imported
            "0003": weekly(72, None),
        },
        shifts_by_code=SHIFTS,
        assignments=[assignment(emps["0003"], SHIFTS["001"], date(2026, 1, 1))],
    )
    by = {line.employee_code: line for line in plan}
    assert by["0015"].action == "assign" and by["0015"].main_shift == "FS028"
    assert set(by["0015"].exception_shifts) == {"FS035"}
    assert by["0086"].action == "assign" and by["0086"].main_shift == "FS035"
    assert by["0086"].days_without_shift == sum(1 for d in days(START, UNTIL) if d.weekday() != 3)
    assert by["0003"].action == "replace" and by["0003"].close_ids == ["as-0003-2026-01-01"]
    assert by["0288"].action == "skip_no_roster"
    assert by["2009"].action == "skip_not_in_focus"


def test_code_shared_by_two_live_focus_employees_is_not_guessed() -> None:
    emp = employee("0225")
    line = plan_roster(
        start=START, until=UNTIL, employees=[emp], focus_codes={"0225"}, focus_days={"0225": weekly(72, None)},
        shifts_by_code=SHIFTS, assignments=[], ambiguous_codes=frozenset({"0225"}),
    )[0]
    assert line.action == "conflict" and not line.segments


def test_route_days_on_the_weekly_off_or_far_ahead_keep_the_regular_shift() -> None:
    """Old Focus route documents put (R) rows on Fridays and on days a year ahead."""
    shifts = {
        "FS028": TtShiftRow(id="id-FS028", company_id=COMPANY, code="FS028", name="Showroom", start_time="08:00",
                            end_time="17:00", is_active=True, deleted_at=None, shift_type="regular", weekly_off_days="FRI"),
        "FS035": TtShiftRow(id="id-FS035", company_id=COMPANY, code="FS035", name="(R) Showroom", start_time="08:00",
                            end_time="13:00", is_active=True, deleted_at=None, shift_type="route", weekly_off_days="FRI"),
    }
    route_until = START + timedelta(days=LOOKAHEAD_DAYS)
    focus = {d: (35 if d.weekday() in (3, 4) else 28) for d in days(START, UNTIL + timedelta(days=LOOKAHEAD_DAYS))}
    line = plan_roster(
        start=START, until=UNTIL, employees=[employee("0015")], focus_codes={"0015"}, focus_days={"0015": focus},
        shifts_by_code=shifts, assignments=[], route_until=route_until,
    )[0]
    assert line.action == "assign" and line.main_shift == "FS028"
    route_days = {d for d in days(START, UNTIL) if resolve_day(line.segments, d) == "FS035"}
    assert route_days == {d for d in days(START, route_until) if d.weekday() == 3}
    fridays_and_late = sum(1 for d in days(START, UNTIL) if d.weekday() == 4 or (d.weekday() == 3 and d > route_until))
    assert line.route_days_dropped == fridays_and_late
    assert all(s.start == s.end for s in line.segments if s.shift_code == "FS035")

    everyday = plan_roster(
        start=START, until=UNTIL, employees=[employee("0254")], focus_codes={"0254"},
        focus_days={"0254": weekly(35, None)}, shifts_by_code=shifts, assignments=[], route_until=route_until,
    )[0]
    assert everyday.main_shift == "FS035" and everyday.route_days_dropped == 0
    assert everyday.segments == [Segment(START, None, "FS035")]

    thursdays_only = {d: 35 for d in days(START, UNTIL + timedelta(days=LOOKAHEAD_DAYS)) if d.weekday() == 3}
    occasional = plan_roster(
        start=START, until=UNTIL, employees=[employee("0086")], focus_codes={"0086"},
        focus_days={"0086": thursdays_only}, shifts_by_code=shifts, assignments=[], route_until=route_until,
    )[0]
    kept = {d for d in days(START, UNTIL) if resolve_day(occasional.segments, d) == "FS035"}
    assert kept == {d for d in days(START, route_until) if d.weekday() == 3}


def test_later_hcm_plan_is_not_overwritten_unless_asked() -> None:
    emp = employee("0015")
    later = assignment(emp, SHIFTS["FS074"], date(2026, 11, 1))
    kwargs = dict(
        start=START, until=UNTIL, employees=[emp], focus_codes={"0015"}, focus_days={"0015": weekly(28, 35)},
        shifts_by_code=SHIFTS, assignments=[later],
    )
    assert plan_roster(**kwargs)[0].action == "conflict"
    replaced = plan_roster(**kwargs, replace_future=True)[0]
    assert replaced.action == "replace" and replaced.delete_ids == [later.id]


def test_apply_then_rerun_is_a_no_op_and_attendance_sees_focus_shifts() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        shifts = {c: shift(c) for c in ("001", "FS028", "FS035")}
        a, b = employee("0015"), employee("0003")
        session.add_all([*shifts.values(), a, b])
        session.flush()
        old = assignment(b, shifts["001"], date(2026, 1, 1))
        session.add(old)
        session.flush()
        kwargs = dict(
            start=START, until=UNTIL, employees=[a, b], focus_codes={"0015", "0003"},
            focus_days={"0015": weekly(28, 35), "0003": weekly(28, None)}, shifts_by_code=shifts,
        )
        plan = plan_roster(**kwargs, assignments=[old])
        applied = apply_roster(session, COMPANY, START, plan, shifts)
        session.commit()
        assert applied["assign"] == 1 and applied["replace"] == 1

        rows = list(session.scalars(select(TtEmployeeShiftRow).where(TtEmployeeShiftRow.deleted_at.is_(None))))
        assert old.effective_to == START - timedelta(days=1)
        code_of = {s.id: s.code for s in shifts.values()}
        mine = [Segment(r.effective_from, r.effective_to, code_of[r.shift_id]) for r in rows if r.employee_id == a.id]
        thursday = date(2026, 10, 29)
        assert resolve_day(mine, thursday) == "FS035"
        assert resolve_day(mine, thursday + timedelta(days=1)) == "FS028"
        assert resolve_day(mine, START - timedelta(days=1)) is None

        rerun = plan_roster(**kwargs, assignments=rows)
        assert {line.action for line in rerun} == {"keep"}
