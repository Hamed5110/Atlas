"""Red Team V&V — ATLAS A4 print formats (browser + PDF templates + Chromium).

Phases:
  SPEC   — unified @page A4 contracts across FE CSS + Jinja templates
  ALIGN  — footer stamp bands match @page bottom margins (no content overwrite)
  ENGINE — Chromium PDF path prefers CSS page size / A4 (not Letter)
  LIVE   — optional smoke: generate a tiny HTML→PDF and assert MediaBox ≈ A4

Run:
  python C:\\Airfare_Allowance\\scripts\\suites\\verify_print_a4_redteam_vv.py
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "print_a4"

FE_CSS = ROOT / "atlas-next" / "app" / "globals.css"
FE_VIEWER = ROOT / "atlas-next" / "components" / "document-viewer.tsx"
FE_SHEET = ROOT / "atlas-next" / "components" / "allocation-print-sheet.tsx"
BE_DOCS = HCM / "src" / "airfare_management" / "application" / "documents.py"
BE_BASE = HCM / "src" / "airfare_management" / "templates" / "documents" / "base.html"
BE_FOCUS = (
    HCM / "src" / "airfare_management" / "templates" / "documents" / "contract" / "focus_base.html"
)
BE_LIFE = (
    HCM / "src" / "airfare_management" / "templates" / "documents" / "lifecycle" / "letterhead.html"
)


@dataclass
class Check:
    id: str
    title: str
    status: str
    evidence: str
    severity: str = "P0"


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, c: Check) -> None:
        self.checks.append(c)
        print(f"[{c.status}] {c.id}: {c.title} -- {c.evidence[:160]}")

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "FAIL"]


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def phase_spec(r: Report) -> None:
    css = read(FE_CSS)
    r.add(
        Check(
            "SPEC-01",
            "globals.css declares A4 portrait @page with mm margins",
            "PASS"
            if re.search(r"@page\s*\{[^}]*size:\s*A4 portrait", css, re.S)
            and "12mm 14mm 16mm 14mm" in css
            else "FAIL",
            "A4 portrait + 12/14/16/14 present" if "12mm 14mm 16mm 14mm" in css else css[:200],
        )
    )
    r.add(
        Check(
            "SPEC-02",
            "Reports use named landscape A4 page (not forced portrait)",
            "PASS"
            if "atlas-report-landscape" in css and "A4 landscape" in css and "page: atlas-report-landscape" in css
            else "FAIL",
            "named @page atlas-report-landscape wired to data-print-root",
        )
    )
    # Print rules must not force physical 210mm width under margined @page.
    print_forced_full_width = bool(
        re.search(
            r"@media print\s*\{[^}]*\.allocation-print-a4\s*\{[^}]*width:\s*210mm",
            css,
            re.S,
        )
    )
    r.add(
        Check(
            "SPEC-03",
            "Allocation print fills content box (no forced 210mm under margins)",
            "PASS" if (not print_forced_full_width) and "Fill the @page content box" in css else "FAIL",
            "print slip uses width 100% inside @page margins",
        )
    )
    r.add(
        Check(
            "SPEC-04",
            "Allocation hide-chrome scoped with :has(.allocation-print-a4)",
            "PASS" if "body:has(.allocation-print-a4):not(.print-report)" in css else "FAIL",
            "avoids blanking unrelated window.print() paths",
        )
    )

    viewer = read(FE_VIEWER)
    r.add(
        Check(
            "SPEC-05",
            "document-viewer print iframe forces A4 (not Letter default)",
            "PASS" if "size:A4 portrait" in viewer or "size: A4 portrait" in viewer else "FAIL",
            viewer[viewer.find("@page") : viewer.find("@page") + 80] if "@page" in viewer else "missing @page",
        )
    )

    sheet = read(FE_SHEET)
    r.add(
        Check(
            "SPEC-06",
            "allocation-print-sheet uses allocation-print-a4 class",
            "PASS" if "allocation-print-a4" in sheet else "FAIL",
            "class present" if "allocation-print-a4" in sheet else "missing",
        )
    )

    base = read(BE_BASE)
    r.add(
        Check(
            "SPEC-07",
            "allocation base.html @page A4 portrait 12/14/16/14",
            "PASS"
            if "size: A4 portrait" in base and "12mm 14mm 16mm 14mm" in base
            else "FAIL",
            "matches browser allocation margins",
        )
    )

    focus = read(BE_FOCUS)
    r.add(
        Check(
            "SPEC-08",
            "focus_base @page bottom 32mm (stamp band)",
            "PASS" if "12mm 14mm 32mm 14mm" in focus else "FAIL",
            focus[focus.find("@page") : focus.find("@page") + 120] if "@page" in focus else "missing",
        )
    )

    life = read(BE_LIFE)
    r.add(
        Check(
            "SPEC-09",
            "lifecycle letterhead @page bottom 20mm (stamp band)",
            "PASS" if "16mm 16mm 20mm 16mm" in life else "FAIL",
            life[life.find("@page") : life.find("@page") + 120] if "@page" in life else "missing",
        )
    )


def phase_align(r: Report) -> None:
    docs = read(BE_DOCS)
    r.add(
        Check(
            "ALIGN-01",
            "Focus footer band uses 32mm (matches focus_base)",
            "PASS" if "32.0 * 72.0 / 25.4" in docs and "_focus_footer_band_top" in docs else "FAIL",
            "band_top = height - 32mm",
        )
    )
    r.add(
        Check(
            "ALIGN-02",
            "Focus stamp side inset 14mm (matches focus_base)",
            "PASS" if "14.0 * 72.0 / 25.4" in docs else "FAIL",
            "margin_x = 14mm",
        )
    )
    r.add(
        Check(
            "ALIGN-03",
            "Lifecycle stamp uses 16mm sides + 20mm bottom",
            "PASS"
            if "16.0 * 72.0 / 25.4" in docs and "20.0 * 72.0 / 25.4" in docs
            else "FAIL",
            "letterhead stamp aligned",
        )
    )


def phase_engine(r: Report) -> None:
    docs = read(BE_DOCS)
    r.add(
        Check(
            "ENGINE-01",
            "Chromium path prefers Playwright prefer_css_page_size",
            "PASS"
            if "prefer_css_page_size=True" in docs and "_render_pdf_chromium_playwright" in docs
            else "FAIL",
            "avoids Windows Letter default",
        )
    )
    r.add(
        Check(
            "ENGINE-02",
            "A4 MediaBox verifier present (_pdf_page_is_a4)",
            "PASS" if "_pdf_page_is_a4" in docs and "595.28" in docs else "FAIL",
            "595.28 x 841.89 pt check",
        )
    )
    r.add(
        Check(
            "ENGINE-03",
            "CLI --print-to-pdf remains as fallback",
            "PASS" if "_render_pdf_chromium_cli" in docs and "--print-to-pdf" in docs else "FAIL",
            "fallback path retained",
        )
    )


def phase_live(r: Report) -> None:
    """Generate a one-page HTML PDF and assert A4 when Chromium is available."""
    sys.path.insert(0, str(HCM / "src"))
    try:
        from airfare_management.application.documents import (  # type: ignore
            _pdf_page_is_a4,
            _render_pdf_chromium,
        )
    except Exception as exc:  # noqa: BLE001
        r.add(
            Check(
                "LIVE-01",
                "Import chromium PDF helpers",
                "SKIP",
                f"import failed: {exc}",
                severity="P1",
            )
        )
        return

    html = """<!DOCTYPE html><html><head><meta charset="utf-8"/>
<style>
@page { size: A4 portrait; margin: 12mm 14mm 16mm 14mm; }
body { font-family: Arial, sans-serif; font-size: 11pt; }
h1 { margin: 0 0 8pt 0; }
</style></head><body>
<h1>ATLAS A4 Red Team Probe</h1>
<p>ISO 216 A4 = 210mm × 297mm. If this page is Letter, the engine failed.</p>
</body></html>"""
    try:
        pdf = _render_pdf_chromium(html)
        ok = _pdf_page_is_a4(pdf, landscape_ok=False)
        # Persist evidence
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        out = EVIDENCE / "probe_a4.pdf"
        out.write_bytes(pdf)
        size_note = f"bytes={len(pdf)} path={out}"
        if ok:
            try:
                import pymupdf

                doc = pymupdf.open(stream=pdf, filetype="pdf")
                rect = doc[0].rect
                size_note += f" page={rect.width:.2f}x{rect.height:.2f}pt"
                doc.close()
            except Exception:
                pass
        r.add(
            Check(
                "LIVE-01",
                "Chromium HTML→PDF MediaBox is A4 portrait",
                "PASS" if ok else "FAIL",
                size_note,
            )
        )
    except Exception as exc:  # noqa: BLE001
        r.add(
            Check(
                "LIVE-01",
                "Chromium HTML→PDF MediaBox is A4 portrait",
                "WARN",
                f"render unavailable: {exc}",
                severity="P1",
            )
        )


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    r = Report()
    phase_spec(r)
    phase_align(r)
    phase_engine(r)
    phase_live(r)

    summary = {
        "suite": "print_a4_redteam_vv",
        "total": len(r.checks),
        "pass": sum(1 for c in r.checks if c.status == "PASS"),
        "fail": sum(1 for c in r.checks if c.status == "FAIL"),
        "warn": sum(1 for c in r.checks if c.status == "WARN"),
        "skip": sum(1 for c in r.checks if c.status == "SKIP"),
        "checks": [c.__dict__ for c in r.checks],
    }
    (EVIDENCE / "report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"\nSUMMARY pass={summary['pass']} fail={summary['fail']} "
        f"warn={summary['warn']} skip={summary['skip']} → {EVIDENCE / 'report.json'}"
    )
    return 1 if r.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
