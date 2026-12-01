"""CLI: render late-alert PDF with fresh imports (escapes zombie parent process).

Reads JSON from stdin:
  { "title", "company_name", "work_date": "YYYY-MM-DD", "rows": [[...], ...] }
Writes raw PDF bytes to stdout.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from typing import Any


def main() -> int:
    raw = sys.stdin.buffer.read()
    if not raw:
        print("empty stdin", file=sys.stderr)
        return 2
    try:
        payload: dict[str, Any] = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        print(f"invalid json: {exc}", file=sys.stderr)
        return 2

    from airfare_management.application.tt_attendance_report import build_late_alert_pdf
    from airfare_management.infrastructure.documents import PDF_CREATOR

    work = date.fromisoformat(str(payload["work_date"])[:10])
    rows = payload.get("rows") or []
    pdf = build_late_alert_pdf(
        title=str(payload.get("title") or "Late Attendance"),
        company_name=str(payload.get("company_name") or "ATLAS HCM"),
        rows=rows,
        work_date=work,
    )
    if PDF_CREATOR.encode("ascii") not in pdf:
        print("fingerprint missing after render", file=sys.stderr)
        return 3
    sys.stdout.buffer.write(pdf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
