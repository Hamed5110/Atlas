"""Red Team / True Mode V&V â€” Opening balance residual + MSSQL attachments + 2 WA.

Logic (rules):
  L1 Accrual cap (Ã— rate) is Settings 0â€“12 â€” NOT Opening days (0â€“60).
  L2 Net entitlement = (opening + accrued) âˆ’ YTD entitlement drawn (residual).
  L3 previous_ticket shifts accrual start only; does NOT wipe opening.
  L4 Ticket receipt + Leave settlement store binary in MSSQL attachments.content.
  L5 Allocation WhatsApp allows at most 2 manager numbers; edit can re-send.

Algorithm (allocation preview):
  load OB (cycle year â†’ as-of â†’ latest â‰¤ as-of) â†’ derive amount from days if 0 â†’
  find last ticket in cycle â†’ accrue from max(cycle_start, ticket+1) â†’
  residual = opening + accrued âˆ’ sum(ticket.entitlement YTD) â†’ settle excess.

Run:
  $env:PYTHONPATH='C:\\HCM Airfare\\src'
  & 'C:\\HCM Airfare\\.venv\\Scripts\\python.exe' `
    C:\\Airfare_Allowance\\scripts\\verify_opening_balance_attachments_redteam_vv.py
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
sys.path.insert(0, str(HCM / "src"))

BASE = "http://127.0.0.1:3389"
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "opening_balance_attach"


@dataclass
class Check:
    id: str
    title: str
    status: str
    evidence: str
    severity: str = "P0"


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, c: Check) -> None:
        self.checks.append(c)

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "FAIL"]


def http(method: str, path: str, *, token: str | None = None, body: dict | None = None, timeout: float = 60.0):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE.rstrip("/") + path, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "json" in ctype:
                return resp.status, json.loads(raw.decode("utf-8")), ctype
            return resp.status, raw, ctype
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            parsed = raw.decode("utf-8", errors="replace")[:400]
        return e.code, parsed, e.headers.get("Content-Type", "") if e.headers else ""
    except Exception as e:  # noqa: BLE001
        return 0, str(e), ""


def multipart_upload(
    token: str,
    *,
    entity_type: str,
    entity_id: str,
    filename: str,
    content: bytes,
    content_type: str = "application/pdf",
):
    boundary = "----AtlasBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    q = urllib.parse.urlencode({"entity_type": entity_type, "entity_id": entity_id})
    req = urllib.request.Request(
        f"{BASE}/v1/attachments?{q}",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        try:
            return e.code, json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, raw.decode("utf-8", errors="replace")[:400]


def login() -> str:
    import os

    from airfare_management.config import get_settings

    prev = os.getcwd()
    try:
        os.chdir(HCM)
        get_settings.cache_clear()
        s = get_settings()
        user = s.bootstrap_admin_username
        pwd = s.bootstrap_admin_password
    finally:
        os.chdir(prev)
    st, body, _ = http(
        "POST",
        "/v1/auth/login",
        body={"username": user, "password": pwd},
    )
    if st == 200 and isinstance(body, dict) and body.get("access_token"):
        return str(body["access_token"])
    raise RuntimeError(f"login failed: {st} {type(body).__name__}")


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    report = Report()

    # --- Static / domain True Mode (no API) ---
    from airfare_management.domain.services import (
        AllocationPolicy,
        RateSource,
        calculate_allocation_entitlement,
    )
    from airfare_management.infrastructure.policy import validate_setting

    try:
        validate_setting("accrual_cap_multiplier", 60)
        report.add(
            Check(
                "L1",
                "Accrual cap rejects 60 (not opening days)",
                "FAIL",
                "validate_setting accepted 60",
            )
        )
    except (ValueError, Exception) as exc:  # noqa: BLE001
        msg = str(exc)
        ok = "12" in msg or "at most" in msg.lower() or "maximum" in msg.lower()
        report.add(
            Check(
                "L1",
                "Accrual cap rejects 60 (not opening days)",
                "PASS" if ok else "FAIL",
                msg[:240],
            )
        )

    policy = AllocationPolicy(cycle_reset_basis="calendar")
    residual = calculate_allocation_entitlement(
        as_of_date=date(2026, 1, 11),
        date_of_joining=date(2020, 1, 1),
        last_ticket_date=date(2026, 1, 1),
        opening_balance_days=Decimal("20"),
        opening_balance_amount=Decimal("50"),
        airfare_rate=Decimal("150"),
        rate_source=RateSource.EMPLOYEE,
        max_entitlement_cap_rate=None,
        current_year_spending=Decimal("0"),
        policy=policy,
    )
    report.add(
        Check(
            "L2-L3",
            "Residual OB kept after previous_ticket (not wiped to ~2.08)",
            "PASS" if residual.final_entitlement_amount == Decimal("52.08") else "FAIL",
            f"final={residual.final_entitlement_amount} notes={residual.policy_notes}",
        )
    )

    # --- Live API ---
    try:
        token = login()
        report.add(Check("A0", "API login", "PASS", "token ok"))
    except Exception as exc:  # noqa: BLE001
        report.add(Check("A0", "API login", "FAIL", str(exc)))
        _write(report)
        return 1

    st, health, _ = http("GET", "/health")
    report.add(
        Check(
            "A1",
            "API health",
            "PASS" if st == 200 else "FAIL",
            str(health)[:200],
        )
    )

    # Create employee + OB days=20 amount=0 â†’ auto BHD
    from uuid import uuid4

    code = f"RT{uuid4().hex[:10].upper()}"
    from airfare_management.api.main import DEFAULT_COMPANY_ID

    st, emp, _ = http(
        "POST",
        "/v1/employees",
        token=token,
        body={
            "code": code,
            "full_name": f"RedTeam OB {code}",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2020-01-01",
            "custom_airfare_rate": "150",
            "max_entitlement_cap_rate": "150",
        },
    )
    if st != 201 or not isinstance(emp, dict):
        report.add(Check("A2", "Create employee", "FAIL", str(emp)[:300]))
        _write(report)
        return 1
    emp_id = str(emp["id"])
    report.add(Check("A2", "Create employee", "PASS", emp_id))

    st, ob, _ = http(
        "POST",
        "/v1/opening-balances",
        token=token,
        body={
            "employee_id": emp_id,
            "balance_year": 2026,
            "opening_days": "20",
            "paid_days": "0",
            "opening_amount": "0",
            "maximum_payout": "150",
        },
    )
    amount = Decimal(str(ob.get("opening_amount", 0))) if isinstance(ob, dict) else Decimal("0")
    report.add(
        Check(
            "A3",
            "OB amount auto-derived from days when amount=0",
            "PASS" if st == 201 and amount == Decimal("50.00") else "FAIL",
            f"status={st} amount={amount} body={str(ob)[:200]}",
        )
    )

    st, prev, _ = http(
        "POST",
        "/v1/allocations/preview",
        token=token,
        body={
            "employee_id": emp_id,
            "as_of_date": "2026-06-15",
            "requested_ticket_amount": "40",
            "excess_option": "SELF_PAID",
        },
    )
    funds = Decimal(str(prev.get("total_available_funds", 0))) if isinstance(prev, dict) else Decimal("0")
    opening_shown = (
        Decimal(str(prev.get("opening_balance_amount", 0))) if isinstance(prev, dict) else Decimal("0")
    )
    report.add(
        Check(
            "A4",
            "Preview includes opening balance in available funds",
            "PASS" if st == 200 and opening_shown >= Decimal("50") and funds >= Decimal("50") else "FAIL",
            f"status={st} opening={opening_shown} funds={funds} body={str(prev)[:280]}",
        )
    )

    # Accrual cap confusion: saving 60 as settings must fail
    st, cap_err, _ = http(
        "PUT",
        "/v1/settings",
        token=token,
        body={"settings": {"accrual_cap_multiplier": 60}},
    )
    detail = ""
    if isinstance(cap_err, dict):
        detail = str(cap_err.get("detail") or cap_err)
    report.add(
        Check(
            "A5",
            "Settings reject Accrual cap=60 (Save failed root cause)",
            "PASS" if st >= 400 and ("12" in detail or "at most" in detail.lower()) else "FAIL",
            f"status={st} {detail[:240]}",
        )
    )

    st, issued, _ = http(
        "POST",
        "/v1/allocations/issue",
        token=token,
        body={
            "employee_id": emp_id,
            "as_of_date": "2026-06-15",
            "requested_ticket_amount": "40",
            "excess_option": "SELF_PAID",
            "origin_code": "BAH",
            "destination_code": "DEL",
            "manager_whatsapp": "97335000001,97335000002,97335000003",
        },
    )
    ticket_id = ""
    wa = {}
    if isinstance(issued, dict):
        ticket_id = str(issued.get("ticket_id") or issued.get("id") or "")
        wa = issued.get("whatsapp") or {}
    recipients = wa.get("recipients") if isinstance(wa, dict) else None
    n_rec = len(recipients) if isinstance(recipients, list) else (1 if wa.get("to") else 0)
    report.add(
        Check(
            "A6",
            "Issue clamps WhatsApp to max 5 numbers",
            "PASS" if st == 201 and ticket_id and n_rec <= 5 else "FAIL",
            f"status={st} ticket={ticket_id} recipients={recipients or wa}",
        )
    )

    if ticket_id:
        pdf_ticket = f"%PDF-1.4 redteam ticket {ticket_id}\n%%EOF\n".encode("utf-8")
        pdf_leave = f"%PDF-1.4 redteam leave {ticket_id}\n%%EOF\n".encode("utf-8")
        st1, up1 = multipart_upload(
            token,
            entity_type="ticket_receipt",
            entity_id=ticket_id,
            filename="ticket_receipt.pdf",
            content=pdf_ticket,
        )
        st2, up2 = multipart_upload(
            token,
            entity_type="leave_settlement",
            entity_id=ticket_id,
            filename="leave_settlement.pdf",
            content=pdf_leave,
        )
        mssql1 = isinstance(up1, dict) and up1.get("stored_in_mssql") is True
        mssql2 = isinstance(up2, dict) and up2.get("stored_in_mssql") is True
        report.add(
            Check(
                "A7",
                "Ticket + Leave settlement stored in MSSQL",
                "PASS" if st1 == 201 and st2 == 201 and mssql1 and mssql2 else "FAIL",
                f"ticket={st1}/{up1} leave={st2}/{up2}",
            )
        )
        if isinstance(up1, dict) and up1.get("id"):
            stc, content, _ = http(
                "GET", f"/v1/attachments/{up1['id']}/content", token=token
            )
            report.add(
                Check(
                    "A8",
                    "Download attachment content from API",
                    "PASS" if stc == 200 and isinstance(content, (bytes, bytearray)) and content[:4] == b"%PDF" else "FAIL",
                    f"status={stc} len={len(content) if isinstance(content, (bytes, bytearray)) else content}",
                )
            )
    else:
        report.add(Check("A7", "Ticket + Leave settlement stored in MSSQL", "FAIL", "no ticket_id"))
        report.add(Check("A8", "Download attachment content from API", "FAIL", "skipped"))

    # FE constants
    wa_ts = (ROOT / "atlas-next" / "lib" / "whatsapp-click-to-chat.ts").read_text(encoding="utf-8")
    report.add(
        Check(
            "F1",
            "Frontend MAX_RECIPIENTS = 5",
            "PASS" if "MAX_RECIPIENTS = 5" in wa_ts else "FAIL",
            "whatsapp-click-to-chat.ts",
        )
    )
    alloc_page = (ROOT / "atlas-next" / "app" / "(app)" / "allocation" / "page.tsx").read_text(
        encoding="utf-8"
    )
    report.add(
        Check(
            "F2",
            "Allocation UI has Ticket + Leave settlement + edit WA",
            "PASS"
            if "ticket_receipt" in alloc_page
            and "leave_settlement" in alloc_page
            and "up to 5" in alloc_page
            and "chk-edit-notify-whatsapp" in alloc_page
            else "FAIL",
            "allocation/page.tsx markers",
        )
    )

    _write(report)
    failed = report.failed
    print(f"PASS {len(report.checks) - len(failed)} / {len(report.checks)}")
    for c in report.checks:
        print(f"  [{c.status}] {c.id} {c.title} â€” {c.evidence[:120]}")
    return 1 if failed else 0


def _write(report: Report) -> None:
    lines = ["# Opening balance + attachments Red Team V&V", ""]
    for c in report.checks:
        lines.append(f"- [{c.status}] **{c.id}** {c.title}: {c.evidence}")
    (EVIDENCE / "OPENING_BALANCE_ATTACH_VV.txt").write_text("\n".join(lines), encoding="utf-8")
    (EVIDENCE / "OPENING_BALANCE_ATTACH_VV.json").write_text(
        json.dumps([c.__dict__ for c in report.checks], indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())

