#!/usr/bin/env python3
"""Linking + alias V&V — trailing-slash redirects and finance aliases."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
REPORTS = ROOT / "tests" / "reports"
BASE = "http://127.0.0.1:3389"

checks: list[dict] = []


def add(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail[:400]})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail[:180]}", flush=True)


def main() -> int:
    from airfare_management.config import get_settings

    settings = get_settings()
    with httpx.Client(base_url=BASE, timeout=60.0, follow_redirects=False) as client:
        # Trailing-slash canonicalization
        for route in ("dashboard", "employees", "reports", "finance"):
            r = client.get(f"/{route}")
            add(
                f"slash-redirect-{route}",
                r.status_code in (307, 308, 200),
                f"HTTP {r.status_code} loc={r.headers.get('location', '')}",
            )
            if r.status_code in (307, 308):
                add(
                    f"slash-target-{route}",
                    (r.headers.get("location") or "").endswith("/"),
                    r.headers.get("location", ""),
                )

        login = client.post(
            "/v1/auth/login",
            json={
                "username": settings.bootstrap_admin_username,
                "password": settings.bootstrap_admin_password,
            },
        )
        add("auth", login.status_code == 200, f"HTTP {login.status_code}")
        if login.status_code != 200:
            _write("RED")
            return 2
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # Finance aliases
        for p in ("/v1/finance/ledger", "/v1/finance/ledger-report", "/v1/gl/accounts", "/v1/finance/accounts"):
            r = client.get(p, headers=headers)
            add(f"api-{p.split('/')[-1]}", r.status_code == 200, f"HTTP {r.status_code}")

        # UI with trailing slash still 200
        for route in ("/login/", "/dashboard/", "/finance/", "/reports/"):
            r = client.get(route, follow_redirects=True)
            add(f"ui-{route.strip('/')}", r.status_code == 200, f"HTTP {r.status_code}")

        # Removed merge UI must 404 (not SPA soft-200)
        merge_ui = client.get("/tools/merge-files/", follow_redirects=True)
        add("ui-merge-files-gone", merge_ui.status_code == 404, f"HTTP {merge_ui.status_code}")
        merge_api = client.post("/v1/admin/merge-dedupe", headers=headers)
        add("api-merge-dedupe-gone", merge_api.status_code == 404, f"HTTP {merge_api.status_code}")

    fails = [c for c in checks if not c["ok"]]
    verdict = "GREEN" if not fails else "RED"
    _write(verdict)
    print(f"VERDICT: {verdict}", flush=True)
    return 0 if not fails else 2


def _write(verdict: str) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    payload = {"verdict": verdict, "checks": checks}
    (REPORTS / "LINKING_VV.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    lines = [
        "# Linking V&V",
        "",
        f"**Verdict:** {verdict}",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    for c in checks:
        lines.append(
            f"| `{c['name']}` | {'PASS' if c['ok'] else 'FAIL'} | {c['detail'][:140].replace('|', '/')} |"
        )
    (REPORTS / "LINKING_VV.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
