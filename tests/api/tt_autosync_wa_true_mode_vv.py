"""True-mode V&V: in-process auto sync + WA queue (live :3389)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-live-autosync-wa", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_AUTO_SYNC_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_AUTO_SYNC_TRUE_MODE.md")


def add(name: str, ok: bool, detail: str, **extra) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail, **extra})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# Auto sync + WA — true-mode V&V",
        "",
        f"**Verdict:** {REPORT.get('verdict')}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:140]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_JSON}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(120.0, connect=10.0)) as client:
            health = client.get("/health")
            add("L00_api", health.status_code == 200, health.text[:80])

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
            company = next((c for c in companies.json() if c.get("active")), companies.json()[0])
            cid = company["id"]

            sched = client.get("/v1/time-tracking/scheduler", headers=headers)
            sj = sched.json()
            add(
                "L02_scheduler_running",
                sched.status_code == 200 and bool(sj.get("enabled")) and bool(sj.get("running")),
                f"enabled={sj.get('enabled')} running={sj.get('running')} mode={sj.get('mode')} "
                f"sync={sj.get('sync_interval_seconds')}s alert={sj.get('alert_interval_seconds')}s",
            )

            hh = client.get(f"/v1/time-tracking/health?company_id={cid}", headers=headers)
            hj = hh.json()
            add(
                "L03_health_hint",
                hh.status_code == 200 and "scheduler" in hj and "In-process" in str(hj.get("next_run_hint") or hj.get("scheduler")),
                f"hint={hj.get('next_run_hint')} last_sched={hj.get('last_scheduled_at')}",
            )

            before = client.get(
                f"/v1/time-tracking/sync-runs?company_id={cid}&limit=20",
                headers=headers,
            )
            before_ids = {r.get("id") for r in before.json()}

            tick = client.post(
                "/v1/time-tracking/scheduler/tick?sync=true&alerts=true",
                headers=headers,
            )
            tj = tick.json() if tick.headers.get("content-type", "").startswith("application/json") else {}
            add(
                "L04_tick",
                tick.status_code == 200 and tj.get("ok") is True,
                f"HTTP {tick.status_code} sync_ok={((tj.get('sync') or {}).get('ok'))} "
                f"alerts={bool(tj.get('alerts'))}",
            )

            after = client.get(
                f"/v1/time-tracking/sync-runs?company_id={cid}&limit=20",
                headers=headers,
            )
            rows = after.json()
            new_sched = [
                r
                for r in rows
                if r.get("id") not in before_ids and str(r.get("trigger")) == "schedule"
            ]
            add(
                "L05_schedule_trigger_logged",
                len(new_sched) >= 1,
                f"new_schedule_rows={len(new_sched)} sample={new_sched[0] if new_sched else None}",
            )

            pq = client.post("/v1/time-tracking/alerts/process-queue", headers=headers)
            pj = pq.json() if pq.headers.get("content-type", "").startswith("application/json") else {}
            add(
                "L06_process_wa_button_api",
                pq.status_code == 200 and "sent" in pj,
                f"HTTP {pq.status_code} {pj}",
            )

            ui = client.get("/time-tracking/", follow_redirects=True)
            add("L07_ui", ui.status_code == 200, f"HTTP {ui.status_code}")

    except Exception as exc:  # noqa: BLE001
        add("LXX_exception", False, str(exc)[:300])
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
