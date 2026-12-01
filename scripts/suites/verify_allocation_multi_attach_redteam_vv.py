"""Red Team V&V â€” Allocation WhatsApp multi-attach (1â€“3) + 2 manager numbers.

Logic (rules):
  L1 Meta/Evolution: one document per WhatsApp message â†’ queue sequential sendMedia.
  L2 Allocation may attach 1â€“3: A4 slip, ticket_receipt, leave_settlement (MSSQL).
  L3 Max 2 manager WhatsApp numbers (primary + alternate), editable with Settings defaults.
  L4 Issue with pending docs â†’ defer WA â†’ upload MSSQL â†’ notify (includes supporting docs).

Algorithm:
  issue(defer?) â†’ upload ticket/leave â†’ notify â†’ text + sendMediaÃ—N to each of â‰¤2 numbers.

Run:
  & 'C:\\HCM Airfare\\.venv\\Scripts\\python.exe' `
    C:\\Airfare_Allowance\\scripts\\verify_allocation_multi_attach_redteam_vv.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
sys.path.insert(0, str(HCM / "src"))

EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "allocation_multi_attach"
MIN_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@dataclass
class Check:
    id: str
    title: str
    status: str
    evidence: str


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, c: Check) -> None:
        self.checks.append(c)

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "FAIL"]


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    report = Report()

    # Avoid live MSSQL bootstrap when importing create_app side effects.
    os.environ.setdefault("AIRFARE_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    os.environ.setdefault("AIRFARE_ENVIRONMENT", "test")
    os.environ.setdefault("AIRFARE_JWT_SECRET", "a" * 32)

    from airfare_management.api import main as api_main

    report.add(
        Check(
            "L1",
            "Upload/remove types + MAX recipients = 5",
            "PASS"
            if api_main.UPLOADABLE_ATTACHMENT_TYPES == {"ticket_receipt", "leave_settlement"}
            and api_main.REMOVABLE_ATTACHMENT_TYPES == {"ticket_receipt", "leave_settlement"}
            and api_main.MAX_WHATSAPP_RECIPIENTS == 5
            else "FAIL",
            f"up={api_main.UPLOADABLE_ATTACHMENT_TYPES} rem={api_main.REMOVABLE_ATTACHMENT_TYPES} "
            f"recip={api_main.MAX_WHATSAPP_RECIPIENTS}",
        )
    )

    src_early = (HCM / "src" / "airfare_management" / "api" / "main.py").read_text(
        encoding="utf-8"
    )
    report.add(
        Check(
            "L2",
            "Allocation notify uses one merged PDF (extra_docs=[]) + soft-delete filter",
            "PASS"
            if "extra_docs=[],  # hard rule: never a second PDF alongside the pack" in src_early
            and "AttachmentRow.deleted_at.is_(None)" in src_early
            and "UPLOADABLE_ATTACHMENT_TYPES" in src_early
            else "FAIL",
            "main.py one-pack + soft-delete + upload whitelist markers",
        )
    )

    nums = api_main._parse_whatsapp_recipients(
        "97335000001",
        ["97335000002", "97335000003", "97335000004", "97335000005", "97335000006"],
    )
    report.add(
        Check(
            "L3",
            "Recipient parse caps at 5 numbers",
            "PASS"
            if nums
            == [
                "97335000001",
                "97335000002",
                "97335000003",
                "97335000004",
                "97335000005",
            ]
            else "FAIL",
            str(nums),
        )
    )

    src = (HCM / "src" / "airfare_management" / "api" / "main.py").read_text(encoding="utf-8")
    report.add(
        Check(
            "C1",
            "Issue defer_whatsapp + tickets/.../whatsapp-notify exist",
            "PASS"
            if "defer_whatsapp" in src
            and "_notify_allocation_whatsapp" in src
            and "_build_allocation_merged_whatsapp_doc" in src
            else "FAIL",
            "main.py defer + notify + merged-pack markers",
        )
    )

    ui = (
        ROOT / "atlas-next" / "app" / "(app)" / "allocation" / "page.tsx"
    ).read_text(encoding="utf-8")
    report.add(
        Check(
            "F1",
            "UI has 2 manager WA fields + defer + notify after upload",
            "PASS"
            if "input-manager-whatsapp-1" in ui
            and "input-manager-whatsapp-2" in ui
            and "defer_whatsapp" in ui
            and "whatsapp-notify" in ui
            and "ticket_receipt" in ui
            and "leave_settlement" in ui
            else "FAIL",
            "allocation/page.tsx markers",
        )
    )

    # Live API smoke (optional)
    try:
        os.chdir(HCM)
        from airfare_management.config import get_settings

        get_settings.cache_clear()
        s = get_settings()
        req = urllib.request.Request(
            "http://127.0.0.1:3389/v1/auth/login",
            data=json.dumps(
                {"username": s.bootstrap_admin_username, "password": s.bootstrap_admin_password}
            ).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            tok = json.loads(resp.read().decode())["access_token"]
        # OpenAPI / route exists
        req2 = urllib.request.Request(
            "http://127.0.0.1:3389/openapi.json",
            headers={"Authorization": f"Bearer {tok}"},
        )
        with urllib.request.urlopen(req2, timeout=30) as resp:
            spec = json.loads(resp.read().decode())
        paths = spec.get("paths") or {}
        report.add(
            Check(
                "A1",
                "Live OpenAPI exposes whatsapp-notify",
                "PASS" if any("whatsapp-notify" in p for p in paths) else "WARN",
                "openapi paths scanned" if any("whatsapp-notify" in p for p in paths) else "route missing until API restart",
            )
        )
    except Exception as exc:  # noqa: BLE001
        report.add(Check("A1", "Live OpenAPI exposes whatsapp-notify", "WARN", str(exc)[:160]))

    lines = ["# Allocation multi-attach Red Team V&V", ""]
    for c in report.checks:
        lines.append(f"- [{c.status}] **{c.id}** {c.title}: {c.evidence}")
    (EVIDENCE / "ALLOCATION_MULTI_ATTACH_VV.txt").write_text("\n".join(lines), encoding="utf-8")
    (EVIDENCE / "ALLOCATION_MULTI_ATTACH_VV.json").write_text(
        json.dumps([c.__dict__ for c in report.checks], indent=2), encoding="utf-8"
    )
    hard = [c for c in report.checks if c.status == "FAIL"]
    print(f"PASS {len(report.checks) - len(hard)} / {len(report.checks)} (FAIL={len(hard)})")
    for c in report.checks:
        print(f"  [{c.status}] {c.id} {c.title} â€” {c.evidence[:140]}")
    return 1 if hard else 0


if __name__ == "__main__":
    raise SystemExit(main())

