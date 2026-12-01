"""True-mode V&V: Time Tracking reports catalog + weekly/monthly period filters."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-live-tt-reports-catalog", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_REPORTS_CATALOG_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_REPORTS_CATALOG_TRUE_MODE.md")

KINDS = [
    "hcm-attendance",
    "tt-latecomers",
    "tt-absences",
    "tt-missing-punch",
    "tt-employee-summary",
    "tt-department-summary",
]
PERIODS = ["today", "this_week", "this_month", "last_week", "last_month"]


def add(name: str, ok: bool, detail: str) -> None:
    REPORT["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# Time Tracking Reports Catalog — true-mode V&V",
        "",
        f"**Verdict:** {REPORT.get('verdict')}",
        "",
        "Peers compared: PravahERP, Cloud Time Manager, SaachiHRMS, SmartFace, Heyshift.",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:160]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from airfare_management.application.tt_report_catalog import resolve_report_period
    from airfare_management.config import get_settings
    from datetime import date

    today = date.today()
    df, dt, key = resolve_report_period("this_week", today=today)
    add("U01_period_algo", key == "this_week" and df <= dt, f"{df} -> {dt}")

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

            for kind in KINDS:
                r = client.get(
                    f"/v1/reports/detail/{kind}?company_id={cid}&period=this_week",
                    headers=headers,
                )
                body = r.json() if "json" in r.headers.get("content-type", "") else {}
                add(
                    f"R_{kind}",
                    r.status_code == 200 and "columns" in body and "count" in body,
                    f"HTTP {r.status_code} cols={len(body.get('columns') or [])} count={body.get('count')}",
                )

            for period in PERIODS:
                r = client.get(
                    f"/v1/reports/detail/tt-employee-summary?company_id={cid}&period={period}",
                    headers=headers,
                )
                body = r.json() if "json" in r.headers.get("content-type", "") else {}
                cols = body.get("columns") or []
                add(
                    f"P_{period}",
                    r.status_code == 200 and "Attendance %" in cols,
                    f"HTTP {r.status_code} filters={body.get('filters')} count={body.get('count')}",
                )

            xlsx = client.get(
                f"/v1/reports/export/tt-latecomers.xlsx?company_id={cid}&period=this_month",
                headers=headers,
            )
            add(
                "X01_xlsx",
                xlsx.status_code == 200
                and xlsx.content[:2] == b"PK",
                f"HTTP {xlsx.status_code} bytes={len(xlsx.content)}",
            )
            pdf = client.get(
                f"/v1/reports/export/tt-department-summary.pdf?company_id={cid}&period=this_month",
                headers=headers,
            )
            add(
                "X02_pdf",
                pdf.status_code == 200 and pdf.content[:4] == b"%PDF",
                f"HTTP {pdf.status_code} bytes={len(pdf.content)}",
            )

            ui = client.get("/reports/", follow_redirects=True)
            add("U02_reports_ui", ui.status_code == 200, f"HTTP {ui.status_code}")

            # Deployed UI must mention period filter + new report labels
            dist = ROOT / "src" / "airfare_management" / "interface" / "web_dist_next"
            hit_period = hit_late = 0
            for p in dist.rglob("*.js"):
                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if "att-period" in text or "this_week" in text:
                    hit_period += 1
                if "tt-latecomers" in text:
                    hit_late += 1
            add("U03_ui_period", hit_period >= 1, f"period_hits={hit_period}")
            add("U04_ui_latecomers", hit_late >= 1, f"latecomers_hits={hit_late}")

    except Exception as exc:  # noqa: BLE001
        add("LXX", False, str(exc)[:400])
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
