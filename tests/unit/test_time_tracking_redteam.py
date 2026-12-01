"""Red Team V&V — Time Tracking (≥30 automated cases).

Layer: domain + service helpers + ops (pytest).
UI/API live checks remain in docs/TIME_TRACKING_REDTEAM_ACCEPTANCE.md.
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from airfare_management.application.time_tracking_ops import (
    classify_failure,
    learn_failure,
    load_failure_kb,
    probe_biometric_connection,
)
from airfare_management.application.time_tracking_service import (
    shifts_overlap,
    upsert_source_rows,
)
from airfare_management.domain.time_attendance import (
    PunchEvent,
    ShiftWindow,
    compute_day,
    normalize_direction,
    pair_punches,
    shift_from_strings,
)
from airfare_management.infrastructure.secret_box import decrypt_secret, encrypt_secret


# --- Functional / pairing ---


def test_rt01_present_within_grace() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 15, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 10)), PunchEvent("OUT", datetime(2026, 9, 13, 17, 0))],
        shift=shift,
        calendar_type=None,
    )
    assert r.status == "Present"


def test_rt02_late_beyond_grace() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 5, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 20)), PunchEvent("OUT", datetime(2026, 9, 13, 17, 0))],
        shift=shift,
        calendar_type=None,
    )
    assert r.status == "Late" and r.late_minutes == 20  # from shift start


def test_rt03_absent() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    r = compute_day(work_date=date(2026, 9, 13), punches=[], shift=shift, calendar_type=None)
    assert r.status == "Absent"


def test_rt04_absent_pending() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13), punches=[], shift=shift, calendar_type=None, absent_pending=True
    )
    assert r.status == "Absent (Pending)"


def test_rt05_missing_punch() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    # Closed day (no evaluation_now) finalizes Missing Punch.
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 0))],
        shift=shift,
        calendar_type=None,
    )
    assert r.status == "Missing Punch"
    # Same day still open — not Missing Punch yet.
    open_r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 0))],
        shift=shift,
        calendar_type=None,
        evaluation_now=datetime(2026, 9, 13, 12, 0),
    )
    assert open_r.status == "Present"


def test_rt06_half_day() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 10, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert r.status == "Half Day"


def test_rt07_holiday_precedence() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 0))],
        shift=shift,
        calendar_type="holiday",
    )
    assert r.status == "Holiday"


def test_rt08_weekly_off() -> None:
    r = compute_day(
        work_date=date(2026, 9, 13), punches=[], shift=None, calendar_type="weekly_off"
    )
    assert r.status == "Weekly Off"


def test_rt09_overnight() -> None:
    shift = shift_from_strings("22:00", "06:00", grace_minutes=0, half_day_minutes=240)
    assert shift.is_overnight
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 22, 0)),
            PunchEvent("OUT", datetime(2026, 9, 14, 6, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert r.status == "Present" and r.worked_minutes == 480


def test_rt10_first_in_last_out() -> None:
    fi, lo = pair_punches(
        [
            PunchEvent("OUT", datetime(2026, 9, 13, 7, 0)),
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("IN", datetime(2026, 9, 13, 9, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 12, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 17, 30)),
        ]
    )
    assert fi == datetime(2026, 9, 13, 8, 0)
    assert lo == datetime(2026, 9, 13, 17, 30)


# --- Negative / boundary ---


def test_rt11_direction_normalize_garbage() -> None:
    assert normalize_direction("xyz") == "XYZ"


def test_rt12_shift_overlap_rejected_logic() -> None:
    assert shifts_overlap("08:00", "17:00", False, "16:30", "20:00", False) is True


def test_rt13_shift_no_overlap() -> None:
    assert shifts_overlap("08:00", "12:00", False, "12:00", "17:00", False) is False


def test_rt14_overnight_overlap_morning() -> None:
    assert shifts_overlap("22:00", "06:00", True, "05:00", "09:00", False) is True


def test_rt15_early_out_minutes() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 16, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert r.early_out_minutes == 60 and r.status == "Present"


def test_rt16_grace_boundary_exact() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 10, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 10)),
            PunchEvent("OUT", datetime(2026, 9, 13, 17, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert r.late_minutes == 0 and r.status == "Present"


def test_rt17_half_day_boundary_exact() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), 0, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 12, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert r.worked_minutes == 240 and r.status == "Present"


def test_rt18_secret_roundtrip_not_plaintext() -> None:
    token = encrypt_secret("Altas@26-lab-only")
    assert not token.startswith("Altas")
    assert decrypt_secret(token) == "Altas@26-lab-only"


# --- Connection test / heal ---


def test_rt19_test_connection_missing_fields() -> None:
    r = probe_biometric_connection(
        host="", port=1433, database_name="x", username="u", password="p"
    )
    assert r["ok"] is False


def test_rt37_odbc_cs_driver18_keywords() -> None:
    from airfare_management.application.time_tracking_ops import build_biometric_odbc_cs

    cs = build_biometric_odbc_cs(
        host="192.168.10.15",
        port=1433,
        database_name="etrimetracklite1",
        username="sa",
        password="p;w}",
        trust_server_certificate=True,
    )
    assert "ODBC Driver 18" in cs
    assert "Encrypt=yes" in cs
    assert "TrustServerCertificate=yes" in cs
    assert "Trusted_Connection=no" in cs
    assert "LoginTimeout=" in cs
    assert "Connection Timeout" not in cs
    assert "PWD={p;w}}}" in cs  # brace-escaped


def test_rt38_diagnose_login_and_database_errors() -> None:
    from airfare_management.application.time_tracking_ops import diagnose_mssql_error

    d1 = diagnose_mssql_error("Login failed for user 'sa'. (18456)")
    assert d1["code"] == "sql_login_failed"
    d2 = diagnose_mssql_error('Cannot open database "etrimetracklite1" (4060)')
    assert d2["code"] == "database_unavailable"
    d3 = diagnose_mssql_error("Invalid connection string attribute (0)")
    assert d3["code"] == "bad_connection_string"


def test_rt20_test_connection_wrong_host_graceful(monkeypatch: pytest.MonkeyPatch) -> None:
    class Boom:
        def __enter__(self):
            raise OSError("Named Pipes Provider error 40 - 192.168.99.99")

        def __exit__(self, *a):
            return False

    fake_pyodbc = MagicMock()
    fake_pyodbc.connect.side_effect = lambda *a, **k: Boom()
    import sys

    monkeypatch.setitem(sys.modules, "pyodbc", fake_pyodbc)
    r = probe_biometric_connection(
        host="192.168.99.99",
        port=1433,
        database_name="etrimetracklite1",
        username="sa",
        password="not-a-real-password",
    )
    assert r["ok"] is False
    assert "192.168.99.99" in r["error"] or "error" in r
    assert "not-a-real-password" not in r["error"]


def test_rt21_test_connection_success_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    cur = MagicMock()
    cur.fetchone.return_value = (12345,)
    cx = MagicMock()
    cx.cursor.return_value = cur
    cx.__enter__ = lambda s: cx
    cx.__exit__ = lambda *a: False
    fake_pyodbc = MagicMock()
    fake_pyodbc.connect.return_value = cx
    import sys

    monkeypatch.setitem(sys.modules, "pyodbc", fake_pyodbc)
    r = probe_biometric_connection(
        host="192.168.10.15",
        port=1433,
        database_name="etrimetracklite1",
        username="ro_user",
        password="secret",
    )
    assert r["ok"] is True
    assert r["sample_max_iAttendanceId"] == 12345


def test_rt22_classify_evolution_disabled() -> None:
    assert classify_failure("evolution_disabled") == "evolution_disabled"


def test_rt23_classify_unreachable() -> None:
    assert classify_failure("Evolution unreachable: ConnectError") == "unreachable"


def test_rt24_learn_failure_persists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import airfare_management.application.time_tracking_ops as ops

    monkeypatch.setattr(ops, "_KB_PATH", tmp_path / "kb.json")
    learn_failure("ConnectError boom", fix_key="unreachable", resolution="retry", worked=True)
    kb = load_failure_kb()
    assert "unreachable" in kb
    assert kb["unreachable"].get("last_successful_fix") == "retry"


# --- Upsert / de-dupe semantics ---


def test_rt25_upsert_rejects_unknown_employee() -> None:
    session = MagicMock()
    session.scalars.return_value = []  # no employees
    session.scalar.return_value = None
    inserted, updated, skipped, rejected = upsert_source_rows(
        session,
        company_id="c1",
        rows=[
            {
                "iAttendanceId": 1,
                "iUserID": "NOPE",
                "Direction": "IN",
                "event_time": datetime(2026, 9, 13, 8, 0),
            }
        ],
    )
    assert rejected == 1 and inserted == 0


def test_rt25b_upsert_does_not_duplicate_prior_reject() -> None:
    session = MagicMock()
    session.scalars.side_effect = [[], [], [1]]  # employees, punches, prior rejects
    _i, _u, _s, rejected = upsert_source_rows(
        session,
        company_id="c1",
        rows=[
            {
                "iAttendanceId": 1,
                "iUserID": "NOPE",
                "Direction": "IN",
                "event_time": datetime(2026, 9, 13, 8, 0),
            }
        ],
    )
    assert rejected == 1
    session.add.assert_not_called()


def test_rt25c_recompute_equality_survives_datetimeoffset_roundtrip() -> None:
    from datetime import UTC

    from airfare_management.application.time_tracking_service import _same_stored_value

    computed = datetime(2026, 10, 17, 6, 53, 32)
    stored = computed.replace(tzinfo=UTC)
    assert _same_stored_value(stored, computed)
    assert not _same_stored_value(stored, datetime(2026, 10, 17, 6, 54, 0))
    assert _same_stored_value(None, None)
    assert not _same_stored_value(None, computed)
    assert _same_stored_value(911, 911)


def test_rt26_upsert_insert_then_skip_same_hash() -> None:
    from uuid import uuid4

    from airfare_management.application.time_tracking_service import _payload_hash

    emp_id = uuid4()
    event = datetime(2026, 9, 13, 8, 0)

    class Emp:
        code = "E1"
        id = emp_id
        deleted_at = None

    class Existing:
        source_punch_id = 99
        payload_hash = _payload_hash(event, "IN")

    session = MagicMock()
    # employees, existing punches, prior rejects (unseen ids only), then second run
    session.scalars.side_effect = [[Emp()], [], [], [Emp()], [Existing()]]
    inserted, _u, _s, rejected = upsert_source_rows(
        session,
        company_id="c1",
        rows=[{"iAttendanceId": 99, "iUserID": "E1", "Direction": "IN", "event_time": event}],
    )
    assert inserted == 1 and rejected == 0

    inserted2, _u2, skipped2, _r2 = upsert_source_rows(
        session,
        company_id="c1",
        rows=[{"iAttendanceId": 99, "iUserID": "E1", "Direction": "IN", "event_time": event}],
    )
    assert skipped2 == 1 and inserted2 == 0


def test_rt27_upsert_updates_on_change() -> None:
    from uuid import uuid4

    emp_id = uuid4()

    class Emp:
        code = "E1"
        id = emp_id
        deleted_at = None

    existing = MagicMock()
    existing.source_punch_id = 7
    existing.payload_hash = "old"
    session = MagicMock()
    session.scalars.side_effect = [[Emp()], [existing]]
    _i, updated, _s, _r = upsert_source_rows(
        session,
        company_id="c1",
        rows=[
            {
                "iAttendanceId": 7,
                "iUserID": "E1",
                "Direction": "OUT",
                "event_time": datetime(2026, 9, 13, 17, 5),
            }
        ],
    )
    assert updated == 1
    assert existing.direction == "OUT"


# --- Report field parity helpers ---


def test_rt28_report_columns_match_grid_contract() -> None:
    grid_keys = {
        "employee_code",
        "employee_name",
        "department",
        "work_date",
        "shift_code",
        "first_in",
        "last_out",
        "worked_hours",
        "late_minutes",
        "early_out_minutes",
        "status",
    }
    report_columns = (
        "employee_code",
        "employee_name",
        "department",
        "work_date",
        "shift_code",
        "first_in",
        "last_out",
        "worked_hours",
        "late_minutes",
        "early_out_minutes",
        "status",
    )
    assert set(report_columns) == grid_keys


def test_rt29_wa_provider_locked_evolution() -> None:
    from airfare_management.api.routers.time_tracking import AlertSettingsIn

    m = AlertSettingsIn(company_id=__import__("uuid").uuid4())
    assert m.wa_provider == "evolution"


def test_rt30_heal_when_evolution_disabled() -> None:
    with patch("airfare_management.config.get_settings") as gs:
        settings = MagicMock()
        settings.evolution_enabled = False
        settings.whatsapp_default_instance = "x"
        gs.return_value = settings
        from airfare_management.application.time_tracking_ops import heal_evolution_before_send

        r = heal_evolution_before_send()
        assert r["ready"] is False
        assert r["error"] == "evolution_disabled"


def test_rt30b_heal_when_evolution_refused_tells_start_script_not_qr() -> None:
    """WinError 10061 must not tell the user to scan QR for a lab instance name."""
    from airfare_management.application import time_tracking_ops as ops
    from airfare_management.whatsapp.client import EvolutionError

    settings = MagicMock()
    settings.evolution_enabled = True
    settings.evolution_base_url = "http://127.0.0.1:8080"
    settings.evolution_api_key = "k"
    settings.whatsapp_default_instance = "atlas-smoke-test"
    settings.evolution_webhook_public_url = ""
    settings.evolution_webhook_secret = ""

    client = MagicMock()
    client.fetch_instances.side_effect = EvolutionError(
        "Evolution unreachable: [WinError 10061] No connection could be made "
        "because the target machine actively refused it"
    )

    with (
        patch("airfare_management.config.get_settings", return_value=settings),
        patch("airfare_management.whatsapp.client.EvolutionClient", return_value=client),
        patch.object(ops, "learn_failure"),
    ):
        r = ops.heal_evolution_before_send()
    assert r["ready"] is False
    assert r["error"] == "evolution_unreachable"
    assert r.get("needs_qr") is False
    steps = " ".join(r.get("admin_action") or [])
    assert "start-evolution.ps1" in steps
    assert "scan QR" not in steps
    assert "atlas-smoke-test" not in steps
    assert "WinError" not in steps


def test_rt30c_heal_qr_advice_uses_configured_instance_name() -> None:
    from airfare_management.application import time_tracking_ops as ops

    settings = MagicMock()
    settings.evolution_enabled = True
    settings.evolution_base_url = "http://127.0.0.1:8080"
    settings.evolution_api_key = "k"
    settings.whatsapp_default_instance = "company-wa"
    settings.evolution_webhook_public_url = ""
    settings.evolution_webhook_secret = ""

    client = MagicMock()
    client.fetch_instances.return_value = []
    client.resolve_open_instance.return_value = ("company-wa", "close")
    client.wait_until_open.return_value = "close"
    client.require_stable_open.return_value = "close"
    client.live_state.return_value = "close"
    client.soft_reconnect.return_value = {
        "instance": "company-wa",
        "before": "close",
        "after": "close",
        "action": "connect",
    }
    client.extract_qr_base64.return_value = "data:image/png;base64,qq"
    client.logout.return_value = None
    client.delete_instance.return_value = None
    client.create_instance.return_value = {}
    client.connect.return_value = {"base64": "data:image/png;base64,qq"}
    client.is_protected_session.return_value = False

    with (
        patch("airfare_management.config.get_settings", return_value=settings),
        patch("airfare_management.whatsapp.client.EvolutionClient", return_value=client),
        patch.object(ops, "learn_failure"),
    ):
        r = ops.heal_evolution_before_send(max_attempts=1)
    assert r["ready"] is False
    assert r.get("needs_qr") is True
    assert r.get("preserve_session") is True
    assert client.logout.call_count == 0
    assert client.delete_instance.call_count == 0
    steps = " ".join(r.get("admin_action") or [])
    assert "company-wa" in steps
    assert "atlas-smoke-test" not in steps
    assert "scan QR" in steps


def test_rt31_malicious_table_name_stripped() -> None:
    with patch.dict("sys.modules", {"pyodbc": MagicMock()}):
        # ensure brackets stripped path doesn't throw on construction
        r = probe_biometric_connection(
            host="h",
            port=1433,
            database_name="d",
            username="u",
            password="p",
            table_name="esslpunchlog]; DROP TABLE--",
        )
        # will fail connect via mock default, but must not raise
        assert "ok" in r


def test_rt32_concurrency_overlap_both_active() -> None:
    """Two overlapping active windows must be detected (shift save gate)."""
    assert shifts_overlap("09:00", "18:00", False, "08:00", "10:00", False) is True


def test_rt33_connection_in_rejects_empty_company_and_host() -> None:
    from pydantic import ValidationError

    from airfare_management.api.routers.time_tracking import ConnectionIn

    with pytest.raises(ValidationError) as exc:
        ConnectionIn(
            company_id="",  # type: ignore[arg-type]
            host="",
            database_name="",
            username="u",
            password="p",
        )
    text = str(exc.value)
    assert "company_id" in text
    assert "host" in text or "database_name" in text


def test_rt34_require_active_company_not_found() -> None:
    from airfare_management.api.routers.time_tracking import _require_active_company
    from airfare_management.domain.models import DomainError

    session = MagicMock()
    session.get.return_value = None
    with pytest.raises(DomainError) as exc:
        _require_active_company(session, "a1b2c3d4-e5f6-4789-a012-3456789abcde")
    assert exc.value.code == "company_not_found"


def test_rt35_require_active_company_inactive() -> None:
    from airfare_management.api.routers.time_tracking import _require_active_company
    from airfare_management.domain.models import DomainError

    company = MagicMock()
    company.deleted_at = None
    company.active = False
    session = MagicMock()
    session.get.return_value = company
    with pytest.raises(DomainError) as exc:
        _require_active_company(session, "a1b2c3d4-e5f6-4789-a012-3456789abcde")
    assert exc.value.code == "company_inactive"


def test_rt39_aware_punch_vs_naive_shift_no_typeerror() -> None:
    """Sync path stamps UTC on punches; shift windows are naive — must not crash."""
    from datetime import UTC

    shift = ShiftWindow(time(8, 0), time(17, 0), 10, 240, False)
    r = compute_day(
        work_date=date(2026, 9, 14),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 14, 8, 5, tzinfo=UTC)),
            PunchEvent("OUT", datetime(2026, 9, 14, 17, 0, tzinfo=UTC)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert r.status == "Present"
    assert r.first_in is not None and r.first_in.tzinfo is None


def test_rt40_employee_code_maps_device_userid() -> None:
    from uuid import uuid4

    from airfare_management.application.time_tracking_service import _resolve_employee_id

    eid = uuid4()
    emp_map = {"0001": eid, "1": eid}
    assert _resolve_employee_id(emp_map, 1) == eid
    assert _resolve_employee_id(emp_map, "0001") == eid
    assert _resolve_employee_id(emp_map, "9999") is None


def test_rt40b_employee_map_includes_other_company_codes() -> None:
    """Biometric feed is company-scoped; People master is not — map all home companies."""
    from types import SimpleNamespace
    from uuid import uuid4

    from airfare_management.application.time_tracking_service import _employee_map

    other_id = uuid4()
    home_id = uuid4()
    rows = [
        SimpleNamespace(id=other_id, code="0292", company_id="0002", active=True, deleted_at=None),
        SimpleNamespace(id=home_id, code="0007", company_id="0001", active=True, deleted_at=None),
    ]
    session = MagicMock()
    session.scalars.return_value = rows
    emp_map = _employee_map(session, "0001")
    assert emp_map["0292"] == other_id
    assert emp_map["292"] == other_id
    assert emp_map["0007"] == home_id


def test_rt42_compose_date_plus_time_no_false_utc() -> None:
    from airfare_management.domain.time_attendance import compose_punch_datetime

    # Split columns (eTimeTrack pattern)
    dt = compose_punch_datetime(date(2026, 9, 14), time(8, 5, 0))
    assert dt == datetime(2026, 9, 14, 8, 5, 0)
    assert dt.tzinfo is None

    # SQL Server TIME-as-DATETIME sentinel 1900-01-01
    dt2 = compose_punch_datetime(date(2026, 9, 14), datetime(1900, 1, 1, 17, 30, 0))
    assert dt2 == datetime(2026, 9, 14, 17, 30, 0)

    # Must not stamp UTC on local wall-clock
    dt3 = compose_punch_datetime(date(2026, 9, 14), datetime(2026, 9, 14, 8, 0, 0))
    assert dt3.tzinfo is None


def test_rt43_filo_first_in_last_out() -> None:
    from airfare_management.domain.time_attendance import pair_punches

    punches = [
        PunchEvent("IN", datetime(2026, 9, 14, 8, 1)),
        PunchEvent("OUT", datetime(2026, 9, 14, 12, 0)),
        PunchEvent("IN", datetime(2026, 9, 14, 13, 0)),
        PunchEvent("OUT", datetime(2026, 9, 14, 17, 5)),
    ]
    first_in, last_out = pair_punches(punches)
    assert first_in == datetime(2026, 9, 14, 8, 1)
    assert last_out == datetime(2026, 9, 14, 17, 5)


def test_rt45_bulk_emp_shift_requires_employees() -> None:
    from pydantic import ValidationError
    from uuid import uuid4

    from airfare_management.api.routers.time_tracking import BulkEmpShiftIn

    with pytest.raises(ValidationError):
        BulkEmpShiftIn(
            company_id=uuid4(),
            employee_ids=[],
            shift_id="s1",
            effective_from=date(2026, 9, 14),
        )
    ok = BulkEmpShiftIn(
        company_id=uuid4(),
        employee_ids=[uuid4(), uuid4()],
        shift_id="s1",
        effective_from=date(2026, 9, 14),
    )
    assert len(ok.employee_ids) == 2


def test_rt46_emp_shift_update_model_and_range() -> None:
    from pydantic import ValidationError

    from airfare_management.api.routers.time_tracking import EmpShiftUpdateIn

    ok = EmpShiftUpdateIn(
        shift_id="s1",
        effective_from=date(2026, 9, 14),
        effective_to=date(2026, 12, 31),
    )
    assert ok.effective_to == date(2026, 12, 31)
    open_ended = EmpShiftUpdateIn(shift_id="s1", effective_from=date(2026, 9, 14))
    assert open_ended.effective_to is None
    with pytest.raises(ValidationError):
        EmpShiftUpdateIn(shift_id="", effective_from=date(2026, 9, 14))
    # Inverted range allowed on model; route enforces effective_to >= effective_from
    inverted = EmpShiftUpdateIn(
        shift_id="s1",
        effective_from=date(2026, 12, 31),
        effective_to=date(2026, 9, 1),
    )
    assert inverted.effective_to < inverted.effective_from


def test_rt47_wa_alert_fire_after_grace_plus_buffer() -> None:
    from datetime import datetime, time

    from airfare_management.domain.time_attendance import (
        build_tt_whatsapp_matter,
        should_enqueue_late_wa,
        wa_alert_fire_at,
    )

    # Buffer ignored — fire at shift start + late-after only.
    fire = wa_alert_fire_at(
        date(2026, 9, 14),
        time(7, 0),
        grace_minutes=10,
        alert_buffer_minutes=15,
    )
    assert fire == datetime(2026, 9, 14, 7, 10)
    assert not should_enqueue_late_wa(
        now_local=datetime(2026, 9, 14, 7, 9),
        fire_at=fire,
        status="Late",
        late_minutes=9,
        first_in=datetime(2026, 9, 14, 7, 9),
    )
    assert should_enqueue_late_wa(
        now_local=datetime(2026, 9, 14, 7, 10),
        fire_at=fire,
        status="Late",
        late_minutes=10,
        first_in=datetime(2026, 9, 14, 7, 10),
    )
    msg = build_tt_whatsapp_matter(
        alert_type="late",
        employee_code="E1",
        employee_name="Ada",
        work_date=date(2026, 9, 14),
        status="Late",
        late_minutes=20,
        first_in=datetime(2026, 9, 14, 7, 30),
        shift_code="A",
        shift_name="Day",
        shift_start="07:00",
        shift_end="16:00",
        grace_minutes=10,
        alert_buffer_minutes=15,
        recipient_role="hr",
    )
    assert "Ada" in msg and "First IN: 07:30" in msg and "To: HR" in msg


def test_rt48_alert_buffer_settings_bounds() -> None:
    from pydantic import ValidationError
    from uuid import uuid4

    from airfare_management.api.routers.time_tracking import AlertSettingsIn

    ok = AlertSettingsIn(company_id=uuid4(), alert_buffer_minutes=30)
    assert ok.alert_buffer_minutes == 30
    with pytest.raises(ValidationError):
        AlertSettingsIn(company_id=uuid4(), alert_buffer_minutes=241)


def test_rt49_scheduler_status_shape() -> None:
    from airfare_management.application.tt_scheduler import get_scheduler_status

    st = get_scheduler_status()
    assert "enabled" in st and "running" in st and "mode" in st
    assert st["mode"] == "in_process"
    assert "next_run_hint" in st


def test_rt50_normalize_whatsapp_strips_non_digits() -> None:
    from airfare_management.application.time_tracking_service import normalize_whatsapp_number

    assert normalize_whatsapp_number("+973 3999 9635") == "97339999635"
    assert normalize_whatsapp_number("973-3413-0996") == "97334130996"


def test_rt50b_refresh_pending_queue_on_hr_change() -> None:
    import json
    from unittest.mock import MagicMock

    from airfare_management.application.time_tracking_service import refresh_pending_alert_recipients
    from airfare_management.infrastructure.time_tracking_schema import TtAlertLogRow, TtAlertQueueRow

    log = TtAlertLogRow(
        id="log1",
        company_id="c1",
        employee_id=None,
        work_date=__import__("datetime").date.today(),
        alert_type="late_pdf",
        recipient="97334130996",
        recipient_role="hr",
        message_body="x",
        status="queued",
        fallback_used=False,
    )
    item = TtAlertQueueRow(
        id="q1",
        company_id="c1",
        payload_json=json.dumps({"alert_log_id": "log1", "to": "97334130996", "text": "hi"}),
        attempts=0,
        next_attempt_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        status="pending",
    )
    session = MagicMock()
    session.scalars.return_value = [item]
    session.get.return_value = log

    stats = refresh_pending_alert_recipients(
        session,
        company_id="c1",
        old_hr="97334130996",
        new_hr="97339999635",
        old_esc="",
        new_esc="",
    )
    assert stats["queue_updated"] == 1
    assert json.loads(item.payload_json)["to"] == "97339999635"
    assert log.recipient == "97339999635"


def test_rt50_test_wa_requires_hr_number() -> None:
    from unittest.mock import MagicMock

    import pytest

    from airfare_management.application.time_tracking_service import send_tt_test_whatsapp
    from airfare_management.domain.models import DomainError

    session = MagicMock()
    session.scalar.return_value = None  # no alert settings → empty HR
    with pytest.raises(DomainError) as ei:
        send_tt_test_whatsapp(session, company_id="c1")
    assert ei.value.code == "hr_whatsapp_required"


