"""True-mode TT V&V against LIVE :3389 (no TestClient / create_app)."""

from __future__ import annotations

import os
import json
import sys
from datetime import date
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-live", "checks": [], "verdict": "UNKNOWN"}


def add(name: str, ok: bool, detail: str, **extra) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail, **extra})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    body: dict = {}
    tb: dict = {}
    sb: dict = {}
    hh: dict = {}
    with_in = 0
    sync_ok = False
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(60.0, connect=10.0)) as client:
            health = client.get("/health")
            add("RT-L00_api_health", health.status_code == 200, health.text[:120])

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
            company = companies.json()[0]
            cid = company["id"]
            add("RT-L02_identity", True, f"{company.get('code')} {cid}")

            conn = client.get(f"/v1/time-tracking/connection?company_id={cid}", headers=headers)
            body = conn.json()
            add(
                "RT-L03_connection",
                conn.status_code == 200 and body.get("configured"),
                f"host={body.get('host')} db={body.get('database_name')} user={body.get('username')} pwd_set={body.get('password_set')}",
            )

            try:
                test = client.post(
                    "/v1/time-tracking/connection/test",
                    headers=headers,
                    json={"company_id": cid, "password": os.environ.get("TT_DEVICE_PASSWORD", "")},
                    timeout=25.0,
                )
                tb = test.json()
                add(
                    "RT-L04_test_connection",
                    test.status_code == 200 and bool(tb.get("ok")),
                    f"ok={tb.get('ok')} code={tb.get('diagnosis_code')} err={(tb.get('error') or '')[:160]}",
                    hint=tb.get("hint"),
                )
            except httpx.TimeoutException as exc:
                add("RT-L04_test_connection", False, f"timeout: {exc}")

            try:
                sync = client.post(
                    f"/v1/time-tracking/sync?company_id={cid}", headers=headers, timeout=120.0
                )
                sb = sync.json() if sync.content else {}
                sync_ok = sync.status_code == 200 and bool(sb.get("ok"))
                add(
                    "RT-L05_sync",
                    sync_ok,
                    f"HTTP {sync.status_code} ok={sb.get('ok')} fetched={sb.get('fetched')} inserted={sb.get('inserted')} rejected={sb.get('rejected')} err={(sb.get('error') or sb.get('detail') or '')[:160]}",
                )
            except httpx.TimeoutException as exc:
                add("RT-L05_sync", False, f"timeout: {exc}")

            runs = client.get(f"/v1/time-tracking/sync-runs?company_id={cid}&limit=3", headers=headers)
            rb = runs.json() if runs.status_code == 200 else []
            last = rb[0] if rb else {}
            add(
                "RT-L06_sync_runs",
                runs.status_code == 200,
                f"status={last.get('status')} err={(last.get('error_message') or '')[:160]} fetched={last.get('fetched')}",
            )

            hh = client.get(f"/v1/time-tracking/health?company_id={cid}", headers=headers).json()
            add(
                "RT-L07_health",
                True,
                f"failures={hh.get('consecutive_failures')} last_success={hh.get('last_success_at')} watermark={hh.get('last_watermark')}",
            )

            today = date.today().isoformat()
            days = client.get(
                f"/v1/time-tracking/days?company_id={cid}&date_from={today}&date_to={today}&limit=50",
                headers=headers,
            ).json()
            rows = days.get("rows") or []
            with_in = sum(1 for r in rows if r.get("first_in"))
            add("RT-L08_attendance", True, f"rows={len(rows)} with_first_in={with_in}")
    except Exception as exc:  # noqa: BLE001
        add("RT-L99_fatal", False, str(exc)[:300])
        REPORT["verdict"] = "RED"
        _write()
        return 2

    if not body.get("configured"):
        REPORT["verdict"] = "RED"
    elif sync_ok and with_in > 0:
        REPORT["verdict"] = "GREEN"
    else:
        REPORT["verdict"] = "AMBER"
    REPORT["summary"] = {
        "test_ok": bool(tb.get("ok")),
        "sync_ok": sync_ok,
        "with_first_in": with_in,
        "failures": hh.get("consecutive_failures"),
    }
    _write()
    print(f"\nVERDICT: {REPORT['verdict']}", flush=True)
    return 0 if REPORT["verdict"] != "RED" else 2


def _write() -> None:
    out = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_TRUE_MODE_VV.json")
    out.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    print(f"Wrote {out}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
