"""Red Team V&V â€” Manager WhatsApp fixed defaults + legacy Other/paste restored.

Logic:
  L1 Up to 2 numbers (primary + alternate).
  L2 Defaults live in preference whatsapp_default_recipients (Settings â†’ WhatsApp).
  L3 Allocation can edit per ticket; Save as defaults writes preference.
  L4 Legacy free-form paste (Other) must remain available.

Run:
  & 'C:\\HCM Airfare\\.venv\\Scripts\\python.exe' `
    C:\\Airfare_Allowance\\scripts\\verify_wa_defaults_other_option_redteam_vv.py
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
sys.path.insert(0, str(HCM / "src"))
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "wa_defaults_other"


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

    from airfare_management.api import main as api_main  # noqa: F401 â€” path check below

    ui = (ROOT / "atlas-next" / "app" / "(app)" / "allocation" / "page.tsx").read_text(
        encoding="utf-8"
    )
    panel = (
        ROOT / "atlas-next" / "components" / "whatsapp-connection-panel.tsx"
    ).read_text(encoding="utf-8")

    report.add(
        Check(
            "F1",
            "Two labeled WA fields + Other/paste toggle restored",
            "PASS"
            if "input-manager-whatsapp-1" in ui
            and "input-manager-whatsapp-2" in ui
            and "btn-toggle-wa-other" in ui
            and "input-manager-whatsapp-other" in ui
            and "Other / paste (old option)" in ui
            else "FAIL",
            "allocation page markers",
        )
    )
    report.add(
        Check(
            "F2",
            "Save as defaults on Allocation",
            "PASS" if "btn-save-wa-defaults" in ui and "whatsapp_default_recipients" in ui else "FAIL",
            "save defaults mutation",
        )
    )
    report.add(
        Check(
            "F3",
            "Settings WhatsApp panel still edits defaults",
            "PASS"
            if "whatsapp_default_recipients" in panel and "Default WhatsApp numbers saved" in panel
            else "FAIL",
            "whatsapp-connection-panel.tsx",
        )
    )
    report.add(
        Check(
            "F4",
            "Placeholders are not fake filled sample numbers",
            "PASS"
            if 'placeholder="97335000001"' not in ui
            and "Type primary number" in ui
            else "FAIL",
            "avoid placeholder looking like value",
        )
    )
    report.add(
        Check(
            "L1",
            "API caps at 5 recipients",
            "PASS" if api_main.MAX_WHATSAPP_RECIPIENTS == 5 else "FAIL",
            str(api_main.MAX_WHATSAPP_RECIPIENTS),
        )
    )
    nums = api_main._parse_whatsapp_recipients(
        "97311111111,97322222222,97333333333,97344444444,97355555555,97366666666"
    )
    report.add(
        Check(
            "L2",
            "Paste of 6 numbers keeps first 5 only",
            "PASS"
            if nums
            == [
                "97311111111",
                "97322222222",
                "97333333333",
                "97344444444",
                "97355555555",
            ]
            else "FAIL",
            str(nums),
        )
    )

    lines = ["# WA defaults + Other option Red Team V&V", ""]
    for c in report.checks:
        lines.append(f"- [{c.status}] **{c.id}** {c.title}: {c.evidence}")
    (EVIDENCE / "WA_DEFAULTS_OTHER_VV.txt").write_text("\n".join(lines), encoding="utf-8")
    (EVIDENCE / "WA_DEFAULTS_OTHER_VV.json").write_text(
        json.dumps([c.__dict__ for c in report.checks], indent=2), encoding="utf-8"
    )
    hard = report.failed
    print(f"PASS {len(report.checks) - len(hard)} / {len(report.checks)}")
    for c in report.checks:
        print(f"  [{c.status}] {c.id} {c.title} â€” {c.evidence}")
    return 1 if hard else 0


if __name__ == "__main__":
    raise SystemExit(main())

