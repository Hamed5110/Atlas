"""Live FE/BE online E2E for shift assign + edit against :3389 (httpx, no TestClient)."""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "live-assign-edit", "checks": [], "verdict": "UNKNOWN"}
OUT = ROOT / "docs" / "TIME_TRACKING_ASSIGN_EDIT_LIVE.json"


def add(name: str, ok: bool, detail: str, **extra) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail, **extra})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    print(f"Wrote {OUT}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    created_ids: list[str] = []
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(45.0, connect=10.0)) as client:
            health = client.get("/health")
            add("L00_api_health", health.status_code == 200, health.text[:120])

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
            add("L02_company", True, f"{company.get('code')} {cid}")

            shifts = client.get(f"/v1/time-tracking/shifts?company_id={cid}", headers=headers)
            active = [s for s in shifts.json() if s.get("is_active")]
            add("L03_shifts", bool(active), f"active={len(active)} total={len(shifts.json())}")
            if not active:
                REPORT["verdict"] = "AMBER"
                _write()
                return 1
            shift_a = active[0]
            shift_b = active[1] if len(active) > 1 else active[0]

            emps = client.get("/v1/employees?limit=50&sort_by=code", headers=headers)
            rows = [e for e in emps.json() if e.get("company_id") == cid and e.get("active")]
            add("L04_employees", len(rows) >= 1, f"eligible={len(rows)}")
            if not rows:
                REPORT["verdict"] = "AMBER"
                _write()
                return 1
            pick = rows[: min(2, len(rows))]
            emp_ids = [e["id"] for e in pick]
            today = date.today().isoformat()
            end = (date.today() + timedelta(days=30)).isoformat()

            bulk = client.post(
                "/v1/time-tracking/employee-shifts/bulk",
                headers=headers,
                json={
                    "company_id": cid,
                    "employee_ids": emp_ids,
                    "shift_id": shift_a["id"],
                    "effective_from": today,
                    "effective_to": None,
                },
            )
            bj = bulk.json() if bulk.headers.get("content-type", "").startswith("application/json") else {}
            ok_bulk = bulk.status_code in (200, 201) and int(bj.get("assigned") or 0) >= 1
            add(
                "L05_bulk_assign",
                ok_bulk,
                f"HTTP {bulk.status_code} assigned={bj.get('assigned')} skipped={bj.get('skipped')}",
            )
            created_ids = list(bj.get("ids") or [])
            if not ok_bulk or not created_ids:
                REPORT["verdict"] = "RED"
                _write()
                return 2

            listed = client.get(
                f"/v1/time-tracking/employee-shifts?company_id={cid}",
                headers=headers,
            )
            ids_in_list = {r["id"] for r in listed.json()}
            add(
                "L06_list_after_assign",
                all(i in ids_in_list for i in created_ids),
                f"listed={len(listed.json())} created={len(created_ids)}",
            )

            target = created_ids[0]
            upd = client.put(
                f"/v1/time-tracking/employee-shifts/{target}",
                headers=headers,
                json={
                    "shift_id": shift_b["id"],
                    "effective_from": today,
                    "effective_to": end,
                },
            )
            uj = upd.json() if upd.headers.get("content-type", "").startswith("application/json") else {}
            add(
                "L07_edit_assignment",
                upd.status_code == 200 and uj.get("ok") is True,
                f"HTTP {upd.status_code} shift={uj.get('shift_id')} to={uj.get('effective_to')}",
            )

            listed2 = client.get(
                f"/v1/time-tracking/employee-shifts?company_id={cid}",
                headers=headers,
            )
            row = next((r for r in listed2.json() if r["id"] == target), None)
            add(
                "L08_verify_edit",
                bool(row)
                and row.get("shift_id") == shift_b["id"]
                and row.get("effective_to") == end,
                f"row_shift={row.get('shift_id') if row else None} to={row.get('effective_to') if row else None}",
            )

            bad = client.put(
                f"/v1/time-tracking/employee-shifts/{target}",
                headers=headers,
                json={
                    "shift_id": shift_b["id"],
                    "effective_from": end,
                    "effective_to": today,
                },
            )
            add(
                "L09_reject_inverted_range",
                bad.status_code >= 400,
                f"HTTP {bad.status_code}",
            )

            ui = client.get("/time-tracking/", follow_redirects=True)
            html = ui.text or ""
            add(
                "L10_ui_route",
                ui.status_code == 200 and ("time-tracking" in html.lower() or "Assign" in html or "_next" in html),
                f"HTTP {ui.status_code} len={len(html)}",
            )

            for aid in created_ids:
                client.delete(f"/v1/time-tracking/employee-shifts/{aid}", headers=headers)
            add("L11_cleanup", True, f"removed={len(created_ids)}")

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
