"""Red Team V&V â€” Attachment upload 409 on identical Ticket+Leave PDFs.

Root cause: attachments.storage_key UNIQUE used content-hash only â†’ second
identical upload (Ticket + Leave settlement same file) â†’ IntegrityError â†’
"The record conflicts with existing data." â†’ WhatsApp notify missed docs.

Fix: unique storage_key per row; shared on-disk sha256 blob.

Run:
  & 'C:\\HCM Airfare\\.venv\\Scripts\\python.exe' `
    C:\\Airfare_Allowance\\scripts\\verify_attachment_unique_key_redteam_vv.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
sys.path.insert(0, str(HCM / "src"))
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "attachment_unique_key"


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
    os.environ.setdefault("AIRFARE_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    os.environ.setdefault("AIRFARE_ENVIRONMENT", "test")
    os.environ.setdefault("AIRFARE_JWT_SECRET", "a" * 32)

    from airfare_management.api import main as api_main

    report = Report()
    content = b"%PDF-1.4 same bytes for ticket and leave\n%%EOF\n"
    digest = hashlib.sha256(content).hexdigest()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        k1 = api_main._write_attachment_blob(root, digest, content)
        k2 = api_main._write_attachment_blob(root, digest, content)
        report.add(
            Check(
                "L1",
                "Identical PDFs get distinct storage_keys",
                "PASS" if k1 != k2 else "FAIL",
                f"k1={k1} k2={k2}",
            )
        )
        blob = root / digest[:2] / digest
        report.add(
            Check(
                "L2",
                "Shared content-addressed blob written once",
                "PASS" if blob.is_file() and blob.read_bytes() == content else "FAIL",
                str(blob),
            )
        )

    src = (HCM / "src" / "airfare_management" / "api" / "main.py").read_text(encoding="utf-8")
    report.add(
        Check(
            "C1",
            "Upload uses _write_attachment_blob (not raw digest key)",
            "PASS"
            if "_write_attachment_blob(attachment_root, digest, content)" in src
            and 'storage_key = f"{digest[:2]}/{digest}"' not in src
            else "FAIL",
            "main.py upload path",
        )
    )

    lines = ["# Attachment unique key Red Team V&V", ""]
    for c in report.checks:
        lines.append(f"- [{c.status}] **{c.id}** {c.title}: {c.evidence}")
    (EVIDENCE / "ATTACHMENT_UNIQUE_KEY_VV.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"PASS {len(report.checks) - len(report.failed)} / {len(report.checks)}")
    for c in report.checks:
        print(f"  [{c.status}] {c.id} {c.title} â€” {c.evidence[:120]}")
    return 1 if report.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

