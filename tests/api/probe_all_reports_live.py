#!/usr/bin/env python3
"""Full report regression probe against the live :3389 API.

Every catalog report is probed for detail + data-tile + Excel + PDF 200s,
then the three commission reports are probed with multi-select filters
(OR within a dimension, AND across dimensions) using live meta values.

Writes: tests/reports/ALL_REPORTS_LIVE_PROBE.json / .md
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
REPORTS = ROOT / "tests" / "reports"
BASE = "http://127.0.0.1:3389"

ALL_REPORTS = [
    "employee-master",
    "opening-balances",
    "entitlements",
    "entitlement-balance-summary",
    "ticket-register",
    "booking-register",
    "loan-outstanding",
    "loan-statement",
    "loan-recovery-ledger",
    "commission-details",
    "commission-summary",
    "commission-bi",
    "liability-projections",
    "excess-recovery",
    "airfare-payable",
    "airfare-payable-summary",
    "airfare-payable-exceptions",
    "airfare-amount-balance",
    "hcm-attendance",
    "tt-latecomers",
    "tt-absences",
    "tt-missing-punch",
    "tt-employee-summary",
    "tt-department-summary",
]

COMMISSION_REPORTS = ("commission-details", "commission-summary", "commission-bi")

checks: list[dict] = []


def add(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail[:400]})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail[:180]}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    with httpx.Client(base_url=BASE, timeout=120.0) as client:
        login = client.post(
            "/v1/auth/login",
            json={
                "username": settings.bootstrap_admin_username,
                "password": settings.bootstrap_admin_password,
            },
        )
        add("auth-login", login.status_code == 200, f"HTTP {login.status_code}")
        if login.status_code != 200:
            return 2
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # --- Phase 1: every report endpoint answers 200s --------------------
        base_counts: dict[str, int] = {}
        for name in ALL_REPORTS:
            detail = client.get(f"/v1/reports/detail/{name}", headers=headers)
            ok = detail.status_code == 200
            count = ""
            if ok:
                body = detail.json()
                base_counts[name] = int(body.get("count") or 0)
                count = f"rows={body.get('count')} cols={len(body.get('columns', []))}"
                if name in COMMISSION_REPORTS:
                    add(
                        f"{name}-kpi-present",
                        body.get("kpi") is not None
                        and {"total_amount", "entries", "employees", "vouchers"}
                        <= set(body["kpi"]),
                        f"kpi={body.get('kpi')}",
                    )
            add(f"detail-{name}", ok, f"HTTP {detail.status_code} {count}")

            tile = client.get(f"/v1/reports/data/{name}", headers=headers)
            add(
                f"data-{name}",
                tile.status_code == 200 and "value" in tile.json(),
                f"HTTP {tile.status_code}",
            )

            xlsx = client.get(f"/v1/reports/export/{name}.xlsx", headers=headers)
            add(
                f"xlsx-{name}",
                xlsx.status_code == 200 and xlsx.content[:2] == b"PK",
                f"HTTP {xlsx.status_code} bytes={len(xlsx.content)}",
            )

            pdf = client.get(f"/v1/reports/export/{name}.pdf", headers=headers)
            add(
                f"pdf-{name}",
                pdf.status_code == 200 and pdf.content.startswith(b"%PDF"),
                f"HTTP {pdf.status_code} bytes={len(pdf.content)}",
            )

        # --- Phase 2: commission multi-select filters on live data ----------
        meta = client.get("/v1/commissions/meta", headers=headers)
        add("commissions-meta", meta.status_code == 200, f"HTTP {meta.status_code}")
        meta_body = meta.json() if meta.status_code == 200 else {}
        live_statuses = [s for s in meta_body.get("statuses", [])][:2]
        live_departments = [d for d in meta_body.get("departments", [])][:2]

        employees = client.get("/v1/employees?limit=5", headers=headers)
        emp_ids = [e["id"] for e in (employees.json() if employees.status_code == 200 else [])][:2]

        for name in COMMISSION_REPORTS:
            base = client.get(f"/v1/reports/detail/{name}", headers=headers).json()
            base_total = base["kpi"]["entries"]

            if len(live_statuses) >= 2:
                multi = client.get(
                    f"/v1/reports/detail/{name}?statuses={','.join(live_statuses)}",
                    headers=headers,
                )
                ok = multi.status_code == 200
                entries = multi.json()["kpi"]["entries"] if ok else -1
                add(
                    f"{name}-multi-statuses",
                    ok and entries <= base_total,
                    f"statuses={live_statuses} entries={entries} of {base_total}",
                )
                singles_sum = 0
                for s in live_statuses:
                    one = client.get(
                        f"/v1/reports/detail/{name}?status={s}", headers=headers
                    ).json()
                    singles_sum += one["kpi"]["entries"]
                add(
                    f"{name}-or-within-status",
                    entries == singles_sum,
                    f"OR semantics: multi={entries} == sum(singles)={singles_sum}",
                )

            if live_departments:
                dept_q = ",".join(live_departments)
                multi = client.get(
                    f"/v1/reports/detail/{name}?departments={httpx.QueryParams({'d': dept_q})['d']}",
                    headers=headers,
                )
                ok = multi.status_code == 200
                entries = multi.json()["kpi"]["entries"] if ok else -1
                add(
                    f"{name}-multi-departments",
                    ok and entries <= base_total,
                    f"departments={live_departments} entries={entries} of {base_total}",
                )
                if len(live_statuses) >= 2:
                    both = client.get(
                        f"/v1/reports/detail/{name}?departments={httpx.QueryParams({'d': dept_q})['d']}"
                        f"&statuses={','.join(live_statuses)}",
                        headers=headers,
                    ).json()
                    add(
                        f"{name}-and-across",
                        both["kpi"]["entries"] <= entries,
                        f"AND across: dept+status entries={both['kpi']['entries']} <= dept-only {entries}",
                    )

            if emp_ids:
                multi = client.get(
                    f"/v1/reports/detail/{name}?employee_ids={','.join(emp_ids)}",
                    headers=headers,
                )
                ok = multi.status_code == 200
                add(
                    f"{name}-multi-employees",
                    ok and multi.json()["kpi"]["entries"] <= base_total,
                    f"employee_ids x{len(emp_ids)} entries={multi.json()['kpi']['entries'] if ok else -1}",
                )

            # Exports inherit multi-filters
            suffix = f"?statuses={','.join(live_statuses)}" if live_statuses else ""
            xlsx = client.get(f"/v1/reports/export/{name}.xlsx{suffix}", headers=headers)
            pdf = client.get(f"/v1/reports/export/{name}.pdf{suffix}", headers=headers)
            add(
                f"{name}-exports-multi",
                xlsx.status_code == 200
                and xlsx.content[:2] == b"PK"
                and pdf.status_code == 200
                and pdf.content.startswith(b"%PDF"),
                f"xlsx={xlsx.status_code} pdf={pdf.status_code} suffix={suffix or '∅'}",
            )

            bad = client.get(
                f"/v1/reports/detail/{name}?employee_ids=not-a-uuid", headers=headers
            )
            add(f"{name}-bad-uuid-422", bad.status_code == 422, f"HTTP {bad.status_code}")

        # --- Phase 2b: every report honors its declared filter spec ---------
        dept_q = ",".join(live_departments[:2]) if live_departments else ""
        emp_q = ",".join(emp_ids)
        year = str(datetime.now(UTC).year)
        wide = "date_from=2020-01-01&date_to=2030-12-31"
        filtered_probes: dict[str, str] = {
            "employee-master": urlencode({"departments": dept_q, "status": "active"}),
            "opening-balances": urlencode({"year": year, "departments": dept_q}),
            "entitlements": wide,
            "entitlement-balance-summary": urlencode({"year": year}),
            "ticket-register": urlencode(
                {"statuses": "draft,approved,paid", "departments": dept_q}
            ),
            "booking-register": "statuses=draft,submitted",
            "loan-outstanding": "statuses=active,deferred",
            "loan-statement": f"employee_ids={emp_q}" if emp_q else "statuses=active",
            "loan-recovery-ledger": "statuses=active",
            "commission-details": "statuses=draft,approved,paid",
            "commission-summary": urlencode({"departments": dept_q}),
            "commission-bi": "group_by=department&statuses=draft,approved,paid",
            "liability-projections": "statuses=active",
            "excess-recovery": f"statuses=approved,paid&{wide}",
            "airfare-payable": urlencode({"year": year, "departments": dept_q}),
            "airfare-payable-summary": urlencode({"year": year, "departments": dept_q}),
            "airfare-payable-exceptions": urlencode({"year": year}),
            "airfare-amount-balance": urlencode({"year": year, "departments": dept_q}),
            "hcm-attendance": "period=this_month",
            "tt-latecomers": "period=this_month",
            "tt-absences": "period=this_month",
            "tt-missing-punch": "period=this_month",
            "tt-employee-summary": "period=this_month",
            "tt-department-summary": "period=this_month",
        }
        # TT reports default to a narrow period when unfiltered, so a wider
        # explicit period legitimately returns MORE rows than the bare base.
        # For those, the reference count is fetched with the same period.
        tt_period_reports = {
            "hcm-attendance",
            "tt-latecomers",
            "tt-absences",
            "tt-missing-punch",
            "tt-employee-summary",
            "tt-department-summary",
        }
        for name in ALL_REPORTS:
            suffix = filtered_probes.get(name, "")
            if not suffix:
                add(f"filtered-{name}", False, "no representative filter probe declared")
                continue
            if name in tt_period_reports:
                ref = client.get(f"/v1/reports/detail/{name}?{suffix}", headers=headers)
                ref_count = (
                    int(ref.json().get("count") or 0) if ref.status_code == 200 else -1
                )
                real = client.get(
                    f"/v1/reports/detail/{name}?{suffix}&"
                    + urlencode({"departments": dept_q or "Sales"}),
                    headers=headers,
                )
                real_count = (
                    int(real.json().get("count") or 0) if real.status_code == 200 else -1
                )
                bogus = client.get(
                    f"/v1/reports/detail/{name}?{suffix}&departments=__no_such_dept__",
                    headers=headers,
                )
                bogus_count = (
                    int(bogus.json().get("count") or 0)
                    if bogus.status_code == 200
                    else -1
                )
                add(
                    f"filtered-detail-{name}",
                    ref.status_code == 200
                    and real.status_code == 200
                    and 0 <= real_count <= ref_count
                    and bogus.status_code == 200
                    and bogus_count == 0,
                    f"period rows={ref_count} dept-filtered={real_count} "
                    f"bogus-dept={bogus_count} filters={suffix[:90]}",
                )
            else:
                detail = client.get(
                    f"/v1/reports/detail/{name}?{suffix}", headers=headers
                )
                ok = detail.status_code == 200
                filtered_count = -1
                if ok:
                    filtered_count = int(detail.json().get("count") or 0)
                    base = base_counts.get(name, -1)
                    ok = base < 0 or filtered_count <= base
                add(
                    f"filtered-detail-{name}",
                    ok,
                    f"HTTP {detail.status_code} rows={filtered_count} base={base_counts.get(name)} "
                    f"filters={suffix[:90]}",
                )
            xlsx = client.get(f"/v1/reports/export/{name}.xlsx?{suffix}", headers=headers)
            pdf = client.get(f"/v1/reports/export/{name}.pdf?{suffix}", headers=headers)
            add(
                f"filtered-exports-{name}",
                xlsx.status_code == 200
                and xlsx.content[:2] == b"PK"
                and pdf.status_code == 200
                and pdf.content.startswith(b"%PDF"),
                f"xlsx={xlsx.status_code} pdf={pdf.status_code}",
            )

        # --- Phase 2c: filter-spec meta endpoint for every report -----------
        for name in ALL_REPORTS:
            meta = client.get(f"/v1/reports/filters/{name}", headers=headers)
            ok = meta.status_code == 200 and bool(meta.json().get("filters"))
            add(
                f"filter-meta-{name}",
                ok,
                f"HTTP {meta.status_code} filters={meta.json().get('filters') if meta.status_code == 200 else '—'}",
            )
        add(
            "filter-meta-alias-resolution",
            client.get(
                "/v1/reports/filters/booking-register", headers=headers
            ).json().get("filters")
            == client.get("/v1/reports/filters/ticket-register", headers=headers).json().get(
                "filters"
            ),
            "booking-register resolves to the ticket-register spec",
        )
        add(
            "filter-meta-auth-required",
            client.get("/v1/reports/filters/employee-master").status_code in {401, 403},
            "meta endpoint rejects anonymous callers",
        )

        # --- Phase 2d: injection + cross-company guardrails -----------------
        injection_probes = [
            ("employee-master", {"departments": "' OR '1'='1"}),
            ("ticket-register", {"statuses": "approved;DROP TABLE tickets"}),
            ("loan-outstanding", {"statuses": "active'--"}),
            ("excess-recovery", {"departments": "x\" UNION SELECT * FROM companies--"}),
            ("opening-balances", {"departments": "%"}),
        ]
        for name, params in injection_probes:
            response = client.get(
                f"/v1/reports/detail/{name}?{urlencode(params)}", headers=headers
            )
            body = response.json() if response.status_code == 200 else {}
            # Safe outcomes: 200 with zero rows (payload treated as a literal
            # match value) or 422 (payload rejected by input validation).
            # Either proves the payload never reached SQL as code.
            safe = response.status_code == 422 or (
                response.status_code == 200 and int(body.get("count") or 0) == 0
            )
            add(
                f"injection-literal-{name}",
                safe,
                f"HTTP {response.status_code} rows={body.get('count', '—')} "
                f"({'rejected by validation' if response.status_code == 422 else 'literal match, no rows'})",
            )
        guardrail_probes = [
            ("bad-uuid", "ticket-register", "employee_ids=not-a-uuid", 422),
            ("bad-month", "ticket-register", "month_from=2026-13", 422),
            ("oversized-list", "employee-master", "departments=" + ",".join(["Sales"] * 201), 422),
            ("bad-company", "commission-details", "company_id=not-a-company", 422),
            ("bad-company-5digit", "loan-outstanding", "company_id=00012", 422),
        ]
        for label, name, suffix, expected in guardrail_probes:
            response = client.get(f"/v1/reports/detail/{name}?{suffix}", headers=headers)
            add(
                f"guardrail-{label}-{name}",
                response.status_code == expected,
                f"HTTP {response.status_code} (expected {expected})",
            )
        # Valid but foreign company id: admin-scoped query returns no rows
        # (company filter applies; no cross-tenant data leak).
        foreign = client.get(
            "/v1/reports/detail/commission-details?company_id=9999", headers=headers
        )
        foreign_ok = foreign.status_code == 200 and int(foreign.json().get("count") or 0) == 0
        add(
            "cross-company-scoped-empty",
            foreign_ok,
            f"HTTP {foreign.status_code} rows={foreign.json().get('count') if foreign.status_code == 200 else '—'}",
        )

        # --- Phase 3: deployed UI carries the multi-select controls ---------
        ui = client.get("/reports/")
        add("ui-reports-200", ui.status_code == 200, f"HTTP {ui.status_code}")
        # The standard filter card renders client-side after report selection,
        # so verify the deployed JS bundle carries the new controls.
        bundle_text = ui.text if ui.status_code == 200 else ""
        import re as _re

        chunk_srcs = _re.findall(r'src="(/_next/static/[^"]+\.js)"', bundle_text)
        found_markers: set[str] = set()
        markers = ("standard-filters", "std-employees", "payable-departments")
        for src in chunk_srcs[:40]:
            try:
                js = client.get(src)
            except Exception:  # noqa: BLE001
                continue
            if js.status_code != 200:
                continue
            for marker in markers:
                if marker in js.text:
                    found_markers.add(marker)
            if len(found_markers) == len(markers):
                break
        add(
            "ui-standard-filter-card",
            len(found_markers) == len(markers),
            f"bundle markers found: {sorted(found_markers)} across {len(chunk_srcs)} chunks",
        )

    REPORTS.mkdir(parents=True, exist_ok=True)
    fails = [c for c in checks if not c["ok"]]
    payload = {
        "mode": "all-reports-live-probe",
        "base": BASE,
        "started": datetime.now(UTC).isoformat(),
        "pass": len(checks) - len(fails),
        "fail": len(fails),
        "checks": checks,
    }
    (REPORTS / "ALL_REPORTS_LIVE_PROBE.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    lines = [
        "# All-reports live probe (:3389)",
        "",
        f"PASS {payload['pass']} · FAIL {payload['fail']} · TOTAL {len(checks)}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
        *[
            f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail']} |"
            for c in checks
        ],
    ]
    (REPORTS / "ALL_REPORTS_LIVE_PROBE.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n== VERDICT: {'GREEN' if not fails else 'RED'} ({len(fails)} failures) ==")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
