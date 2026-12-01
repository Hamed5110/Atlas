"""HRMS Red Team V&V — MSSQL presence + authenticated FE/BE smoke (no secrets printed)."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

ROOT = Path(r"C:\HCM Airfare")
BASE = "http://127.0.0.1:3389"
NEEDED_TABLES = (
    "hrms_org_unit",
    "hrms_position",
    "hrms_leave_type",
    "hrms_leave_balance",
    "hrms_leave_request",
    "hrms_resignation",
    "hrms_job",
    "hrms_candidate",
    "hrms_onboarding_task",
    "hrms_appraisal_cycle",
    "hrms_appraisal",
)
EMP_COLS = (
    "position_id",
    "sio_number",
    "bank_iban",
    "basic_salary",
    "hra",
    "special_duty_allowance",
    "monthly_salary",
)


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def req(method: str, path: str, data: dict | None = None, token: str | None = None):
    body = None if data is None else json.dumps(data).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "json" in ctype or (raw and raw[:1] in (b"{", b"[")):
                return resp.status, json.loads(raw.decode() or "null")
            return resp.status, {"bytes": len(raw), "content_type": ctype}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            payload = {"raw": raw[:300]}
        return exc.code, payload


def check(name: str, ok: bool, detail: str = "") -> bool:
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def main() -> int:
    env = load_env()
    fails = 0

    # —— MSSQL ——
    url = env.get("AIRFARE_DATABASE_URL", "")
    eng = create_engine(url)
    fails += 0 if check("mssql_dialect", eng.dialect.name == "mssql", eng.dialect.name) else 1
    insp = inspect(eng)
    tables = set(insp.get_table_names())
    missing = [t for t in NEEDED_TABLES if t not in tables]
    fails += 0 if check("hrms_tables_present", not missing, str(missing) if missing else "11/11") else 1
    emp_cols = {c["name"] for c in insp.get_columns("employees")} if "employees" in tables else set()
    emp_miss = [c for c in EMP_COLS if c not in emp_cols]
    fails += 0 if check("employee_hrms_columns", not emp_miss, str(emp_miss) if emp_miss else "ok") else 1
    with eng.connect() as conn:
        db, server = conn.execute(text("SELECT DB_NAME(), @@SERVERNAME")).fetchone()
        print(f"      db={db} server={server}")

    # —— Auth ——
    status, login = req(
        "POST",
        "/v1/auth/login",
        {
            "username": env.get("AIRFARE_BOOTSTRAP_ADMIN_USERNAME", "admin"),
            "password": env["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"],
        },
    )
    token = login.get("access_token") if isinstance(login, dict) else None
    fails += 0 if check("login", status == 200 and bool(token), str(status)) else 1
    if not token:
        return fails or 2

    # company
    status, companies = req("GET", "/v1/companies", token=token)
    rows = companies if isinstance(companies, list) else (companies.get("items") or companies.get("companies") or [])
    if not rows:
        status, companies = req("GET", "/v1/admin/companies", token=token)
        rows = companies if isinstance(companies, list) else (companies.get("items") or [])
    company_id = str(rows[0]["id"]) if rows else ""
    fails += 0 if check("company_resolve", bool(company_id), f"n={len(rows) if rows else 0}") else 1
    if not company_id:
        return fails

    # —— People home ——
    status, home = req("GET", f"/v1/hrms/people-home?company_id={company_id}", token=token)
    fails += 0 if check("people_home", status == 200 and "headcount" in (home or {}), str(status)) else 1

    # —— OM ——
    import uuid as _uuid

    code = f"RT{_uuid.uuid4().hex[:8].upper()}"
    status, unit = req(
        "POST",
        "/v1/hrms/org-units",
        {"company_id": company_id, "code": code, "name": "RedTeam Unit"},
        token=token,
    )
    fails += 0 if check("org_unit_create", status in (200, 201), str(status)) else 1
    status, pos = req(
        "POST",
        "/v1/hrms/positions",
        {
            "company_id": company_id,
            "code": f"P{code}"[:30],
            "title": "RedTeam Role",
            "org_unit_id": unit.get("id") if isinstance(unit, dict) else None,
        },
        token=token,
    )
    fails += 0 if check("position_create", status in (200, 201), str(status)) else 1
    status, chart = req("GET", f"/v1/hrms/org-chart?company_id={company_id}", token=token)
    fails += 0 if check("org_chart", status == 200 and "units" in (chart or {}), str(status)) else 1

    # —— Leave ——
    status, types = req("GET", f"/v1/hrms/leave-types?company_id={company_id}", token=token)
    fails += 0 if check("leave_types", status == 200 and isinstance(types, list) and len(types) >= 4, str(status)) else 1
    by_code = {str(t.get("code", "")).upper(): t for t in (types or [])} if isinstance(types, list) else {}
    fails += 0 if check("leave_default_annual", by_code.get("ANNUAL", {}).get("min_notice_days") == 3) else 1
    fails += 0 if check("leave_default_sick", by_code.get("SICK", {}).get("allow_backdated") is True) else 1
    fails += 0 if check("leave_default_other", "OTHER" in by_code and "UNPAID" in by_code) else 1
    status, emps = req("GET", f"/v1/employees?company_id={company_id}&limit=5", token=token)
    emp_list = emps if isinstance(emps, list) else (emps.get("items") if isinstance(emps, dict) else [])
    emp_id = str(emp_list[0]["id"]) if emp_list else ""
    fails += 0 if check("employee_sample", bool(emp_id), f"n={len(emp_list) if emp_list else 0}") else 1
    leave_type_id = types[0]["id"] if isinstance(types, list) and types else ""
    leave = {}
    status = 422
    for extra in range(0, 90, 7):
        offset_days = 14 + extra + (int(_uuid.uuid4().hex[:2], 16) % 5)
        d0 = (date.today() + timedelta(days=offset_days)).isoformat()
        d1 = (date.today() + timedelta(days=offset_days + 2)).isoformat()
        status, leave = req(
            "POST",
            "/v1/hrms/leave-requests",
            {
                "company_id": company_id,
                "employee_id": emp_id,
                "leave_type_id": leave_type_id,
                "date_from": d0,
                "date_to": d1,
                "reason": "redteam leave",
            },
            token=token,
        )
        if status in (200, 201):
            break
    fails += 0 if check("leave_create", status in (200, 201) and leave.get("id"), str(status)) else 1
    leave_id = leave.get("id") if isinstance(leave, dict) else None
    if leave_id:
        status, decided = req(
            "POST",
            f"/v1/hrms/leave-requests/{leave_id}/decide",
            {"decision": "approve"},
            token=token,
        )
        fails += 0 if check("leave_approve", status == 200 and decided.get("status") == "approved", str(status)) else 1
    status, whos = req("GET", f"/v1/hrms/whos-out?company_id={company_id}", token=token)
    fails += 0 if check("whos_out_shape", status == 200 and "people" in (whos or {}), str(status)) else 1
    status, annual_short = req(
        "POST",
        "/v1/hrms/leave-requests",
        {
            "company_id": company_id,
            "employee_id": emp_id,
            "leave_type_id": by_code["ANNUAL"]["id"],
            "date_from": (date.today() + timedelta(days=1)).isoformat(),
            "date_to": (date.today() + timedelta(days=1)).isoformat(),
            "reason": "too short notice",
        },
        token=token,
    )
    fails += 0 if check("annual_notice_rule", status == 422 and annual_short.get("code") == "policy_violation", str(status)) else 1
    status, sick_note = req(
        "POST",
        "/v1/hrms/leave-requests",
        {
            "company_id": company_id,
            "employee_id": emp_id,
            "leave_type_id": by_code["SICK"]["id"],
            "date_from": (date.today() + timedelta(days=3)).isoformat(),
            "date_to": (date.today() + timedelta(days=5)).isoformat(),
            "reason": "",
        },
        token=token,
    )
    fails += 0 if check("sick_note_rule", status == 422 and sick_note.get("code") == "policy_violation", str(status)) else 1
    status, other_leave = req(
        "POST",
        "/v1/hrms/leave-requests",
        {
            "company_id": company_id,
            "employee_id": emp_id,
            "leave_type_id": by_code["OTHER"]["id"],
            "date_from": (date.today() + timedelta(days=offset_days + 10)).isoformat(),
            "date_to": (date.today() + timedelta(days=offset_days + 10)).isoformat(),
            "reason": "special case",
        },
        token=token,
    )
    fails += 0 if check("other_leave_create", status in (200, 201), str(status)) else 1

    # —— Exit + MSS ——
    status, resign = req(
        "POST",
        "/v1/hrms/resignations",
        {
            "company_id": company_id,
            "employee_id": emp_id,
            "last_working_day": (date.today() + timedelta(days=30)).isoformat(),
            "reason": "redteam exit (will reject)",
        },
        token=token,
    )
    fails += 0 if check("resign_create", status in (200, 201) and resign.get("id"), str(status)) else 1
    rid = resign.get("id") if isinstance(resign, dict) else None
    status, inbox = req("GET", f"/v1/hrms/mss-inbox?company_id={company_id}", token=token)
    fails += 0 if check("mss_inbox", status == 200 and "leave" in (inbox or {}), str(status)) else 1
    if rid:
        status, rej = req(
            "POST",
            f"/v1/hrms/resignations/{rid}/decide",
            {"decision": "reject"},
            token=token,
        )
        fails += 0 if check("resign_reject", status == 200 and rej.get("status") == "rejected", str(status)) else 1

    # —— Payroll ——
    status, pay = req("GET", f"/v1/hrms/payroll-export?company_id={company_id}&format=json", token=token)
    fails += 0 if check("payroll_json", status == 200 and "rows" in (pay or {}), str(status)) else 1
    status, xlsx = req("GET", f"/v1/hrms/payroll-export?company_id={company_id}&format=xlsx", token=token)
    fails += 0 if check("payroll_xlsx", status == 200 and isinstance(xlsx, dict) and xlsx.get("bytes", 0) > 100, str(status)) else 1

    # —— Talent ——
    status, job = req(
        "POST",
        "/v1/hrms/jobs",
        {"company_id": company_id, "title": f"RedTeam Job {code}", "department": "QA"},
        token=token,
    )
    fails += 0 if check("job_create", status in (200, 201) and job.get("id"), str(status)) else 1
    jid = job.get("id") if isinstance(job, dict) else None
    if jid:
        status, cand = req(
            "POST",
            "/v1/hrms/candidates",
            {"job_id": jid, "full_name": "Red Team Candidate", "email": "rt@example.com"},
            token=token,
        )
        fails += 0 if check("candidate_create", status in (200, 201), str(status)) else 1
        cid = cand.get("id") if isinstance(cand, dict) else None
        if cid:
            status, st = req(
                "POST",
                f"/v1/hrms/candidates/{cid}/stage",
                {"stage": "interview"},
                token=token,
            )
            fails += 0 if check("candidate_stage", status == 200 and st.get("stage") == "interview", str(status)) else 1
    status, onboard = req("GET", f"/v1/hrms/onboarding/{emp_id}", token=token)
    fails += 0 if check("onboarding_seed", status == 200 and isinstance(onboard, list) and len(onboard) >= 1, str(status)) else 1
    status, cycle = req(
        "POST",
        "/v1/hrms/appraisal-cycles",
        {"company_id": company_id, "name": f"RT Cycle {code}", "cycle_year": date.today().year},
        token=token,
    )
    fails += 0 if check("appraisal_cycle", status in (200, 201), str(status)) else 1
    cyid = cycle.get("id") if isinstance(cycle, dict) else None
    if cyid:
        status, appr = req(
            "POST",
            "/v1/hrms/appraisals",
            {"cycle_id": cyid, "employee_id": emp_id, "goals": "Ship HRMS", "self_rating": 4, "status": "draft"},
            token=token,
        )
        fails += 0 if check("appraisal_upsert", status in (200, 201), str(status)) else 1

    # —— Persist check in MSSQL ——
    with eng.connect() as conn:
        n_leave = conn.execute(text("SELECT COUNT(*) FROM hrms_leave_request")).scalar()
        n_job = conn.execute(text("SELECT COUNT(*) FROM hrms_job")).scalar()
        n_unit = conn.execute(text("SELECT COUNT(*) FROM hrms_org_unit")).scalar()
    fails += 0 if check("mssql_persist_leave", int(n_leave or 0) >= 1, str(n_leave)) else 1
    fails += 0 if check("mssql_persist_job", int(n_job or 0) >= 1, str(n_job)) else 1
    fails += 0 if check("mssql_persist_org", int(n_unit or 0) >= 1, str(n_unit)) else 1

    # —— Static UI routes ——
    for path in ("/people/", "/leave/", "/mss/", "/org/", "/exit/", "/payroll/", "/talent/"):
        status, _ = req("GET", path)
        # Static HTML may return 200 with non-json
        try:
            with urllib.request.urlopen(BASE + path, timeout=20) as resp:
                ok = resp.status == 200
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"      ui {path} err {exc}")
        fails += 0 if check(f"ui{path}", ok) else 1

    print(f"\nSUMMARY fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
