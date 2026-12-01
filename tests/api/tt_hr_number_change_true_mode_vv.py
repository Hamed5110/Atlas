"""True-mode V&V: changing HR WhatsApp must change the send destination.

KILLCRITIC / ARTIFACTS — proves form number wins over stale DB.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

TARGET_HR = "97339999635"
STALE_HR = "97334130996"

REPORT: dict = {"mode": "true-live-hr-number-change", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_HR_NUMBER_CHANGE_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_HR_NUMBER_CHANGE_TRUE_MODE.md")


def add(name: str, ok: bool, detail: str) -> None:
    REPORT["checks"].append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# HR WhatsApp number change — true-mode V&V",
        "",
        f"**Verdict:** {REPORT.get('verdict')}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:160]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            login = client.post(
                "/v1/auth/login",
                json={
                    "username": settings.bootstrap_admin_username,
                    "password": settings.bootstrap_admin_password,
                },
            )
            add("A01_login", login.status_code == 200, f"HTTP {login.status_code}")
            if login.status_code != 200:
                REPORT["verdict"] = "RED"
                _write()
                return 2
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            companies = client.get("/v1/companies", headers=headers)
            companies.raise_for_status()
            cid = next((c for c in companies.json() if c.get("active")), companies.json()[0])["id"]
            add("A02_company", True, cid)

            # Seed stale DB value deliberately, then override via form-like payload.
            put_stale = client.put(
                "/v1/time-tracking/alert-settings",
                headers=headers,
                json={
                    "company_id": cid,
                    "hr_whatsapp": STALE_HR,
                    "escalation_whatsapp": "",
                    "digest_time": "09:30",
                    "batch_alerts": True,
                    "timezone": "Asia/Bahrain",
                    "wa_provider": "evolution",
                    "alert_buffer_minutes": 15,
                },
            )
            add("A03_seed_stale_hr", put_stale.status_code == 200, f"HTTP {put_stale.status_code} body={put_stale.text[:120]}")

            got = client.get(f"/v1/time-tracking/alert-settings?company_id={cid}", headers=headers)
            db_hr = (got.json().get("hr_whatsapp") or "").strip()
            add("A04_db_is_stale", db_hr == STALE_HR, f"db_hr={db_hr}")

            # Form change without separate Save: body + query both carry TARGET_HR.
            resp = client.post(
                f"/v1/time-tracking/alerts/test-send?company_id={cid}"
                f"&hr_whatsapp={TARGET_HR}",
                headers=headers,
                json={
                    "company_id": cid,
                    "hr_whatsapp": TARGET_HR,
                    "escalation_whatsapp": "",
                    "digest_time": "09:30",
                    "batch_alerts": True,
                    "timezone": "Asia/Bahrain",
                    "alert_buffer_minutes": 15,
                },
            )
            body = resp.json() if "application/json" in resp.headers.get("content-type", "") else {}
            results = body.get("results") or []
            hr_result = next((r for r in results if r.get("role") == "hr"), None)
            sent_to = str((hr_result or {}).get("to") or "")
            add(
                "A05_test_send_http",
                resp.status_code == 200 and bool(body.get("ok")),
                f"HTTP {resp.status_code} ok={body.get('ok')} settings_saved={body.get('settings_saved')} results={results}",
            )
            add(
                "A06_sent_to_form_hr",
                sent_to == TARGET_HR,
                f"expected={TARGET_HR} got={sent_to} (must NOT be stale {STALE_HR})",
            )
            add(
                "A07_settings_saved_flag",
                bool(body.get("settings_saved")),
                f"settings_saved={body.get('settings_saved')} hr_whatsapp={body.get('hr_whatsapp')}",
            )
            add(
                "A08_response_hr_matches",
                str(body.get("hr_whatsapp") or "") == TARGET_HR,
                f"hr_whatsapp={body.get('hr_whatsapp')}",
            )

            after = client.get(f"/v1/time-tracking/alert-settings?company_id={cid}", headers=headers)
            after_hr = (after.json().get("hr_whatsapp") or "").strip()
            add("A09_db_updated", after_hr == TARGET_HR, f"db_hr={after_hr}")

            # Query-only override path (no JSON body) — belt for scripts/old clients.
            put_stale2 = client.put(
                "/v1/time-tracking/alert-settings",
                headers=headers,
                json={
                    "company_id": cid,
                    "hr_whatsapp": STALE_HR,
                    "escalation_whatsapp": "",
                    "digest_time": "09:30",
                    "batch_alerts": True,
                    "timezone": "Asia/Bahrain",
                    "wa_provider": "evolution",
                    "alert_buffer_minutes": 15,
                },
            )
            add("A10_reseed_stale", put_stale2.status_code == 200, f"HTTP {put_stale2.status_code}")

            resp2 = client.post(
                f"/v1/time-tracking/alerts/test-send?company_id={cid}&hr_whatsapp={TARGET_HR}",
                headers=headers,
            )
            body2 = resp2.json() if "application/json" in resp2.headers.get("content-type", "") else {}
            results2 = body2.get("results") or []
            hr2 = next((r for r in results2 if r.get("role") == "hr"), None)
            sent2 = str((hr2 or {}).get("to") or "")
            add(
                "A11_query_override_send",
                resp2.status_code == 200 and sent2 == TARGET_HR,
                f"HTTP {resp2.status_code} to={sent2} ok={body2.get('ok')}",
            )

            # UI artifact must include form→query wiring.
            chunk_hits = 0
            dist = ROOT / "src" / "airfare_management" / "interface" / "web_dist_next"
            for p in dist.rglob("*.js"):
                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if "hr_whatsapp=" in text and "test-send" in text and "settings_saved" in text:
                    chunk_hits += 1
            add("A12_ui_deployed", chunk_hits >= 1, f"chunks_with_save_then_send={chunk_hits}")

            # Restore TARGET as the intended production number for this company.
            client.put(
                "/v1/time-tracking/alert-settings",
                headers=headers,
                json={
                    "company_id": cid,
                    "hr_whatsapp": TARGET_HR,
                    "escalation_whatsapp": "",
                    "digest_time": "09:30",
                    "batch_alerts": True,
                    "timezone": "Asia/Bahrain",
                    "wa_provider": "evolution",
                    "alert_buffer_minutes": 15,
                },
            )
            add("A13_restore_target_hr", True, TARGET_HR)

    except Exception as exc:  # noqa: BLE001
        add("AXX", False, str(exc)[:400])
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
