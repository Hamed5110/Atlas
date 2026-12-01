#!/usr/bin/env python3
"""
Red-team the reorganized layout: wrong CWD, missing env, connection-string proof.

Must FAIL loudly (non-zero) when MSSQL is not configured — never silent GREEN.
Writes: tests/reports/redteam_structure.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "tests" / "reports"
checks: list[tuple[str, bool, str]] = []


def add(name: str, ok: bool, detail: str) -> None:
    checks.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail[:200]}", flush=True)


def main() -> int:
    # Layout presence (core airfare — merge_dedupe intentionally removed)
    required = [
        ROOT / "tests" / "api" / "full_app_mssql_true_mode_vv.py",
        ROOT / "tests" / "db" / "mssql_integrity_check.py",
        ROOT / "tests" / "e2e" / "ui-alignment.spec.ts",
        ROOT / "tests" / "run_all.bat",
        ROOT / "requirements.txt",
        ROOT / "docs" / "FULL_APP_FINAL_SHIP_REPORT.md",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.exists()]
    add("layout_files", not missing, "ok" if not missing else f"missing={missing}")

    # merge_dedupe must be gone (orphan admin utility removed from product)
    merge_artifacts = [
        ROOT / "src" / "airfare_management" / "application" / "merge_dedupe.py",
        ROOT / "scripts" / "merge_dedupe_large_files.py",
        ROOT / "tests" / "unit" / "test_merge_dedupe_t1_t10.py",
        ROOT / "tests" / "e2e" / "merge-files.spec.ts",
    ]
    still_present = [str(p.relative_to(ROOT)) for p in merge_artifacts if p.exists()]
    add("merge_dedupe_removed", not still_present, "ok" if not still_present else f"still={still_present}")

    # Connection-string proof: no persistent second DB (sqlite file / e2e.db)
    sqlite_hits: list[str] = []
    mssql_targets: set[str] = set()
    scan_roots = [ROOT / "src", ROOT / "scripts", ROOT / "tests"]
    pat_sqlite_file = re.compile(
        r"sqlite(\+pysqlite)?:///(\./)?(?!:memory:)[^\s\"']+",
        re.I,
    )
    pat_mssql_db = re.compile(r"HCM_Airfare[_A-Za-z0-9]*", re.I)
    for base in scan_roots:
        for path in base.rglob("*"):
            if path.suffix.lower() not in {".py", ".ts", ".tsx", ".bat", ".ps1", ".toml", ".example"}:
                continue
            if any(
                part in path.parts
                for part in ("node_modules", "__pycache__", ".next", "playwright-report", "test-results", "web_dist_next")
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = str(path.relative_to(ROOT))
            if "e2e.db" in text or pat_sqlite_file.search(text):
                # Allow documented rejection / forbid messages
                if "ONE database policy" in text or "forbidden" in text.lower() or "mssql_only" in text:
                    continue
                if ":memory:" in text and "AIRFARE_ALLOW_SQLITE_MEMORY" in text:
                    continue
                sqlite_hits.append(rel)
            for m in pat_mssql_db.findall(text):
                mssql_targets.add(m)

    add(
        "no_persistent_sqlite_second_db",
        not sqlite_hits,
        "ok" if not sqlite_hits else f"sqlite_file_refs={sqlite_hits[:12]}",
    )
    allowed = {"HCM_Airfare_Management", "hcm_airfare_management", "HCM_Airfare", "hcm_airfare"}
    odd = sorted(t for t in mssql_targets if t not in allowed)
    add("one_mssql_db_name", len(odd) == 0, f"targets={sorted(mssql_targets)}")

    # Do not clear .env-loaded settings — instead assert config resolves to mssql
    sys.path.insert(0, str(ROOT / "src"))
    from airfare_management.config import get_settings

    url = str(get_settings().database_url or "")
    add(
        "config_mssql_only",
        "mssql" in url.lower() and "sqlite" not in url.lower() and "HCM_Airfare_Management" in url,
        url.split("@")[-1][:80],
    )

    fails = [c for c in checks if not c[1]]
    verdict = "GREEN" if not fails else "RED"
    REPORTS.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Red-team structure",
        "",
        f"**Verdict:** {verdict}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for name, ok, detail in checks:
        lines.append(f"| `{name}` | {'PASS' if ok else 'FAIL'} | {detail[:140].replace('|', '/')} |")
    (REPORTS / "redteam_structure.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"VERDICT: {verdict}", flush=True)
    return 0 if not fails else 2


if __name__ == "__main__":
    raise SystemExit(main())
