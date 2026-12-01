"""Red Team V&V — round-trip leave dates + employee master Actions visibility.

Three phases (historic suite names kept as phase ids):
  LINK   (linking_vv)             — static cross-stack field linking FE<->BE<->DB<->print<->WA
  SYS    (vv_redteam_systematic)  — live adversarial API probes against :3389
  STRUCT (redteam_structure)      — structural integrity, tests, compile, deployed bundle

Run:
  python C:\\Airfare_Allowance\\scripts\\suites\\verify_leave_dates_actions_redteam_vv.py
"""

from __future__ import annotations

import json
import py_compile
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
BASE = "http://127.0.0.1:3389"
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "leave_dates_actions"

FE_ALLOC = ROOT / "atlas-next" / "app" / "(app)" / "allocation" / "page.tsx"
FE_EMP = ROOT / "atlas-next" / "app" / "(app)" / "employees" / "page.tsx"
FE_TYPES = ROOT / "atlas-next" / "lib" / "types.ts"
FE_PRINT = ROOT / "atlas-next" / "components" / "allocation-print-sheet.tsx"
FE_CSS = ROOT / "atlas-next" / "app" / "globals.css"
BE_MAIN = HCM / "src" / "airfare_management" / "api" / "main.py"
BE_TICKETS = HCM / "src" / "airfare_management" / "api" / "routers" / "tickets.py"
BE_SCHEMA = HCM / "src" / "airfare_management" / "infrastructure" / "schema.py"
BE_DOCS = HCM / "src" / "airfare_management" / "application" / "documents.py"
BE_TMPL = HCM / "src" / "airfare_management" / "templates" / "documents" / "allocation" / "default.html"
DEPLOY = HCM / "src" / "airfare_management" / "interface" / "web_dist_next"


@dataclass
class Check:
    id: str
    title: str
    status: str  # PASS | FAIL | WARN | SKIP
    evidence: str
    severity: str = "P0"


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, c: Check) -> None:
        self.checks.append(c)
        mark = {"PASS": "PASS", "FAIL": "FAIL", "WARN": "WARN", "SKIP": "SKIP"}[c.status]
        print(f"[{mark}] {c.id}: {c.title} -- {c.evidence[:140]}")

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "FAIL"]


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    env_file = HCM / ".env"
    if not env_file.is_file():
        return env
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def http(method: str, path: str, *, token: str | None = None, body: dict | None = None,
         headers: dict[str, str] | None = None, timeout: float = 60.0):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw[:300]
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        try:
            return e.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return e.code, raw[:300]
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


# ---------------------------------------------------------------- phase LINK
def phase_link(report: Report) -> None:
    alloc = read(FE_ALLOC)
    types = read(FE_TYPES)
    fe_print = read(FE_PRINT)
    css = read(FE_CSS)
    emp = read(FE_EMP)
    main = read(BE_MAIN)
    tickets = read(BE_TICKETS)
    schema = read(BE_SCHEMA)
    docs = read(BE_DOCS)
    tmpl = read(BE_TMPL)

    report.add(Check(
        "LINK-1", "FE issue payload maps leaveStart/leaveEnd -> leave_start_date/leave_end_date",
        "PASS" if 'leave_start_date: leaveStart' in alloc and 'leave_end_date: leaveEnd' in alloc else "FAIL",
        "allocation/page.tsx issueMutation payload"))
    report.add(Check(
        "LINK-2", "FE edit dialog round-trips leave dates in updateMutation",
        "PASS" if alloc.count("leave_start_date") >= 3 and "editForm.leave_start_date" in alloc else "FAIL",
        f"leave_start_date refs in allocation page: {alloc.count('leave_start_date')}"))
    report.add(Check(
        "LINK-3", "FE Ticket interface declares leave_start_date / leave_end_date",
        "PASS" if "leave_start_date?: string | null" in types and "leave_end_date?: string | null" in types else "FAIL",
        "lib/types.ts Ticket"))
    report.add(Check(
        "LINK-4", "BE AllocationIssueRequest accepts leave dates (validated)",
        "PASS" if "_leave_window_consistent" in main and "_blank_leave_to_none" in main else "FAIL",
        "main.py AllocationIssueRequest validators"))
    report.add(Check(
        "LINK-5", "BE TicketCreate + TicketUpdate accept leave dates (validated)",
        "PASS" if "_create_leave_window_consistent" in main and "_ticket_leave_window_consistent" in main else "FAIL",
        "main.py TicketCreate/TicketUpdate validators"))
    report.add(Check(
        "LINK-6", "ORM TicketRow has leave_start_date / leave_end_date columns",
        "PASS" if schema.count("leave_start_date") >= 1 and schema.count("leave_end_date") >= 1 else "FAIL",
        "schema.py TicketRow"))
    report.add(Check(
        "LINK-7", "Auto-migration _ensure_ticket_leave_columns defined and invoked at startup",
        "PASS" if "def _ensure_ticket_leave_columns" in main and "_ensure_ticket_leave_columns(engine)" in main else "FAIL",
        "main.py startup wiring"))
    report.add(Check(
        "LINK-8", "Tickets router returns leave dates on GET list / POST / PUT",
        "PASS" if tickets.count('"leave_start_date"') >= 3 and tickets.count('"leave_end_date"') >= 3 else "FAIL",
        f"_row field lists: {tickets.count(chr(34) + 'leave_start_date' + chr(34))} occurrences"))
    report.add(Check(
        "LINK-9", "PUT /v1/tickets persists leave dates onto TicketRow",
        "PASS" if "item.leave_start_date = payload.leave_start_date" in tickets
        and "item.leave_end_date = payload.leave_end_date" in tickets else "FAIL",
        "routers/tickets.py update_ticket"))
    report.add(Check(
        "LINK-10", "allocation_issue persists leave dates onto new TicketRow",
        "PASS" if "leave_start_date=payload.leave_start_date" in main else "FAIL",
        "main.py allocation_issue TicketRow(...)"))
    report.add(Check(
        "LINK-11", "Print chain: print-data builder -> documents.leave_window -> template row",
        "PASS" if '"leave_start_date"' in main and "leave_window" in docs and "leave_window" in tmpl else "FAIL",
        "main.py _build_ticket_allocation_print_data + documents.py + default.html"))
    report.add(Check(
        "LINK-12", "FE print sheet renders Leave Dates row",
        "PASS" if "leave_start_date" in fe_print and "Leave Dates" in fe_print else "FAIL",
        "allocation-print-sheet.tsx"))
    report.add(Check(
        "LINK-13", "WhatsApp notify includes defensive Leave line (getattr)",
        "PASS" if 'getattr(ticket, "leave_start_date", None)' in main else "FAIL",
        "main.py _notify_allocation_whatsapp"))
    report.add(Check(
        "LINK-14", "Employees table: Actions icon buttons carry aria-labels",
        "PASS" if 'aria-label={`Edit ${e.full_name}`}' in emp and 'aria-label={`Delete ${e.full_name}`}' in emp else "FAIL",
        "employees/page.tsx Actions column"))
    report.add(Check(
        "LINK-15", "Deployed bundle contains leave-date UI + slim employees table",
        "PASS" if _deployed_contains("Leave start date") and _deployed_contains("min-w-[54rem]") else "FAIL",
        "web_dist_next chunks"))


def _deployed_contains(needle: str) -> bool:
    for f in DEPLOY.rglob("*"):
        if f.suffix not in {".js", ".html"} or not f.is_file():
            continue
        try:
            if needle in f.read_text(encoding="utf-8", errors="ignore"):
                return True
        except OSError:
            continue
    return False


# ----------------------------------------------------------------- phase SYS
def phase_sys(report: Report) -> None:
    env = load_env()
    status, login = http("POST", "/v1/auth/login", body={
        "username": env.get("AIRFARE_BOOTSTRAP_ADMIN_USERNAME", "admin"),
        "password": env.get("AIRFARE_BOOTSTRAP_ADMIN_PASSWORD", ""),
    })
    token = login.get("access_token") if isinstance(login, dict) else None
    if status != 200 or not token:
        report.add(Check("SYS-0", "Live API login on :3389", "FAIL", f"status={status}"))
        return
    report.add(Check("SYS-0", "Live API login on :3389", "PASS", "token acquired"))

    status, emps = http("GET", "/v1/employees?limit=1", token=token)
    emp = emps[0] if isinstance(emps, list) and emps else None
    if not emp:
        report.add(Check("SYS-1", "Employee fixture available", "FAIL", f"status={status}"))
        return
    emp_id = emp["id"]

    today = date.today()
    leave_start = (today + timedelta(days=30)).isoformat()
    leave_end = (today + timedelta(days=44)).isoformat()
    leave_end_bad = (today + timedelta(days=29)).isoformat()

    def issue(**over):
        payload = {
            "employee_id": emp_id,
            "as_of_date": today.isoformat(),
            "requested_ticket_amount": 100,
            "excess_option": "SELF_PAID",
            "origin_code": "BAH",
            "destination_code": "DXB",
            "trip_type": "ROUND_TRIP",
            "manager_approval": "REDTEAM-VV",
            "notes": "redteam leave-dates probe",
        }
        payload.update(over)
        return http("POST", "/v1/allocations/issue", token=token, body=payload)

    # SYS-2: end < start -> 422
    status, body = issue(leave_start_date=leave_start, leave_end_date=leave_end_bad)
    report.add(Check(
        "SYS-2", "Issue ROUND_TRIP with leave_end < leave_start rejected (422)",
        "PASS" if status == 422 else "FAIL", f"status={status} body={str(body)[:120]}"))

    # SYS-3: only one date -> 422
    status, body = issue(leave_start_date=leave_start)
    report.add(Check(
        "SYS-3", "Issue with only leave_start_date rejected (422)",
        "PASS" if status == 422 else "FAIL", f"status={status} body={str(body)[:120]}"))

    # SYS-4: blank strings coerced to None -> not a validation error
    status, body = issue(leave_start_date="", leave_end_date="")
    report.add(Check(
        "SYS-4", "Blank leave strings coerced to null (no 422)",
        "PASS" if status in (200, 201) else "FAIL", f"status={status} body={str(body)[:120]}"))

    # SYS-5: valid window -> 201 + ticket id (persistence proven by SYS-6 GET round-trip;
    # issue response is a preview-decorated body and does not echo leave dates by design)
    status, body = issue(leave_start_date=leave_start, leave_end_date=leave_end)
    ticket_id = body.get("ticket_id") or body.get("id") if isinstance(body, dict) else None
    report.add(Check(
        "SYS-5", "Issue ROUND_TRIP with valid leave window accepted (201 + ticket id)",
        "PASS" if status == 201 and ticket_id else "FAIL",
        f"status={status} ticket_id={ticket_id}"))

    # SYS-6: GET /v1/tickets round-trip shows dates
    if ticket_id:
        status, rows = http("GET", "/v1/tickets?limit=50", token=token)
        match = None
        if isinstance(rows, list):
            match = next((r for r in rows if str(r.get("id")) == str(ticket_id)), None)
        report.add(Check(
            "SYS-6", "GET /v1/tickets returns persisted leave dates",
            "PASS" if match and match.get("leave_start_date") == leave_start
            and match.get("leave_end_date") == leave_end else "FAIL",
            f"status={status} found={bool(match)}"))
    else:
        report.add(Check("SYS-6", "GET /v1/tickets returns persisted leave dates", "FAIL",
                         "no ticket id from SYS-5"))

    # SYS-7/8/9: PUT update path
    if ticket_id and isinstance(body, dict):
        version = body.get("ticket", {}).get("version") if isinstance(body.get("ticket"), dict) else body.get("version")
        if version is None:
            status, rows = http("GET", "/v1/tickets?limit=50", token=token)
            match = next((r for r in rows if str(r.get("id")) == str(ticket_id)), None) if isinstance(rows, list) else None
            version = match.get("version") if match else None
        put_base = {
            "travel_date": today.isoformat(),
            "origin_code": "BAH",
            "destination_code": "DXB",
            "ticket_cost": 100,
            "entitlement": 0,
            "company_paid": 0,
            "excess_handling": "SELF_PAID",
            "notes": "redteam leave-dates PUT probe",
        }
        new_end = (today + timedelta(days=60)).isoformat()
        status, put_body = http("PUT", f"/v1/tickets/{ticket_id}", token=token,
                                body={**put_base, "leave_start_date": leave_start, "leave_end_date": new_end},
                                headers={"If-Match": str(version)})
        ok = status == 200 and isinstance(put_body, dict) and put_body.get("leave_end_date") == new_end
        report.add(Check(
            "SYS-7", "PUT /v1/tickets updates leave window (200 + echo)",
            "PASS" if ok else "FAIL", f"status={status} echo_end={put_body.get('leave_end_date') if isinstance(put_body, dict) else None}"))

        status, put_body2 = http("PUT", f"/v1/tickets/{ticket_id}", token=token,
                                 body={**put_base, "leave_start_date": leave_start, "leave_end_date": leave_end_bad},
                                 headers={"If-Match": str((version or 0) + 1)})
        report.add(Check(
            "SYS-8", "PUT /v1/tickets with leave_end < leave_start rejected (422)",
            "PASS" if status == 422 else "FAIL", f"status={status}"))

        status, put_body3 = http("PUT", f"/v1/tickets/{ticket_id}", token=token,
                                 body={**put_base, "leave_start_date": leave_start},
                                 headers={"If-Match": str((version or 0) + 1)})
        report.add(Check(
            "SYS-9", "PUT /v1/tickets with lone leave_start_date rejected (422)",
            "PASS" if status == 422 else "FAIL", f"status={status}"))
    else:
        for cid in ("SYS-7", "SYS-8", "SYS-9"):
            report.add(Check(cid, "PUT update-path probes", "FAIL", "no ticket id / version"))

    # SYS-10: POST /v1/tickets direct create with bad window -> 422 (TicketCreate validator)
    status, post_body = http("POST", "/v1/tickets", token=token, body={
        "employee_id": emp_id,
        "travel_date": today.isoformat(),
        "origin_code": "BAH",
        "destination_code": "DXB",
        "ticket_cost": 50,
        "entitlement": 50,
        "company_paid": 50,
        "excess_handling": "SELF_PAID",
        "leave_start_date": leave_start,
        "leave_end_date": leave_end_bad,
    })
    report.add(Check(
        "SYS-10", "POST /v1/tickets with leave_end < leave_start rejected (422)",
        "PASS" if status == 422 else "FAIL", f"status={status} body={str(post_body)[:120]}"))

    # SYS-11: regression — ONE_WAY without leave dates still issues fine
    status, body = issue(trip_type="ONE_WAY")
    report.add(Check(
        "SYS-11", "Regression: ONE_WAY issue without leave dates unaffected",
        "PASS" if status == 201 else "FAIL", f"status={status} body={str(body)[:120]}"))


# --------------------------------------------------------------- phase STRUCT
def phase_struct(report: Report) -> None:
    emp = read(FE_EMP)
    css = read(FE_CSS)
    main = read(BE_MAIN)

    report.add(Check(
        "STRUCT-1", "Employees table: no sticky positioning reintroduced",
        "PASS" if "sticky" not in emp else "FAIL",
        "employees/page.tsx contains no 'sticky'"))
    report.add(Check(
        "STRUCT-2", "Employees table: Sub section / Nationality header columns removed",
        "PASS" if "<TH>Sub section</TH>" not in emp and "<TH>Nationality</TH>" not in emp else "FAIL",
        "9-column slim layout"))
    report.add(Check(
        "STRUCT-3", "Employees table min width reduced to min-w-[54rem]",
        "PASS" if 'min-w-[54rem]' in emp and 'min-w-[78rem]' not in emp else "FAIL",
        "employees/page.tsx Table className"))
    report.add(Check(
        "STRUCT-4", "Scroll-edge shadow affordance present in .tt-table-scroll",
        "PASS" if "background-attachment: local, local, scroll, scroll" in css else "FAIL",
        "globals.css scroll affordance"))
    report.add(Check(
        "STRUCT-5", "Leave-column migration is idempotent (skip-if-exists)",
        "PASS" if "if name in existing:" in main and "_ensure_ticket_leave_columns" in main else "FAIL",
        "main.py migration guard"))

    for label, path in {
        "main.py": BE_MAIN, "tickets.py": BE_TICKETS, "schema.py": BE_SCHEMA, "documents.py": BE_DOCS,
    }.items():
        try:
            py_compile.compile(str(path), doraise=True)
            report.add(Check(f"STRUCT-6-{label}", f"py_compile {label}", "PASS", str(path)))
        except py_compile.PyCompileError as e:
            report.add(Check(f"STRUCT-6-{label}", f"py_compile {label}", "FAIL", str(e)[:200]))

    # FE tests
    tests = [
        "tests/allocation-leave-dates.test.mjs",
        "tests/dense-grid-ui-alignment.test.mjs",
        "tests/employee-master-source.test.mjs",
    ]
    proc = subprocess.run(
        ["node", "--test", *tests],
        cwd=ROOT / "atlas-next", capture_output=True, text=True, timeout=300,
    )
    tail = (proc.stdout + proc.stderr).strip().splitlines()
    summary = next((ln for ln in reversed(tail) if "pass" in ln.lower() and "fail" not in ln.lower()), tail[-1] if tail else "")
    report.add(Check(
        "STRUCT-7", "FE node:test suites (leave dates + employees table + grid)",
        "PASS" if proc.returncode == 0 else "FAIL",
        summary[:140]))


def main() -> int:
    report = Report()
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    print("== Phase LINK (linking_vv) ==")
    phase_link(report)
    print("== Phase SYS (vv_redteam_systematic) ==")
    phase_sys(report)
    print("== Phase STRUCT (redteam_structure) ==")
    phase_struct(report)

    out = EVIDENCE / "report.json"
    out.write_text(json.dumps([c.__dict__ for c in report.checks], indent=2), encoding="utf-8")
    n_fail = len(report.failed)
    print(f"\nDONE: {len(report.checks)} checks, {n_fail} failed -> {out}")
    return 1 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
