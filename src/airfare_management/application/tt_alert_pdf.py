"""Backward-compatible re-exports — canonical module is tt_attendance_report. """

from __future__ import annotations

from airfare_management.application.tt_attendance_report import (  # noqa: F401
    LATE_PDF_COLUMNS,
    build_late_alert_pdf,
    caption_for_digest,
    late_as_clock as _late_as_clock,
    late_report_row,
)

__all__ = [
    "LATE_PDF_COLUMNS",
    "build_late_alert_pdf",
    "caption_for_digest",
    "late_report_row",
]
