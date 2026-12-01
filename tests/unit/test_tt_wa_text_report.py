"""Plain-text WhatsApp attendance reports: manager gets own team first, then one HR summary."""

from __future__ import annotations

import json
from datetime import date, datetime
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.application.tt_alert_dispatch import evaluate_alerts_text_reports
from airfare_management.application.tt_wa_text_report import (
    ManagerIndex,
    ReportLine,
    format_hr_report,
    format_manager_report,
)
from airfare_management.config import Settings
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.security import issue_access_token
from airfare_management.infrastructure.time_tracking_schema import (
    TtAlertQueueRow,
    TtAlertRuleRow,
    TtAttendanceDayRow,
    TtCompanyAlertSettingsRow,
    TtShiftRow,
)

DAY = date(2026, 10, 25)


def _emp(code: str, name: str, manager: str = "", active: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(), code=code, full_name=name, reporting_officer_id=manager, active=active, deleted_at=None
    )


def test_manager_is_found_by_name_even_with_extra_spaces_or_by_code() -> None:
    boss = _emp("0010", "NAVEEN KUMAR KAMMARI")
    index = ManagerIndex([boss, _emp("0011", "Ali", "naveen kumar  kammari"), _emp("0012", "Sara", "0010")])
    assert index.lookup(_emp("0011", "Ali", "NAVEEN KUMAR  KAMMARI")) == ("NAVEEN KUMAR KAMMARI", boss)
    assert index.lookup(_emp("0012", "Sara", "0010")) == ("NAVEEN KUMAR KAMMARI", boss)
    assert index.lookup(_emp("0013", "Omar", "SOMEONE ELSE")) == ("SOMEONE ELSE", None)
    assert index.lookup(_emp("0014", "Huda", "")) == ("", None)


def test_duplicate_manager_names_are_not_guessed() -> None:
    index = ManagerIndex([_emp("1", "JOHN SMITH"), _emp("2", "JOHN SMITH")])
    assert index.lookup(_emp("3", "X", "JOHN SMITH"))[1] is None


def _late(name: str, code: str, manager: str, minutes: int = 22) -> ReportLine:
    return ReportLine(
        employee_id=code, name=name, code=code, kind="late", shift_start="08:00",
        first_in=datetime(2026, 10, 25, 8, minutes), late_minutes=minutes, manager=manager,
    )


def _absent(name: str, code: str, manager: str) -> ReportLine:
    return ReportLine(employee_id=code, name=name, code=code, kind="no_punch", shift_start="08:00", manager=manager)


def test_manager_message_is_short_and_lists_only_the_team() -> None:
    text = format_manager_report(
        alert_type="late", work_date=DAY, manager_name="QASIM JAWAD MAKI",
        lines=[_absent("Sara", "0456", "QASIM JAWAD MAKI"), _late("Ali Hassan", "0123", "QASIM JAWAD MAKI")],
        late_after=15, company_name="ACME",
    )
    assert text.splitlines()[:2] == ["*Late today* - Sun 25 Oct 2026", "Hi Qasim, your team: 2"]
    assert "Came late (1)\n1. Ali Hassan (0123) - in 08:22, shift 08:00, 22 min late" in text
    assert "Not in yet (1)\n2. Sara (0456) - shift 08:00, no punch" in text
    assert "Late = clock-in more than 15 min after shift start." in text
    assert text.endswith("- ACME HR")


def test_hr_summary_groups_by_manager_and_says_who_was_informed() -> None:
    lines = [
        _late("Ali", "0123", "QASIM"),
        _late("Bilal", "0124", "QASIM", 30),
        _absent("Sara", "0456", "NAVEEN"),
        _late("Omar", "0789", ""),
    ]
    text = format_hr_report(alert_type="late", work_date=DAY, lines=lines, managers_sent={"QASIM"}, late_after=15)
    assert "HR summary: 4 people (came late 3, not in yet 1)" in text
    assert "*QASIM* (2) - sent to manager" in text
    assert "*NAVEEN* (1) - manager has no WhatsApp" in text
    assert text.index("*NAVEEN*") < text.index("*No reporting manager* (1)")
    assert "Managers informed: 1 of 2." in text and "Add manager WhatsApp numbers" in text


def test_hr_summary_is_capped_for_whatsapp() -> None:
    lines = [_late(f"E{i}", f"{i:04d}", "M") for i in range(70)]
    text = format_hr_report(alert_type="late", work_date=DAY, lines=lines, managers_sent=set(), late_after=15)
    assert "60. " in text and "61. " not in text
    assert "...and 10 more." in text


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


def _seed(session, work_date: date) -> dict[str, EmployeeRow]:
    stamp = datetime(2026, 1, 1)
    cid = DEFAULT_COMPANY_ID

    def emp(code: str, name: str, manager: str = "", whatsapp: str = "") -> EmployeeRow:
        return EmployeeRow(
            id=uuid4(), company_id=cid, code=code, full_name=name, join_date=date(2020, 1, 1),
            reporting_officer_id=manager, whatsapp_mobile=whatsapp, created_at=stamp, updated_at=stamp,
        )

    people = {
        "boss": emp("M01", "QASIM JAWAD MAKI", whatsapp="97311110000"),
        "ali": emp("0123", "Ali Hassan", "QASIM  JAWAD MAKI"),
        "sara": emp("0456", "Sara Noor", "QASIM JAWAD MAKI"),
        "omar": emp("0789", "Omar Khan", "NAVEEN KUMAR"),
    }
    shift = TtShiftRow(company_id=cid, code="DAY", name="Day", start_time="08:00", end_time="17:00")
    session.add_all([*people.values(), shift])
    session.add(TtCompanyAlertSettingsRow(company_id=cid, hr_whatsapp="97399990000", alert_buffer_minutes=15))
    session.add_all(
        [
            TtAlertRuleRow(company_id=cid, alert_type="late", anchor="shift_start", offset_minutes=0, recipients="both", template_key="tt_late"),
            TtAlertRuleRow(company_id=cid, alert_type="not_reported_1h", anchor="shift_start", offset_minutes=60, recipients="both", template_key="tt_nr"),
        ]
    )
    session.flush()

    def day(e: EmployeeRow, status: str, first_in: datetime | None, late: int = 0) -> TtAttendanceDayRow:
        return TtAttendanceDayRow(
            company_id=cid, employee_id=e.id, work_date=work_date, shift_id=shift.id,
            first_in=first_in, late_minutes=late, status=status,
        )

    at = lambda h, m: datetime(work_date.year, work_date.month, work_date.day, h, m)  # noqa: E731
    session.add_all(
        [
            day(people["ali"], "Late", at(8, 40), 40),
            day(people["sara"], "Absent", None),
            day(people["omar"], "Late", at(8, 25), 25),
        ]
    )
    session.commit()
    return people


def _queued(session) -> list[dict]:
    rows = session.scalars(select(TtAlertQueueRow).order_by(TtAlertQueueRow.created_at))
    return [json.loads(r.payload_json) for r in rows]


def _clock(monkeypatch, hour: int, minute: int = 0) -> None:
    from airfare_management.application import tt_alert_dispatch

    monkeypatch.setattr(tt_alert_dispatch, "_local_now", lambda _tz: datetime(2026, 10, 25, hour, minute))


def test_wave_goes_to_manager_first_then_hr_and_never_repeats(monkeypatch) -> None:
    client, _ = _client()
    work_date = DAY
    _clock(monkeypatch, 11)
    with client.app.state.session_factory() as session:
        people = _seed(session, work_date)
        assert evaluate_alerts_text_reports(session, company_id=DEFAULT_COMPANY_ID, work_date=work_date) == 4
        session.commit()
        sent = _queued(session)
        assert [(p["to"], p["template_key"]) for p in sent] == [
            ("97311110000", "tt_late_text"),
            ("97399990000", "tt_late_text"),
            ("97311110000", "tt_not_reported_1h_text"),
            ("97399990000", "tt_not_reported_1h_text"),
        ]
        manager_late, hr_late = sent[0]["text"], sent[1]["text"]
        assert "Ali Hassan (0123)" in manager_late and "Sara Noor (0456)" in manager_late
        assert "Omar Khan" not in manager_late
        assert "*QASIM JAWAD MAKI* (2) - sent to manager" in hr_late
        assert "*NAVEEN KUMAR* (1) - manager has no WhatsApp" in hr_late
        assert all("media_path" not in p for p in sent)

        assert evaluate_alerts_text_reports(session, company_id=DEFAULT_COMPANY_ID, work_date=work_date) == 0

        sara = session.scalar(select(TtAttendanceDayRow).where(TtAttendanceDayRow.employee_id == people["sara"].id))
        sara.first_in = datetime(work_date.year, work_date.month, work_date.day, 10, 5)
        sara.status = "Late"
        session.commit()
        assert evaluate_alerts_text_reports(session, company_id=DEFAULT_COMPANY_ID, work_date=work_date) == 2
        session.commit()
        resolved = [p for p in _queued(session) if p["template_key"] == "tt_resolved_text"]
        assert [p["template_key"] for p in resolved] == ["tt_resolved_text", "tt_resolved_text"]
        assert "*Now clocked in*" in resolved[0]["text"] and "Sara Noor (0456) - in 10:05" in resolved[0]["text"]
        assert "Ali Hassan" not in resolved[0]["text"]


def test_no_late_or_not_in_alerts_after_the_shift_has_ended(monkeypatch) -> None:
    client, _ = _client()
    _clock(monkeypatch, 18)
    with client.app.state.session_factory() as session:
        _seed(session, DAY)
        assert evaluate_alerts_text_reports(session, company_id=DEFAULT_COMPANY_ID, work_date=DAY) == 0


def test_nothing_is_sent_before_late_rule_plus_buffer(monkeypatch) -> None:
    client, _ = _client()
    _clock(monkeypatch, 8, 29)
    with client.app.state.session_factory() as session:
        _seed(session, DAY)
        assert evaluate_alerts_text_reports(session, company_id=DEFAULT_COMPANY_ID, work_date=DAY) == 0


def test_managers_api_lists_teams_and_saves_whatsapp() -> None:
    client, headers = _client()
    with client.app.state.session_factory() as session:
        people = _seed(session, DAY)
        boss_id = str(people["boss"].id)
    params = {"company_id": DEFAULT_COMPANY_ID}
    rows = client.get("/v1/time-tracking/managers", headers=headers, params=params).json()
    assert [(r["manager"], r["team_size"], r["whatsapp"]) for r in rows] == [
        ("QASIM JAWAD MAKI", 2, "97311110000"),
        ("NAVEEN KUMAR", 1, ""),
    ]
    assert rows[1]["employee_id"] is None
    url = "/v1/time-tracking/managers/whatsapp"
    ok = client.put(url, headers=headers, json={**params, "employee_id": boss_id, "whatsapp": "+973 3333 4444"})
    assert ok.status_code == 200, ok.text and ok.json()["whatsapp"] == "97333334444"
    bad = client.put(url, headers=headers, json={**params, "employee_id": boss_id, "whatsapp": "123"})
    assert bad.status_code >= 400
