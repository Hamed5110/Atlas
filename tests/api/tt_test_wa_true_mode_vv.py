"""True-mode V&V for Send test WhatsApp (live :3389 + Evolution)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-live-test-wa", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_TEST_WA_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_TEST_WA_TRUE_MODE.md")


def add(name: str, ok: bool, detail: str) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# Send test WhatsApp — true-mode V&V",
        "",
        f"**Verdict:** {REPORT.get('verdict')}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:140]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from airfare_management.config import get_settings
    from airfare_management.domain.time_attendance import build_tt_whatsapp_matter
    from datetime import date, datetime

    matter = build_tt_whatsapp_matter(
        alert_type="late",
        employee_code="0001",
        employee_name="Sample",
        work_date=date(2026, 9, 14),
        status="Late",
        late_minutes=32,
        first_in=datetime(2026, 9, 14, 7, 42),
        shift_code="001",
        shift_name="Labour",
        shift_start="07:00",
        shift_end="16:00",
        grace_minutes=10,
        alert_buffer_minutes=15,
        recipient_role="hr",
    )
    add("D01_matter", "First IN: 07:42" in matter and "To: HR" in matter, matter.replace("\n", " | ")[:200])

    settings = get_settings()
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(60.0, connect=10.0)) as client:
            login = client.post(
                "/v1/auth/login",
                json={
                    "username": settings.bootstrap_admin_username,
                    "password": settings.bootstrap_admin_password,
                },
            )
            add("L01_login", login.status_code == 200, f"HTTP {login.status_code}")
            if login.status_code != 200:
                REPORT["verdict"] = "RED"
                _write()
                return 2
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            companies = client.get("/v1/companies", headers=headers)
            cid = next((c for c in companies.json() if c.get("active")), companies.json()[0])["id"]

            cfg = client.get(f"/v1/time-tracking/alert-settings?company_id={cid}", headers=headers)
            hr = (cfg.json().get("hr_whatsapp") or "").strip()
            add("L02_hr_configured", bool(hr), f"hr={hr[:6]}…")

            if not hr:
                REPORT["verdict"] = "AMBER"
                _write()
                return 1

            resp = client.post(
                f"/v1/time-tracking/alerts/test-send?company_id={cid}",
                headers=headers,
            )
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            add(
                "L03_test_send",
                resp.status_code == 200 and bool(body.get("ok")),
                f"HTTP {resp.status_code} results={body.get('results')} preview={(body.get('message_preview') or '')[:80]}",
            )

            logs = client.get(f"/v1/time-tracking/alert-logs?company_id={cid}&limit=20", headers=headers)
            types = [str(r.get("alert_type") or "") for r in logs.json()]
            add("L04_test_in_log", any(t.startswith("test_") for t in types), f"types_sample={types[:5]}")

            ui = client.get("/time-tracking/", follow_redirects=True)
            add("L05_ui", ui.status_code == 200, f"HTTP {ui.status_code}")

    except Exception as exc:  # noqa: BLE001
        add("LXX", False, str(exc)[:300])
        REPORT["verdict"] = "RED"
        _write()
        return 2

    fails = [c for c in REPORT["checks"] if not c["ok"]]
    REPORT["verdict"] = "GREEN" if not fails else "RED"
    _write()
    print(f"VERDICT: {REPORT['verdict']}", flush=True)
    return 0 if not fails else 2


if __name__ == "__main__":
    raise SystemExit(main())
