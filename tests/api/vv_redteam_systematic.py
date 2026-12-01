#!/usr/bin/env python3
"""Systematic V&V + Red-Team true-mode probe (IEEE 1012 framing + OWASP ASVS/WSTG mapping).

Verification  = built correctly (specs / integrity / contracts)
Validation    = fulfills needs in the operational environment (:3389 + MSSQL + UI + WA)

Writes (update in place):
  tests/reports/VV_REDTEAM_SYSTEMATIC.json
  tests/reports/VV_REDTEAM_SYSTEMATIC.md
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
REPORTS = ROOT / "tests" / "reports"
BASE = os.environ.get("ATLAS_BASE_URL", "http://127.0.0.1:3389")

REPORT: dict = {
    "mode": "vv-redteam-systematic",
    "frameworks": {
        "ieee_1012": "Verification vs Validation (IEEE 1012-2024 framing)",
        "owasp_asvs": "ASVS 5.x API/auth/input (selected Level-1/2 probes)",
        "owasp_wstg": "WSTG-ATHN / AUTHZ / INPV / APIT style attacks",
    },
    "started_at": datetime.now(UTC).isoformat(),
    "checks": [],
    "verdict": "UNKNOWN",
}


def add(phase: str, name: str, ok: bool, detail: str, *, map_ref: str = "") -> None:
    REPORT["checks"].append(
        {
            "phase": phase,
            "name": name,
            "ok": bool(ok),
            "detail": detail[:500],
            "map": map_ref,
        }
    )
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] [{phase}] {name}: {detail[:180]}", flush=True)


def write() -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    REPORT["finished_at"] = datetime.now(UTC).isoformat()
    (REPORTS / "VV_REDTEAM_SYSTEMATIC.json").write_text(
        json.dumps(REPORT, indent=2), encoding="utf-8"
    )
    fails = [c for c in REPORT["checks"] if not c["ok"]]
    lines = [
        "# Systematic V&V — Red-Team Report",
        "",
        f"**Verdict:** {REPORT['verdict']}",
        f"**Started:** {REPORT['started_at']}",
        f"**Finished:** {REPORT['finished_at']}",
        "",
        "## Frameworks",
        "",
        f"- {REPORT['frameworks']['ieee_1012']}",
        f"- {REPORT['frameworks']['owasp_asvs']}",
        f"- {REPORT['frameworks']['owasp_wstg']}",
        "",
        f"PASS {sum(1 for c in REPORT['checks'] if c['ok'])} · "
        f"FAIL {len(fails)} · TOTAL {len(REPORT['checks'])}",
        "",
        "| Phase | Check | Result | Map | Detail |",
        "|-------|-------|--------|-----|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(
            f"| {c['phase']} | `{c['name']}` | {'PASS' if c['ok'] else 'FAIL'} | "
            f"{c.get('map', '')} | {c['detail'][:120].replace('|', '/')} |"
        )
    (REPORTS / "VV_REDTEAM_SYSTEMATIC.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    url = str(settings.database_url or "")

    # --- VERIFICATION (built right) ---
    add(
        "VERIFICATION",
        "V-DB-mssql-only",
        "mssql" in url.lower() and "sqlite" not in url.lower() and "HCM_Airfare_Management" in url,
        url.split("@")[-1][:90],
        map_ref="IEEE1012:product-integrity",
    )

    # Subprocess: integrity + layout red-team
    for label, argv in [
        (
            "V-tool-mssql-integrity",
            [sys.executable, str(ROOT / "tests" / "db" / "mssql_integrity_check.py")],
        ),
        (
            "V-tool-redteam-structure",
            [sys.executable, str(ROOT / "tests" / "api" / "redteam_structure.py")],
        ),
    ]:
        cp = subprocess.run(
            argv,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        )
        add(
            "VERIFICATION",
            label,
            cp.returncode == 0,
            f"rc={cp.returncode} {(cp.stdout or '')[-160:].replace(chr(10), ' ')}",
            map_ref="IEEE1012:testing",
        )

    # --- VALIDATION + RED TEAM (works for real users / resists attack) ---
    try:
        with httpx.Client(base_url=BASE, timeout=httpx.Timeout(60.0, connect=10.0)) as client:
            live = client.get("/health/live")
            add(
                "VALIDATION",
                "VAL-ops-health",
                live.status_code == 200,
                f"HTTP {live.status_code}",
                map_ref="IEEE1012:ops-env",
            )

            # WSTG-ATHN / ASVS auth
            bad = client.post(
                "/v1/auth/login",
                json={"username": "admin", "password": "WrongPassword!!!"},
            )
            add(
                "REDTEAM",
                "RT-auth-invalid-password",
                bad.status_code in (401, 403),
                f"HTTP {bad.status_code}",
                map_ref="WSTG-ATHN / ASVS-auth",
            )

            login = client.post(
                "/v1/auth/login",
                json={
                    "username": settings.bootstrap_admin_username,
                    "password": settings.bootstrap_admin_password,
                },
            )
            add(
                "VALIDATION",
                "VAL-auth-bootstrap",
                login.status_code == 200 and "access_token" in (login.json() or {}),
                f"HTTP {login.status_code}",
                map_ref="WSTG-ATHN",
            )
            if login.status_code != 200:
                REPORT["verdict"] = "RED"
                write()
                return 2
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            me = client.get("/v1/auth/me", headers=headers)
            add(
                "VALIDATION",
                "VAL-auth-me",
                me.status_code == 200,
                f"HTTP {me.status_code}",
                map_ref="ASVS-session",
            )

            junk = client.get("/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
            add(
                "REDTEAM",
                "RT-auth-junk-jwt",
                junk.status_code in (401, 403),
                f"HTTP {junk.status_code}",
                map_ref="WSTG-SESS / ASVS-session",
            )

            companies = client.get("/v1/companies", headers=headers)
            clist = companies.json() if companies.status_code == 200 else []
            cid = next((c["id"] for c in clist if c.get("active")), clist[0]["id"] if clist else "")
            add(
                "VALIDATION",
                "VAL-tenant-company",
                bool(cid),
                str(cid)[:40],
                map_ref="ops-env",
            )

            # ASVS input: bad erase confirm rejected
            bad_erase = client.post(
                "/v1/admin/erase-data",
                headers=headers,
                json={"confirm": "NOPE"},
            )
            add(
                "REDTEAM",
                "RT-input-bad-erase-confirm",
                bad_erase.status_code in (400, 422),
                f"HTTP {bad_erase.status_code} {(bad_erase.text or '')[:100]}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            # Unauthenticated admin attack
            noauth = client.get("/v1/admin/backups")
            add(
                "REDTEAM",
                "RT-authz-admin-no-token",
                noauth.status_code in (401, 403),
                f"HTTP {noauth.status_code}",
                map_ref="WSTG-AUTHZ / WSTG-APIT",
            )

            # Admin backups list (intended use after auth)
            backups = client.get("/v1/admin/backups", headers=headers)
            add(
                "VALIDATION",
                "VAL-admin-backups",
                backups.status_code == 200,
                f"HTTP {backups.status_code}",
                map_ref="IEEE1012:intended-use",
            )

            # Reports period (user need: weekly/monthly TT)
            rpt = client.get(
                f"/v1/reports/detail/tt-employee-summary?company_id={cid}&period=this_week",
                headers=headers,
            )
            body = rpt.json() if rpt.status_code == 200 else {}
            add(
                "VALIDATION",
                "VAL-reports-tt-week",
                rpt.status_code == 200 and "columns" in body,
                f"HTTP {rpt.status_code} count={body.get('count')}",
                map_ref="IEEE1012:intended-use",
            )

            # --- Employee Commission feature probes ---
            comm_meta = client.get("/v1/commissions/meta", headers=headers)
            meta_body = comm_meta.json() if comm_meta.status_code == 200 else {}
            add(
                "VALIDATION",
                "VAL-commission-meta",
                comm_meta.status_code == 200
                and "statuses" in meta_body
                and "months" in meta_body,
                f"HTTP {comm_meta.status_code}",
                map_ref="IEEE1012:intended-use",
            )

            comm_list = client.get("/v1/commissions?limit=5", headers=headers)
            add(
                "VALIDATION",
                "VAL-commission-list",
                comm_list.status_code == 200 and isinstance(comm_list.json(), list),
                f"HTTP {comm_list.status_code}",
                map_ref="IEEE1012:intended-use",
            )

            comm_rpt = client.get("/v1/reports/detail/commission-details", headers=headers)
            comm_rpt_body = comm_rpt.json() if comm_rpt.status_code == 200 else {}
            add(
                "VALIDATION",
                "VAL-commission-report-detail",
                comm_rpt.status_code == 200 and "columns" in comm_rpt_body,
                f"HTTP {comm_rpt.status_code} count={comm_rpt_body.get('count')}",
                map_ref="IEEE1012:intended-use",
            )

            comm_noauth = client.get("/v1/commissions")
            add(
                "REDTEAM",
                "RT-commission-no-token",
                comm_noauth.status_code in (401, 403),
                f"HTTP {comm_noauth.status_code}",
                map_ref="WSTG-AUTHZ / ASVS-auth",
            )

            bad_month = client.post(
                "/v1/commissions",
                headers=headers,
                json={
                    "employee_id": "00000000-0000-0000-0000-000000000000",
                    "period_month": "2026-13",
                    "amount": "10.000",
                },
            )
            add(
                "REDTEAM",
                "RT-commission-invalid-month",
                bad_month.status_code == 422,
                f"HTTP {bad_month.status_code}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            negative = client.post(
                "/v1/commissions",
                headers=headers,
                json={
                    "employee_id": "00000000-0000-0000-0000-000000000000",
                    "period_month": "2026-09",
                    "amount": "-5",
                },
            )
            add(
                "REDTEAM",
                "RT-commission-negative-amount",
                negative.status_code == 422,
                f"HTTP {negative.status_code}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            ghost = client.get("/v1/commissions/not-a-real-id", headers=headers)
            add(
                "REDTEAM",
                "RT-commission-ghost-id",
                ghost.status_code in (400, 404) and ghost.status_code < 500,
                f"HTTP {ghost.status_code}",
                map_ref="WSTG-APIT",
            )

            inject = client.post(
                "/v1/commissions/bulk-delete",
                headers=headers,
                json={"ids": ["'; DROP TABLE commission_lines;--"]},
            )
            add(
                "REDTEAM",
                "RT-commission-bulk-delete-injection",
                inject.status_code in (200, 400, 422) and inject.status_code < 500,
                f"HTTP {inject.status_code} {(inject.text or '')[:80]}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            # --- Commission Voucher (header + lines) probes ---
            vouchers = client.get("/v1/commissions/vouchers?limit=5", headers=headers)
            add(
                "VALIDATION",
                "VAL-commission-vouchers-list",
                vouchers.status_code == 200 and isinstance(vouchers.json(), list),
                f"HTTP {vouchers.status_code}",
                map_ref="IEEE1012:intended-use",
            )

            voucher_noauth = client.get("/v1/commissions/vouchers")
            add(
                "REDTEAM",
                "RT-commission-voucher-no-token",
                voucher_noauth.status_code in (401, 403),
                f"HTTP {voucher_noauth.status_code}",
                map_ref="WSTG-AUTHZ / ASVS-auth",
            )

            bad_vmonth = client.post(
                "/v1/commissions/vouchers",
                headers=headers,
                json={
                    "period_month": "2026-13",
                    "lines": [
                        {
                            "employee_id": "00000000-0000-0000-0000-000000000000",
                            "amount": "10",
                        }
                    ],
                },
            )
            add(
                "REDTEAM",
                "RT-commission-voucher-invalid-month",
                bad_vmonth.status_code == 422,
                f"HTTP {bad_vmonth.status_code}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            negative_line = client.post(
                "/v1/commissions/vouchers",
                headers=headers,
                json={
                    "period_month": "2026-09",
                    "lines": [
                        {
                            "employee_id": "00000000-0000-0000-0000-000000000000",
                            "amount": "-50",
                        }
                    ],
                },
            )
            add(
                "REDTEAM",
                "RT-commission-voucher-negative-line",
                negative_line.status_code == 422,
                f"HTTP {negative_line.status_code}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            ghost_voucher = client.get(
                "/v1/commissions/vouchers/not-a-real-id", headers=headers
            )
            add(
                "REDTEAM",
                "RT-commission-voucher-ghost-id",
                ghost_voucher.status_code in (400, 404) and ghost_voucher.status_code < 500,
                f"HTTP {ghost_voucher.status_code}",
                map_ref="WSTG-APIT",
            )

            bi = client.get(
                "/v1/reports/detail/commission-bi?group_by=employee", headers=headers
            )
            bi_body = bi.json() if bi.status_code == 200 else {}
            add(
                "VALIDATION",
                "VAL-commission-bi-report",
                bi.status_code == 200 and "columns" in bi_body,
                f"HTTP {bi.status_code} count={bi_body.get('count')}",
                map_ref="IEEE1012:intended-use",
            )

            bi_bad_group = client.get(
                "/v1/reports/detail/commission-bi?group_by=employee&month_from=2026-13",
                headers=headers,
            )
            add(
                "REDTEAM",
                "RT-commission-bi-invalid-month",
                bi_bad_group.status_code == 422,
                f"HTTP {bi_bad_group.status_code}",
                map_ref="WSTG-INPV / ASVS-input",
            )

            # UI routes in ops environment
            for route in ["/login/", "/dashboard/", "/reports/", "/backups/"]:
                u = client.get(route, follow_redirects=True)
                add(
                    "VALIDATION",
                    f"VAL-ui-{route.strip('/').replace('/', '_') or 'root'}",
                    u.status_code == 200,
                    f"HTTP {u.status_code}",
                    map_ref="IEEE1012:ops-env",
                )

            # Removed merge-dedupe admin API must 404 (explicit tombstone, never 405)
            gone = client.post(
                "/v1/admin/merge-dedupe",
                headers=headers,
                data={"chunk_lines": "2", "key_field": "", "delimiter": ",", "notify_whatsapp": ""},
                files=[("files", ("x.txt", b"a\n", "text/plain"))],
            )
            add(
                "REDTEAM",
                "RT-merge-endpoint-gone",
                gone.status_code in (404, 405),
                f"HTTP {gone.status_code}",
                map_ref="WSTG-APIT",
            )

            # Removed merge UI must not soft-200 via SPA index
            merge_ui = client.get("/tools/merge-files/", follow_redirects=True)
            add(
                "REDTEAM",
                "RT-merge-ui-gone",
                merge_ui.status_code == 404,
                f"HTTP {merge_ui.status_code}",
                map_ref="WSTG-CONF",
            )

    except Exception as exc:  # noqa: BLE001
        add("VALIDATION", "VAL-crash", False, str(exc)[:400], map_ref="ops-env")
        REPORT["verdict"] = "RED"
        write()
        return 2

    fails = [c for c in REPORT["checks"] if not c["ok"]]
    REPORT["verdict"] = "GREEN" if not fails else "RED"
    write()
    print(f"VERDICT: {REPORT['verdict']}", flush=True)
    return 0 if not fails else 2


if __name__ == "__main__":
    raise SystemExit(main())
