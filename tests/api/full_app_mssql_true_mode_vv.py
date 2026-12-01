#!/usr/bin/env python3
"""
FULL APPLICATION true-mode V&V — MSSQL only (:3389).

Covers: DB integrity, auth, screen APIs, TT reports+periods,
multi-company isolation smoke, UI routes, export magic bytes.

Writes (update in place — never new report versions):
  tests/reports/FULL_APP_MSSQL_TRUE_MODE.json
  tests/reports/FULL_APP_MSSQL_TRUE_MODE.md
  tests/reports/FULL_APP_FINAL_VERDICT.md
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx
from sqlalchemy import create_engine, inspect, text

BASE = "http://127.0.0.1:3389"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

REPORTS = ROOT / "tests" / "reports"
OUT_JSON = REPORTS / "FULL_APP_MSSQL_TRUE_MODE.json"
OUT_MD = REPORTS / "FULL_APP_MSSQL_TRUE_MODE.md"
OUT_VERDICT = REPORTS / "FULL_APP_FINAL_VERDICT.md"

REPORT: dict = {"mode": "full-app-mssql-true", "checks": [], "verdict": "UNKNOWN", "bugs": []}


def add(name: str, ok: bool, detail: str, *, bug: str | None = None) -> None:
    REPORT["checks"].append({"name": name, "ok": bool(ok), "detail": detail[:500]})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail[:200]}", flush=True)
    if not ok and bug:
        REPORT["bugs"].append({"check": name, "bug": bug, "detail": detail[:300]})


def write_reports() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# Full Application MSSQL True-Mode V&V",
        "",
        f"**Verdict:** {REPORT['verdict']}",
        f"**Checks:** {len(REPORT['checks'])} · "
        f"PASS {sum(1 for c in REPORT['checks'] if c['ok'])} · "
        f"FAIL {sum(1 for c in REPORT['checks'] if not c['ok'])}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(
            f"| `{c['name']}` | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:140].replace('|', '/')} |"
        )
    if REPORT["bugs"]:
        lines += ["", "## Bugs found", ""]
        for b in REPORT["bugs"]:
            lines.append(f"- **{b['check']}**: {b['bug']} — {b['detail'][:160]}")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def period_range(period: str, today: date | None = None) -> tuple[date, date]:
    from airfare_management.application.tt_report_catalog import resolve_report_period

    df, dt, _ = resolve_report_period(period, today=today or date.today())
    return df, dt


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    url = str(settings.database_url or "")
    add("DB01_mssql_only", "mssql" in url.lower() and "sqlite" not in url.lower(), url[:90])
    if "sqlite" in url.lower():
        REPORT["verdict"] = "RED"
        write_reports()
        return 2

    # --- DB integrity ---
    try:
        eng = create_engine(url)
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        add("DB02_dialect", eng.dialect.name.startswith("mssql"), eng.dialect.name)
        add("DB03_tables", len(tables) >= 20, f"count={len(tables)}")
        with eng.connect() as conn:
            dbn = conn.execute(text("SELECT DB_NAME()")).scalar()
            add("DB04_db_name", bool(dbn), str(dbn))
            fk_n = conn.execute(text("SELECT COUNT(*) FROM sys.foreign_keys")).scalar()
            add("DB05_fk_count", int(fk_n or 0) >= 1, f"fk={fk_n}")

            # Orphan checks (soft-deleted aware where columns exist)
            orphans = {}
            if {"employees", "companies"} <= tables:
                orphans["employees.company"] = conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM employees e
                        LEFT JOIN companies c ON c.id = e.company_id
                        WHERE c.id IS NULL AND e.deleted_at IS NULL
                        """
                    )
                ).scalar()
            if {"tickets", "employees"} <= tables:
                orphans["tickets.employee"] = conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM tickets t
                        LEFT JOIN employees e ON e.id = t.employee_id
                        WHERE e.id IS NULL AND t.deleted_at IS NULL
                        """
                    )
                ).scalar()
            if {"loans", "employees"} <= tables:
                orphans["loans.employee"] = conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM loans l
                        LEFT JOIN employees e ON e.id = l.employee_id
                        WHERE e.id IS NULL AND l.deleted_at IS NULL
                        """
                    )
                ).scalar()
            if {"tt_attendance_day", "employees"} <= tables:
                orphans["tt_days.employee"] = conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM tt_attendance_day d
                        LEFT JOIN employees e ON e.id = d.employee_id
                        WHERE e.id IS NULL
                        """
                    )
                ).scalar()
            bad = {k: v for k, v in orphans.items() if int(v or 0) > 0}
            add(
                "DB06_orphans",
                not bad,
                f"orphans={orphans}",
                bug="Orphan FK rows — clean or constrain" if bad else None,
            )

            # Unindexed FK parent columns must be 0 after ensure_fk_indexes_mssql
            unindexed = conn.execute(
                text(
                    """
                    SELECT COUNT(*) FROM (
                      SELECT fk.name AS fk_name
                      FROM sys.foreign_keys fk
                      INNER JOIN sys.foreign_key_columns fkc
                        ON fkc.constraint_object_id = fk.object_id
                      LEFT JOIN sys.index_columns ic
                        ON ic.object_id = fkc.parent_object_id
                       AND ic.column_id = fkc.parent_column_id
                      WHERE ic.object_id IS NULL
                      GROUP BY fk.name
                    ) x
                    """
                )
            ).scalar()
            add(
                "DB07_fk_index_coverage",
                int(unindexed or 0) == 0,
                f"fks_without_supporting_index_col={unindexed}",
                bug="FK parent columns missing supporting indexes" if int(unindexed or 0) else None,
            )
    except Exception as exc:  # noqa: BLE001
        add("DBXX", False, str(exc)[:300], bug="Cannot connect/inspect MSSQL")
        REPORT["verdict"] = "RED"
        write_reports()
        return 2

    # Period math (unit, no DB)
    today = date(2026, 9, 16)  # Wed
    df, dt = period_range("this_week", today)
    add("P01_this_week", df == date(2026, 9, 14) and dt == today, f"{df}->{dt}")
    df, dt = period_range("last_month", today)
    add("P02_last_month", df == date(2026, 8, 1) and dt == date(2026, 8, 31), f"{df}->{dt}")

    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            # Health
            live = client.get("/health/live")
            add("API00_live", live.status_code == 200, f"HTTP {live.status_code}")

            # Auth
            bad_login = client.post(
                "/v1/auth/login",
                json={"username": "admin", "password": "WRONG_PASSWORD_xyz"},
            )
            add("AUTH01_invalid", bad_login.status_code in (401, 403), f"HTTP {bad_login.status_code}")

            login = client.post(
                "/v1/auth/login",
                json={
                    "username": settings.bootstrap_admin_username,
                    "password": settings.bootstrap_admin_password,
                },
            )
            add("AUTH02_valid", login.status_code == 200, f"HTTP {login.status_code}")
            if login.status_code != 200:
                REPORT["verdict"] = "RED"
                write_reports()
                return 2
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            me = client.get("/v1/auth/me", headers=headers)
            add("AUTH03_me", me.status_code == 200, f"HTTP {me.status_code}")

            expired = client.get("/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
            add("AUTH04_bad_token", expired.status_code in (401, 403), f"HTTP {expired.status_code}")

            companies = client.get("/v1/companies", headers=headers)
            add("API01_companies", companies.status_code == 200, f"HTTP {companies.status_code}")
            clist = companies.json() if companies.status_code == 200 else []
            cid = next((c["id"] for c in clist if c.get("active")), clist[0]["id"] if clist else "")
            add("API02_company_id", bool(cid), str(cid)[:40])

            # Screen / module GETs
            screen_gets = [
                ("dashboard", "/v1/dashboard"),
                ("employees", "/v1/employees?limit=20"),
                ("opening_balances", "/v1/opening-balances"),
                ("loans", "/v1/loans"),
                ("ess", "/v1/ess/requests"),
                ("rates", "/v1/entitlement-rates"),
                ("tickets", "/v1/tickets"),
                ("lookups", "/v1/lookup-types"),
                ("users", "/v1/users"),
                ("audit", "/v1/audit"),
                ("settings", "/v1/settings"),
                ("preferences", "/v1/preferences/effective"),
                ("documents", "/v1/documents"),
                ("report_templates", "/v1/report-templates"),
                ("backups", "/v1/admin/backups"),
                ("tt_health", f"/v1/time-tracking/health?company_id={cid}"),
                ("tt_days", f"/v1/time-tracking/days?company_id={cid}&date_from={date.today()}&date_to={date.today()}&limit=50"),
                ("tt_shifts", f"/v1/time-tracking/shifts?company_id={cid}"),
                ("tt_alert_settings", f"/v1/time-tracking/alert-settings?company_id={cid}"),
            ]
            for name, path in screen_gets:
                r = client.get(path, headers=headers)
                add(f"SCR_{name}", r.status_code == 200, f"HTTP {r.status_code} {path}")

            # TT report catalog + periods
            kinds = [
                "hcm-attendance",
                "tt-latecomers",
                "tt-absences",
                "tt-missing-punch",
                "tt-employee-summary",
                "tt-department-summary",
            ]
            periods = ["today", "this_week", "this_month", "last_week", "last_month"]
            for kind in kinds:
                r = client.get(
                    f"/v1/reports/detail/{kind}?company_id={cid}&period=this_week",
                    headers=headers,
                )
                body = r.json() if r.status_code == 200 else {}
                add(
                    f"RPT_{kind}",
                    r.status_code == 200 and "columns" in body,
                    f"HTTP {r.status_code} count={body.get('count')}",
                )
            for period in periods:
                r = client.get(
                    f"/v1/reports/detail/tt-employee-summary?company_id={cid}&period={period}",
                    headers=headers,
                )
                body = r.json() if r.status_code == 200 else {}
                add(
                    f"PER_{period}",
                    r.status_code == 200 and "Attendance %" in (body.get("columns") or []),
                    f"HTTP {r.status_code} count={body.get('count')}",
                )

            # Exports
            xlsx = client.get(
                f"/v1/reports/export/tt-latecomers.xlsx?company_id={cid}&period=this_month",
                headers=headers,
            )
            add("EXP_xlsx", xlsx.status_code == 200 and xlsx.content[:2] == b"PK", f"HTTP {xlsx.status_code} bytes={len(xlsx.content)}")
            pdf = client.get(
                f"/v1/reports/export/hcm-attendance.pdf?company_id={cid}&period=today",
                headers=headers,
            )
            add("EXP_pdf", pdf.status_code == 200 and pdf.content[:4] == b"%PDF", f"HTTP {pdf.status_code} bytes={len(pdf.content)}")

            # Multi-company isolation smoke: if 2+ companies, employees filtered
            if len(clist) >= 2:
                c0, c1 = clist[0]["id"], clist[1]["id"]
                e0 = client.get(f"/v1/employees?limit=50&company_id={c0}", headers=headers)
                # Some APIs filter client-side; check company_id on rows when present
                rows0 = e0.json() if e0.status_code == 200 else []
                if isinstance(rows0, dict):
                    rows0 = rows0.get("rows") or rows0.get("items") or []
                leaked = [
                    r
                    for r in rows0
                    if isinstance(r, dict) and r.get("company_id") and r.get("company_id") != c0
                ]
                add(
                    "ISO_company",
                    e0.status_code == 200 and not leaked,
                    f"companies={len(clist)} leaked={len(leaked)}",
                    bug="Cross-company employee leak" if leaked else None,
                )
            else:
                add("ISO_company", True, f"only_{len(clist)}_company_skip_cross_check")

            # Admin backups (authz-gated admin surface)
            backups = client.get("/v1/admin/backups", headers=headers)
            add("ADM_backups", backups.status_code == 200, f"HTTP {backups.status_code}")

            # Removed merge-dedupe must 404 (explicit tombstone)
            gone = client.post(
                "/v1/admin/merge-dedupe",
                headers=headers,
                data={"chunk_lines": "2", "key_field": "", "delimiter": ",", "notify_whatsapp": ""},
                files=[("files", ("x.txt", b"a\n", "text/plain"))],
            )
            add(
                "MRG_gone",
                gone.status_code in (404, 405),
                f"HTTP {gone.status_code}",
            )

            merge_ui = client.get("/tools/merge-files/", follow_redirects=True)
            add("MRG_ui_gone", merge_ui.status_code == 404, f"HTTP {merge_ui.status_code}")

            # UI routes (static)
            for route in [
                "/login/",
                "/dashboard/",
                "/employees/",
                "/time-tracking/",
                "/reports/",
                "/settings/",
                "/backups/",
            ]:
                u = client.get(route, follow_redirects=True)
                add(f"UI_{route.strip('/').replace('/', '_') or 'root'}", u.status_code == 200, f"HTTP {u.status_code}")

            # Wrong input clear error (admin erase confirm gate)
            bad = client.post(
                "/v1/admin/erase-data",
                headers=headers,
                json={"confirm": "NOPE"},
            )
            add(
                "ERR_bad_erase_confirm",
                bad.status_code >= 400,
                f"HTTP {bad.status_code} body={(bad.text or '')[:120]}",
            )

    except Exception as exc:  # noqa: BLE001
        add("APIXX", False, str(exc)[:400], bug="API suite crashed")
        REPORT["verdict"] = "RED"
        write_reports()
        return 2

    fails = [c for c in REPORT["checks"] if not c["ok"]]
    REPORT["verdict"] = "GREEN" if not fails else "RED"
    write_reports()

    # Compact final verdict doc
    OUT_VERDICT.write_text(
        "\n".join(
            [
                "# FULL APPLICATION FINAL VERDICT",
                "",
                f"**Overall:** {REPORT['verdict']}",
                "",
                f"- Checks: {len(REPORT['checks'])}",
                f"- PASS: {sum(1 for c in REPORT['checks'] if c['ok'])}",
                f"- FAIL: {len(fails)}",
                f"- MSSQL: yes (`{url.split('@')[-1][:60]}`)",
                "",
                "See FULL_APP_MSSQL_TRUE_MODE.md for the full matrix.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(f"VERDICT: {REPORT['verdict']}", flush=True)
    return 0 if not fails else 2


if __name__ == "__main__":
    raise SystemExit(main())
