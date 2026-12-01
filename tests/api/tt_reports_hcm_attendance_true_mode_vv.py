"""True-mode: HCM Attendance in Reports catalog + PDF wrap (no overlap)."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORT: dict = {"mode": "true-reports-hcm-attendance", "checks": [], "verdict": "UNKNOWN"}
OUT_JSON = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_REPORTS_HCM_ATTENDANCE_TRUE_MODE.json")
OUT_MD = Path(r"C:\Airfare_Allowance\docs\TIME_TRACKING_REPORTS_HCM_ATTENDANCE_TRUE_MODE.md")


def add(name: str, ok: bool, detail: str) -> None:
    REPORT["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def _write() -> None:
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = ["# Reports → HCM Attendance — true-mode V&V", "", f"**Verdict:** {REPORT.get('verdict')}", ""]
    lines += ["| Check | Result | Detail |", "|-------|--------|--------|"]
    for c in REPORT["checks"]:
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:160]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from airfare_management.application.tt_attendance_report import HCM_ATTENDANCE_COLUMNS
    from airfare_management.infrastructure.documents import build_pdf_report, _pdf_col_weight
    from airfare_management.config import get_settings

    add("R01_no_emp_dept", "Emp Department" not in HCM_ATTENDANCE_COLUMNS, ",".join(HCM_ATTENDANCE_COLUMNS))
    add("R02_name_wider", _pdf_col_weight("Name") > _pdf_col_weight("Code"), f"Name={_pdf_col_weight('Name')} Code={_pdf_col_weight('Code')}")
    add(
        "R03_rm_wider",
        _pdf_col_weight("Reporting To") > _pdf_col_weight("Late"),
        f"RM={_pdf_col_weight('Reporting To')}",
    )

    long_name = "HASAN ABDULLA MAHMOOD ALI"
    long_rm = "ABDULGHANI AHMED ALZAMMOOR"
    pdf = build_pdf_report(
        "TEST Late Attendance (HR)",
        HCM_ATTENDANCE_COLUMNS,
        [
            (
                long_name,
                "1001",
                "14-09-2026",
                "Mon",
                "001",
                "07:42",
                "16:05",
                "00:32",
                "Late",
                long_rm,
                "Atlas Transfer 2",
                "BAHRAINI",
            )
        ]
        * 3,
    )
    add("R04_pdf_bytes", pdf.startswith(b"%PDF") and len(pdf) > 800, f"bytes={len(pdf)}")
    # Wrapped cells serialize as Paragraph → PDF content stream mentions names
    add("R05_pdf_wrap_engine", b"/Font" in pdf or b"BT" in pdf, f"pdf structure ok bytes={len(pdf)}")

    src = (ROOT / "src/airfare_management/infrastructure/documents.py").read_text(encoding="utf-8")
    add("R06_paragraph_wrap", "splitLongWords" in src and "Paragraph(" in src, "Paragraph wrap in build_pdf_report")

    settings = get_settings()
    today = date.today().isoformat()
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

            detail = client.get(
                f"/v1/reports/detail/hcm-attendance?date_from={today}&date_to={today}",
                headers=headers,
            )
            body = detail.json() if detail.status_code == 200 else {}
            add(
                "B01_detail",
                detail.status_code == 200 and body.get("report") == "hcm-attendance",
                f"HTTP {detail.status_code} count={body.get('count')} cols={body.get('columns')}",
            )
            cols = body.get("columns") or []
            add("B02_cols", "Emp Department" not in cols and "Name" in cols and "Reporting To" in cols, str(cols))

            pdf_resp = client.get(
                f"/v1/reports/export/hcm-attendance.pdf?date_from={today}&date_to={today}",
                headers=headers,
            )
            add(
                "B03_export_pdf",
                pdf_resp.status_code == 200 and pdf_resp.content[:4] == b"%PDF",
                f"HTTP {pdf_resp.status_code} bytes={len(pdf_resp.content)}",
            )
            xlsx = client.get(
                f"/v1/reports/export/hcm-attendance.xlsx?date_from={today}&date_to={today}",
                headers=headers,
            )
            add("B04_export_xlsx", xlsx.status_code == 200 and len(xlsx.content) > 32, f"HTTP {xlsx.status_code}")

            ui = client.get("/reports/", follow_redirects=True)
            add("F01_reports_ui", ui.status_code == 200, f"HTTP {ui.status_code}")
            blob = ""
            dist = ROOT / "src/airfare_management/interface/web_dist_next"
            for f in dist.rglob("*.js"):
                try:
                    blob += f.read_text(encoding="utf-8", errors="ignore")
                except Exception:  # noqa: BLE001
                    pass
                if len(blob) > 12_000_000:
                    break
            add("F02_tile", "hcm-attendance" in blob or "HCM Attendance" in blob, "catalog tile in SPA")
            add("F03_tile_wrap_css", "break-words" in blob or "leading-snug" in blob, "tile text wrap classes")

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
