"""True-mode Time Tracking red-team V&V — live identity, connection, sync diagnostics.

Does not print passwords. Uses app settings + TestClient / optional live :3389.
"""

from __future__ import annotations

import os
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true", "checks": [], "verdict": "UNKNOWN"}


def add(name: str, ok: bool, detail: str, **extra) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail, **extra})
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}: {detail}")


def main() -> int:
    from fastapi.testclient import TestClient

    from airfare_management.api.main import create_app
    from airfare_management.application.time_tracking_ops import (
        build_biometric_odbc_cs,
        diagnose_mssql_error,
        probe_biometric_connection,
    )
    from airfare_management.config import get_settings
    from airfare_management.infrastructure.secret_box import decrypt_secret
    from airfare_management.infrastructure.time_tracking_schema import TtBiometricConnectionRow
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session, sessionmaker

    # --- RT-T01: unit identity of ODBC builder (no network) ---
    cs = build_biometric_odbc_cs(
        host="192.168.10.15",
        port=1433,
        database_name="etrimetracklite1",
        username="ro_tt",
        password="x",
        trust_server_certificate=True,
    )
    add(
        "RT-T01_odbc_driver18_contract",
        "Encrypt=yes" in cs and "Trusted_Connection=no" in cs and "LoginTimeout=" in cs,
        "ODBC Driver 18 keywords present",
    )

    # --- RT-T02: diagnose known live error shapes ---
    d = diagnose_mssql_error("Login failed for user 'sa'. (18456)")
    add("RT-T02_diagnose_18456", d["code"] == "sql_login_failed", d["code"])

    app = create_app()
    client = TestClient(app)
    settings = get_settings()

    # --- RT-T03: auth identity ---
    login = client.post(
        "/v1/auth/login",
        json={
            "username": settings.bootstrap_admin_username,
            "password": settings.bootstrap_admin_password,
        },
    )
    add("RT-T03_admin_login", login.status_code == 200, f"HTTP {login.status_code}")
    if login.status_code != 200:
        REPORT["verdict"] = "FAIL"
        _write()
        return 1
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    companies = client.get("/v1/companies", headers=headers)
    add("RT-T04_companies_list", companies.status_code == 200 and len(companies.json()) > 0, f"HTTP {companies.status_code} count={len(companies.json()) if companies.status_code==200 else 0}")
    company = companies.json()[0]
    cid = company["id"]
    add(
        "RT-T05_company_identity",
        bool(cid) and bool(company.get("code")),
        f"{company.get('code')} id={cid}",
    )

    # --- RT-T06: saved connection identity (no password in output) ---
    conn_resp = client.get(f"/v1/time-tracking/connection?company_id={cid}", headers=headers)
    conn_body = conn_resp.json() if conn_resp.status_code == 200 else {}
    configured = bool(conn_body.get("configured"))
    add(
        "RT-T06_connection_configured",
        conn_resp.status_code == 200,
        f"HTTP {conn_resp.status_code} configured={configured} host={conn_body.get('host')} db={conn_body.get('database_name')} user={conn_body.get('username')} company={conn_body.get('company_code')}",
    )

    # --- RT-T07: Test Connection using saved encrypted secret ---
    test = client.post(
        "/v1/time-tracking/connection/test",
        headers=headers,
        json={"company_id": cid, "password": os.environ.get("TT_DEVICE_PASSWORD", "")},
    )
    test_body = test.json() if test.status_code == 200 else {"error": test.text[:200]}
    test_ok = bool(test_body.get("ok"))
    add(
        "RT-T07_test_connection_live",
        test.status_code == 200,
        f"HTTP {test.status_code} ok={test_ok} code={test_body.get('diagnosis_code')} err={(test_body.get('error') or '')[:180]}",
        hint=test_body.get("hint"),
    )

    # --- RT-T08: direct probe with decrypted secret (true mode) ---
    engine = create_engine(str(settings.database_url), pool_pre_ping=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    with SessionLocal() as session:
        row = session.scalar(
            select(TtBiometricConnectionRow).where(TtBiometricConnectionRow.company_id == str(cid))
        )
        if row is None:
            add("RT-T08_direct_probe", False, "No biometric connection row saved for company")
        else:
            pwd = decrypt_secret(row.password_encrypted)
            probe = probe_biometric_connection(
                host=row.host,
                port=row.port,
                database_name=row.database_name,
                username=row.username,
                password=pwd,
                table_name=row.table_name or "esslpunchlog",
                trust_server_certificate=bool(row.trust_server_certificate),
                timeout_seconds=10,
            )
            add(
                "RT-T08_direct_probe",
                bool(probe.get("ok")),
                f"ok={probe.get('ok')} sample_id={probe.get('sample_max_iAttendanceId')} diag={probe.get('diagnosis_code')} err={(probe.get('error') or probe.get('message') or '')[:200]}",
                hint=probe.get("hint"),
            )

    # --- RT-T09: Sync Now (bounded fetch — must not hang) ---
    import httpx

    sync_client = TestClient(app, timeout=120.0)
    sync = sync_client.post(f"/v1/time-tracking/sync?company_id={cid}", headers=headers)
    sync_body = sync.json() if sync.content else {}
    if sync.status_code == 200:
        sync_ok = bool(sync_body.get("ok"))
    else:
        sync_ok = False
    add(
        "RT-T09_sync_now",
        sync.status_code in (200, 422),
        f"HTTP {sync.status_code} ok={sync_body.get('ok')} detail={(sync_body.get('detail') or sync_body.get('error') or '')[:200]} fetched={sync_body.get('fetched')} inserted={sync_body.get('inserted')} rejected={sync_body.get('rejected')}",
    )

    # --- RT-T10: sync-runs + health strip ---
    runs = client.get(f"/v1/time-tracking/sync-runs?company_id={cid}&limit=5", headers=headers)
    runs_body = runs.json() if runs.status_code == 200 else []
    last_err = ""
    if runs_body:
        last_err = (runs_body[0].get("error_message") or runs_body[0].get("status") or "")[:200]
    add(
        "RT-T10_sync_runs",
        runs.status_code == 200,
        f"HTTP {runs.status_code} n={len(runs_body)} last={last_err}",
    )

    health = client.get(f"/v1/time-tracking/health?company_id={cid}", headers=headers)
    hb = health.json() if health.status_code == 200 else {}
    add(
        "RT-T11_health_strip",
        health.status_code == 200,
        f"failures={hb.get('consecutive_failures')} last_success={hb.get('last_success_at')} watermark={hb.get('last_watermark')}",
    )

    # --- RT-T12: attendance days for today ---
    today = date.today().isoformat()
    days = client.get(
        f"/v1/time-tracking/days?company_id={cid}&date_from={today}&date_to={today}&limit=20",
        headers=headers,
    )
    day_body = days.json() if days.status_code == 200 else {}
    rows = day_body.get("rows") or []
    with_punch = sum(1 for r in rows if r.get("first_in"))
    add(
        "RT-T12_attendance_punches",
        days.status_code == 200,
        f"HTTP {days.status_code} rows={len(rows)} with_first_in={with_punch}",
    )

    fails = [c for c in REPORT["checks"] if not c["ok"]]
    # True-mode gate: connection+sync must work for GREEN; network may amber
    critical = {"RT-T03_admin_login", "RT-T05_company_identity", "RT-T06_connection_configured"}
    crit_fail = [c for c in fails if c["name"] in critical]
    if crit_fail:
        REPORT["verdict"] = "RED"
    elif not test_ok or not sync_ok:
        REPORT["verdict"] = "AMBER"
    elif with_punch == 0:
        REPORT["verdict"] = "AMBER"
    else:
        REPORT["verdict"] = "GREEN"

    REPORT["summary"] = {
        "company_id": cid,
        "company_code": company.get("code"),
        "configured": configured,
        "test_ok": test_ok,
        "sync_ok": sync_ok,
        "with_first_in": with_punch,
        "consecutive_failures": hb.get("consecutive_failures"),
    }
    _write()
    print(f"\nVERDICT: {REPORT['verdict']}")
    return 0 if REPORT["verdict"] != "RED" else 2


def _write() -> None:
    out = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_TRUE_MODE_VV.json")
    out.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    raise SystemExit(main())
