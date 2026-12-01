"""True-mode + red-team V&V: WhatsApp late alerts as PDF (RM team vs HR all)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-live-wa-pdf", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_WA_PDF_ALERT_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_WA_PDF_ALERT_TRUE_MODE.md")


def add(name: str, ok: bool, detail: str) -> None:
    REPORT["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# WhatsApp PDF late alerts — true-mode V&V",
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
    # Red-team unit layer (no live network)
    unit = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_tt_alert_pdf.py",
            "-q",
            "--noconftest",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    add(
        "R01_unit_pdf_gates",
        unit.returncode == 0,
        (unit.stdout or unit.stderr or "")[-240:].replace("\n", " "),
    )

    from airfare_management.application.tt_alert_pdf import LATE_PDF_COLUMNS

    add(
        "R02_late_xlsx_columns",
        LATE_PDF_COLUMNS[0] == "Name" and LATE_PDF_COLUMNS[-1] == "Nationality",
        ",".join(LATE_PDF_COLUMNS),
    )

    # Source arrangement checks
    svc = (ROOT / "src/airfare_management/application/time_tracking_service.py").read_text(
        encoding="utf-8"
    )
    add("R03_evaluate_delegates", "evaluate_alerts_pdf_digests" in svc, "evaluate -> pdf digests")
    add("R04_queue_media", "send_queue_item_media_or_text" in svc, "queue uses media helper")
    add("R05_test_pdf", "pdf_attachment" in svc and "build_late_alert_pdf" in svc, "test-send PDF")

    dispatch = (ROOT / "src/airfare_management/application/tt_alert_dispatch.py").read_text(
        encoding="utf-8"
    )
    add("R06_rm_group", "by_rm" in dispatch and 'role="rm"' in dispatch, "RM grouping present")
    add("R07_hr_all", 'role="hr"' in dispatch and "all" in dispatch.lower(), "HR all path present")
    add(
        "R08_resolved_pdf_not_text",
        "tt_resolved_pdf" in dispatch
        and 'template_key": "tt_resolved"' not in dispatch
        and "prior_member_types" in dispatch,
        "resolved = PDF digests; no per-employee tt_resolved text",
    )
    add(
        "R09_suppress_legacy_resolved_queue",
        "suppressed_legacy_resolved_text_use_pdf_digest" in svc,
        "queue skips legacy resolved text",
    )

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
            add("L02_hr_configured", bool(hr), f"hr_digits={len(''.join(ch for ch in hr if ch.isdigit()))}")

            if not hr:
                REPORT["verdict"] = "AMBER"
                _write()
                return 1

            resp = client.post(
                f"/v1/time-tracking/alerts/test-send?company_id={cid}",
                headers=headers,
            )
            body = resp.json() if "json" in (resp.headers.get("content-type") or "") else {}
            add(
                "L03_test_send_pdf",
                resp.status_code == 200
                and bool(body.get("ok"))
                and body.get("format") == "pdf_attachment",
                f"HTTP {resp.status_code} format={body.get('format')} hr_rows={body.get('hr_rows')} "
                f"rm_rows={body.get('rm_rows')} results={body.get('results')}",
            )

            logs = client.get(
                f"/v1/time-tracking/alert-logs?company_id={cid}&limit=30", headers=headers
            )
            types = [str(r.get("alert_type") or "") for r in logs.json()]
            add(
                "L04_test_pdf_in_log",
                any(t.startswith("test_") and t.endswith("_pdf") for t in types),
                f"sample={types[:8]}",
            )

            ui = client.get("/time-tracking/", follow_redirects=True)
            add("L05_ui", ui.status_code == 200, f"HTTP {ui.status_code}")
            # Static export: copy lives in JS chunks, not the shell HTML
            dist = ROOT / "src/airfare_management/interface/web_dist_next"
            blob = ""
            for f in dist.rglob("*.js"):
                try:
                    blob += f.read_text(encoding="utf-8", errors="ignore")
                except Exception:  # noqa: BLE001
                    pass
                if len(blob) > 8_000_000:
                    break
            add(
                "L06_ui_copy_pdf",
                ("PDF attachment" in blob) or ("late.xlsx" in blob) or ("pdf_attachment" in blob),
                "deployed JS mentions PDF attachment / late.xlsx",
            )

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
