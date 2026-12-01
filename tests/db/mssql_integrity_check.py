#!/usr/bin/env python3
"""
MSSQL integrity suite — ONE database: HCM_Airfare_Management.

Checks: dialect, DB name, table/FK counts, orphans, FK supporting indexes.
Writes: tests/reports/mssql_integrity.md (+ .json)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
REPORTS = ROOT / "tests" / "reports"

REPORT: dict = {"mode": "mssql-integrity", "checks": [], "verdict": "UNKNOWN"}


def add(name: str, ok: bool, detail: str) -> None:
    REPORT["checks"].append({"name": name, "ok": bool(ok), "detail": detail[:500]})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail[:200]}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    url = str(settings.database_url or "")
    add("mssql_only", "mssql" in url.lower() and "sqlite" not in url.lower(), url.split("@")[-1][:90])
    if "sqlite" in url.lower():
        REPORT["verdict"] = "RED"
        _write()
        return 2

    try:
        eng = create_engine(url)
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        add("dialect", eng.dialect.name.startswith("mssql"), eng.dialect.name)
        add("tables", len(tables) >= 20, f"count={len(tables)}")
        with eng.connect() as conn:
            dbn = conn.execute(text("SELECT DB_NAME()")).scalar()
            add("db_name", str(dbn) == "HCM_Airfare_Management", str(dbn))
            fk_n = conn.execute(text("SELECT COUNT(*) FROM sys.foreign_keys")).scalar()
            add("fk_count", int(fk_n or 0) >= 1, f"fk={fk_n}")

            orphans: dict[str, int] = {}
            if {"employees", "companies"} <= tables:
                orphans["employees.company"] = int(
                    conn.execute(
                        text(
                            """
                            SELECT COUNT(*) FROM employees e
                            LEFT JOIN companies c ON c.id = e.company_id
                            WHERE c.id IS NULL AND e.deleted_at IS NULL
                            """
                        )
                    ).scalar()
                    or 0
                )
            if {"tickets", "employees"} <= tables:
                orphans["tickets.employee"] = int(
                    conn.execute(
                        text(
                            """
                            SELECT COUNT(*) FROM tickets t
                            LEFT JOIN employees e ON e.id = t.employee_id
                            WHERE e.id IS NULL AND t.deleted_at IS NULL
                            """
                        )
                    ).scalar()
                    or 0
                )
            if {"loans", "employees"} <= tables:
                orphans["loans.employee"] = int(
                    conn.execute(
                        text(
                            """
                            SELECT COUNT(*) FROM loans l
                            LEFT JOIN employees e ON e.id = l.employee_id
                            WHERE e.id IS NULL AND l.deleted_at IS NULL
                            """
                        )
                    ).scalar()
                    or 0
                )
            if {"tt_attendance_day", "employees"} <= tables:
                orphans["tt_days.employee"] = int(
                    conn.execute(
                        text(
                            """
                            SELECT COUNT(*) FROM tt_attendance_day d
                            LEFT JOIN employees e ON e.id = d.employee_id
                            WHERE e.id IS NULL
                            """
                        )
                    ).scalar()
                    or 0
                )
            bad = {k: v for k, v in orphans.items() if v > 0}
            add("orphans", not bad, f"orphans={orphans}")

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
            add("fk_index_coverage", int(unindexed or 0) == 0, f"missing={unindexed}")
    except Exception as exc:  # noqa: BLE001
        add("connect", False, str(exc)[:300])
        REPORT["verdict"] = "RED"
        _write()
        return 2

    fails = [c for c in REPORT["checks"] if not c["ok"]]
    REPORT["verdict"] = "GREEN" if not fails else "RED"
    _write()
    print(f"VERDICT: {REPORT['verdict']}", flush=True)
    return 0 if not fails else 2


def _write() -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "mssql_integrity.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    lines = [
        "# MSSQL Integrity",
        "",
        f"**Verdict:** {REPORT['verdict']}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in REPORT["checks"]:
        lines.append(
            f"| `{c['name']}` | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:140].replace('|', '/')} |"
        )
    (REPORTS / "mssql_integrity.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
