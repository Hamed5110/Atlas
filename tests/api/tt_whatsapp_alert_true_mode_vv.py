"""True-mode V&V: WA alert timing (grace+buffer) + matter + live settings on :3389."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-live-wa-alerts", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_WA_ALERT_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_WA_ALERT_TRUE_MODE.md")


def add(name: str, ok: bool, detail: str, **extra) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail, **extra})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings
    from airfare_management.domain.time_attendance import (
        build_tt_whatsapp_matter,
        should_enqueue_late_wa,
        should_enqueue_no_show_escalation,
        wa_alert_fire_at,
    )

    # --- Domain algorithm (no DB) ---
    wd = date(2026, 9, 14)
    fire = wa_alert_fire_at(wd, "07:00", grace_minutes=10, alert_buffer_minutes=15)
    add("RT-D01_fire_at", fire == datetime(2026, 9, 14, 7, 25), f"fire_at={fire.isoformat()}")

    early = datetime(2026, 9, 14, 7, 20)
    add(
        "RT-D02_before_buffer_no_wa",
        not should_enqueue_late_wa(
            now_local=early,
            fire_at=fire,
            status="Late",
            late_minutes=10,
            first_in=datetime(2026, 9, 14, 7, 20),
        ),
        "07:20 < 07:25",
    )
    add(
        "RT-D03_after_buffer_late",
        should_enqueue_late_wa(
            now_local=datetime(2026, 9, 14, 7, 25),
            fire_at=fire,
            status="Late",
            late_minutes=15,
            first_in=datetime(2026, 9, 14, 7, 25),
        ),
        "Late after fire_at",
    )
    add(
        "RT-D04_absent_after_fire",
        should_enqueue_late_wa(
            now_local=datetime(2026, 9, 14, 7, 30),
            fire_at=fire,
            status="Absent",
            late_minutes=0,
            first_in=None,
        ),
        "no punch after fire_at",
    )
    add(
        "RT-D05_escalation_from_fire",
        should_enqueue_no_show_escalation(
            now_local=fire + timedelta(minutes=60),
            fire_at=fire,
            offset_minutes=60,
            first_in=None,
            status="Absent",
        ),
        "1h after fire_at",
    )
    matter = build_tt_whatsapp_matter(
        alert_type="late",
        employee_code="0001",
        employee_name="Test Employee",
        work_date=wd,
        status="Late",
        late_minutes=32,
        first_in=datetime(2026, 9, 14, 7, 42),
        last_out=None,
        shift_code="001",
        shift_name="Labour",
        shift_start="07:00",
        shift_end="16:00",
        grace_minutes=10,
        alert_buffer_minutes=15,
        company_name="Atlas Aluminum",
        recipient_role="rm",
    )
    add(
        "RT-D06_matter_fields",
        all(
            x in matter
            for x in (
                "0001",
                "Test Employee",
                "14/09/2026",
                "First IN: 07:42",
                "grace 10",
                "buffer 15",
                "Reporting Manager",
            )
        ),
        matter.replace("\n", " | ")[:220],
    )

    settings = get_settings()
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(45.0, connect=10.0)) as client:
            health = client.get("/health")
            add("RT-L00_api", health.status_code == 200, health.text[:80])

            login = client.post(
                "/v1/auth/login",
                json={
                    "username": settings.bootstrap_admin_username,
                    "password": settings.bootstrap_admin_password,
                },
            )
            add("RT-L01_login", login.status_code == 200, f"HTTP {login.status_code}")
            if login.status_code != 200:
                REPORT["verdict"] = "RED"
                _write()
                return 2
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            companies = client.get("/v1/companies", headers=headers)
            company = next((c for c in companies.json() if c.get("active")), companies.json()[0])
            cid = company["id"]

            cur = client.get(f"/v1/time-tracking/alert-settings?company_id={cid}", headers=headers)
            cj = cur.json()
            add(
                "RT-L02_get_settings",
                cur.status_code == 200 and "alert_buffer_minutes" in cj,
                f"buffer={cj.get('alert_buffer_minutes')} tz={cj.get('timezone')}",
            )

            put = client.put(
                "/v1/time-tracking/alert-settings",
                headers=headers,
                json={
                    "company_id": cid,
                    "hr_whatsapp": cj.get("hr_whatsapp") or "",
                    "escalation_whatsapp": cj.get("escalation_whatsapp") or "",
                    "digest_time": cj.get("digest_time") or "09:30",
                    "batch_alerts": bool(cj.get("batch_alerts", True)),
                    "timezone": cj.get("timezone") or "Asia/Bahrain",
                    "wa_provider": "evolution",
                    "alert_buffer_minutes": 15,
                },
            )
            pj = put.json() if put.headers.get("content-type", "").startswith("application/json") else {}
            add(
                "RT-L03_put_buffer",
                put.status_code == 200 and int(pj.get("alert_buffer_minutes") or 0) == 15,
                f"HTTP {put.status_code} {pj}",
            )

            again = client.get(f"/v1/time-tracking/alert-settings?company_id={cid}", headers=headers)
            aj = again.json()
            add(
                "RT-L04_persist_buffer",
                int(aj.get("alert_buffer_minutes") or -1) == 15,
                f"buffer={aj.get('alert_buffer_minutes')}",
            )

            bad = client.put(
                "/v1/time-tracking/alert-settings",
                headers=headers,
                json={
                    "company_id": cid,
                    "hr_whatsapp": "",
                    "escalation_whatsapp": "",
                    "digest_time": "09:30",
                    "batch_alerts": True,
                    "timezone": "Asia/Bahrain",
                    "wa_provider": "evolution",
                    "alert_buffer_minutes": 999,
                },
            )
            add("RT-L05_reject_buffer_gt_240", bad.status_code >= 400, f"HTTP {bad.status_code}")

            rules = client.get(f"/v1/time-tracking/alert-rules?company_id={cid}", headers=headers)
            types = {r.get("alert_type") for r in rules.json()}
            add(
                "RT-L06_rules_seeded",
                {"late", "not_reported_1h", "escalation_2h"}.issubset(types),
                f"types={sorted(types)}",
            )

            # Soft evaluate path: recompute today (may enqueue 0 if no Late rows yet)
            today = date.today().isoformat()
            recompute = client.post(
                f"/v1/time-tracking/recompute?company_id={cid}&work_date={today}",
                headers=headers,
            )
            add("RT-L07_recompute", recompute.status_code == 200, f"HTTP {recompute.status_code}")

            ui = client.get("/time-tracking/", follow_redirects=True)
            html_ok = ui.status_code == 200
            add("RT-L08_ui", html_ok, f"HTTP {ui.status_code}")

    except Exception as exc:  # noqa: BLE001
        add("RT-LXX_exception", False, str(exc)[:300])
        REPORT["verdict"] = "RED"
        _write()
        return 2

    fails = [c for c in REPORT["checks"] if not c["ok"]]
    REPORT["verdict"] = "GREEN" if not fails else "RED"
    _write()
    print(f"VERDICT: {REPORT['verdict']}", flush=True)
    return 0 if not fails else 2


def _write() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# Time Tracking WA alerts — true-mode V&V",
        "",
        f"**Verdict:** {REPORT.get('verdict')}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:120]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_JSON} and {OUT_MD}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
