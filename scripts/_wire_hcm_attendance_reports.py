"""Wire HCM Attendance into Reports catalog + fix PDF wrap/overlap (Paragraph cells)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(r"C:\HCM Airfare\src\airfare_management")

# ---------- 1) ReportName ----------
schema = ROOT / "api" / "schemas" / "report.py"
st = schema.read_text(encoding="utf-8")
if '"hcm-attendance"' not in st:
    st = st.replace(
        '    "airfare-payable-exceptions",\n]',
        '    "airfare-payable-exceptions",\n    "hcm-attendance",\n]',
        1,
    )
    schema.write_text(st, encoding="utf-8")
    print("ReportName +hcm-attendance")
else:
    print("ReportName already has hcm-attendance")

# ---------- 2) collect_report_rows ----------
rep = ROOT / "application" / "reporting.py"
rt = rep.read_text(encoding="utf-8")
if "hcm-attendance" not in rt:
    # extend signature
    rt = rt.replace(
        """    *,
    year: int | None = None,
    as_of_date: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    \"\"\"Return report column headers and row tuples.\"\"\"
""",
        """    *,
    year: int | None = None,
    as_of_date: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    \"\"\"Return report column headers and row tuples.\"\"\"
""",
        1,
    )
    # insert handler before excess-recovery raise
    insert = '''
    if report_name == "hcm-attendance":
        from airfare_management.application.tt_attendance_report import (
            HCM_ATTENDANCE_COLUMNS,
            late_as_clock,
        )
        from airfare_management.domain.time_attendance import format_punch_hhmm
        from airfare_management.infrastructure.time_tracking_schema import (
            TtAttendanceDayRow,
            TtShiftRow,
        )

        df = date_from or as_of_date or date.today()
        dt = date_to or df
        q = (
            select(TtAttendanceDayRow, EmployeeRow, TtShiftRow)
            .join(EmployeeRow, EmployeeRow.id == TtAttendanceDayRow.employee_id)
            .outerjoin(TtShiftRow, TtShiftRow.id == TtAttendanceDayRow.shift_id)
            .where(
                TtAttendanceDayRow.work_date >= df,
                TtAttendanceDayRow.work_date <= dt,
            )
        )
        if company_id:
            q = q.where(TtAttendanceDayRow.company_id == company_id)
        if department:
            q = q.where(EmployeeRow.department == department)
        raw = session.execute(
            q.order_by(TtAttendanceDayRow.work_date.desc(), EmployeeRow.code).limit(5000)
        ).all()
        mgr_codes = {
            (emp.reporting_officer_id or "").strip()
            for _d, emp, _s in raw
            if (emp.reporting_officer_id or "").strip()
        }
        mgr_map: dict[str, str] = {}
        if mgr_codes:
            mq = select(EmployeeRow).where(
                EmployeeRow.code.in_(sorted(mgr_codes)),
                EmployeeRow.deleted_at.is_(None),
            )
            if company_id:
                mq = mq.where(EmployeeRow.company_id == company_id)
            for mgr in session.scalars(mq):
                mgr_map[mgr.code] = mgr.full_name
        out_rows: list[tuple[Any, ...]] = []
        for day, emp, shift in raw:
            code = (emp.reporting_officer_id or "").strip()
            out_rows.append(
                (
                    emp.full_name or "",
                    emp.code or "",
                    day.work_date.strftime("%d-%m-%Y"),
                    day.work_date.strftime("%a"),
                    (shift.code if shift else "") or "",
                    format_punch_hhmm(day.first_in) if day.first_in else "",
                    format_punch_hhmm(day.last_out) if day.last_out else "",
                    late_as_clock(int(day.late_minutes or 0)),
                    day.status or "",
                    mgr_map.get(code) or code,
                    emp.department or "",
                    getattr(emp, "nationality", None) or "",
                )
            )
        return list(HCM_ATTENDANCE_COLUMNS), out_rows

'''
    marker = '    if report_name != "excess-recovery":'
    if marker not in rt:
        raise SystemExit("excess-recovery marker missing")
    rt = rt.replace(marker, insert + marker, 1)

    # aggregate
    agg_old = '    if report_name == "employee-master":'
    if 'report_name == "hcm-attendance"' not in rt.split("def report_aggregate_value")[1]:
        rt = rt.replace(
            "def report_aggregate_value(\n"
            "    session: Session,\n"
            "    report_name: ReportName,\n"
            "    *,\n"
            "    year: int | None = None,\n"
            "    as_of_date: date | None = None,\n"
            "    company_id: str | None = None,\n"
            "    department: str | None = None,\n"
            ") -> int | Decimal:",
            "def report_aggregate_value(\n"
            "    session: Session,\n"
            "    report_name: ReportName,\n"
            "    *,\n"
            "    year: int | None = None,\n"
            "    as_of_date: date | None = None,\n"
            "    company_id: str | None = None,\n"
            "    department: str | None = None,\n"
            "    date_from: date | None = None,\n"
            "    date_to: date | None = None,\n"
            ") -> int | Decimal:",
            1,
        )
        rt = rt.replace(
            agg_old,
            '    if report_name == "hcm-attendance":\n'
            "        cols, rows = collect_report_rows(\n"
            "            session, report_name, year=year, as_of_date=as_of_date,\n"
            "            company_id=company_id, department=department,\n"
            "            date_from=date_from, date_to=date_to,\n"
            "        )\n"
            "        return len(rows)\n"
            + agg_old,
            1,
        )
    rep.write_text(rt, encoding="utf-8")
    ast.parse(rt)
    print("reporting.py hcm-attendance ok")
else:
    print("reporting already has hcm-attendance")

# ---------- 3) reports router filters date_from/date_to ----------
router = ROOT / "api" / "routers" / "reports.py"
rtext = router.read_text(encoding="utf-8")
if "date_from" not in rtext:
    rtext = rtext.replace(
        """def _report_filters(
    year: int | None,
    as_of_date: date | None,
    company_id: UUID | None,
    department: str | None,
) -> dict[str, Any]:
    return {
        "year": year,
        "as_of_date": as_of_date,
        "company_id": str(company_id) if company_id else None,
        "department": department,
    }
""",
        """def _report_filters(
    year: int | None,
    as_of_date: date | None,
    company_id: UUID | None,
    department: str | None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict[str, Any]:
    return {
        "year": year,
        "as_of_date": as_of_date,
        "company_id": str(company_id) if company_id else None,
        "department": department,
        "date_from": date_from,
        "date_to": date_to,
    }
""",
        1,
    )
    # Add query params to each endpoint that calls _report_filters
    rtext = rtext.replace(
        "department: str | None = Query(default=None, max_length=120),\n    ) -> dict[str, Any]:\n        filters = _report_filters(year, as_of_date, company_id, department)",
        "department: str | None = Query(default=None, max_length=120),\n"
        "        date_from: date | None = Query(default=None),\n"
        "        date_to: date | None = Query(default=None),\n"
        "    ) -> dict[str, Any]:\n"
        "        filters = _report_filters(year, as_of_date, company_id, department, date_from, date_to)",
    )
    rtext = rtext.replace(
        "department: str | None = Query(default=None, max_length=120),\n    ) -> Response:\n        filters = _report_filters(year, as_of_date, company_id, department)",
        "department: str | None = Query(default=None, max_length=120),\n"
        "        date_from: date | None = Query(default=None),\n"
        "        date_to: date | None = Query(default=None),\n"
        "    ) -> Response:\n"
        "        filters = _report_filters(year, as_of_date, company_id, department, date_from, date_to)",
    )
    # Special title for hcm-attendance PDF
    rtext = rtext.replace(
        '        title = report_name.replace("-", " ").title()\n        pdf = build_pdf_report(title, columns, rows)',
        '        title = (\n'
        '            "HCM Attendance Date-Wise Report"\n'
        '            if report_name == "hcm-attendance"\n'
        '            else report_name.replace("-", " ").title()\n'
        '        )\n'
        '        pdf = build_pdf_report(title, columns, rows)',
        1,
    )
    router.write_text(rtext, encoding="utf-8")
    ast.parse(rtext)
    print("reports router date filters ok")
else:
    print("reports router already has date_from")

# ---------- 4) SEED_DATASETS ----------
tpl = ROOT / "application" / "report_templates.py"
tt = tpl.read_text(encoding="utf-8")
if "hcm-attendance" not in tt:
    tt = tt.replace(
        '    ("excess-recovery", "Excess Recovery", "excess_recovery"),\n)',
        '    ("excess-recovery", "Excess Recovery", "excess_recovery"),\n'
        '    ("hcm-attendance", "HCM Attendance", "hcm_attendance"),\n)',
        1,
    )
    tpl.write_text(tt, encoding="utf-8")
    print("seed dataset ok")

# ---------- 5) build_pdf_report: Paragraph wrap + proportional widths ----------
doc = ROOT / "infrastructure" / "documents.py"
dt = doc.read_text(encoding="utf-8")
if "splitLongWords" not in dt:
    if "from reportlab.lib.styles import getSampleStyleSheet" in dt:
        dt = dt.replace(
            "from reportlab.lib.styles import getSampleStyleSheet",
            "from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet\n"
            "from reportlab.lib.enums import TA_LEFT\n"
            "from xml.sax.saxutils import escape as _xml_escape",
            1,
        )
    old_fn = '''def build_pdf_report(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    company_name: str = "HCM Airfare Management",
    generated_at: datetime | None = None,
) -> bytes:
    """Render a letterheaded, paginated landscape PDF report."""
    output = BytesIO()
    timestamp = (
        (generated_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=22 * mm,
        bottomMargin=16 * mm,
        title=title,
        author=company_name,
    )
    styles = getSampleStyleSheet()
    data = [list(columns), *[[str(value) for value in row] for row in rows]]
    if len(data) == 1:
        data.append(["No records" if index == 0 else "" for index in range(len(columns))])
    # Landscape A4 usable ~273mm; equal widths prevent ReportLab horizontal clip
    # (tables do not split by column — ReportLab docs / SO attendance PDF patterns).
    n_cols = max(1, len(columns))
    page_w, _page_h = landscape(A4)
    usable = page_w - document.leftMargin - document.rightMargin
    col_w = usable / float(n_cols)
    font_size = 7 if n_cols >= 10 else 8
    table = Table(data, colWidths=[col_w] * n_cols, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6F9")]),
                ("FONTSIZE", (0, 0), (-1, -1), font_size),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )'''

    new_fn = '''def _pdf_col_weight(header: str) -> float:
    """Proportional width: long text columns get more space (prevents overlap)."""
    key = re.sub(r"[^a-z0-9]", "", str(header or "").lower())
    if key in {"name", "employee", "fullnameto", "department", "fullnameofficer"}:
        return 2.6
    if key in {"nationality", "status", "shift", "shiftname"}:
        return 1.5
    if key in {"code", "date", "day", "timein", "timeout", "late", "in", "out"}:
        return 1.0
    return 1.3


def build_pdf_report(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    company_name: str = "HCM Airfare Management",
    generated_at: datetime | None = None,
) -> bytes:
    """Render a letterheaded, paginated landscape PDF report.

    Research: ReportLab Table plain strings do not wrap — long Name/Reporting To
    bleed into the next column. Use Paragraph cells + explicit colWidths
    (SO 2121909, ReportLab ch7) so larger fonts still wrap inside the column.
    """
    output = BytesIO()
    timestamp = (
        (generated_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=22 * mm,
        bottomMargin=16 * mm,
        title=title,
        author=company_name,
    )
    styles = getSampleStyleSheet()
    n_cols = max(1, len(columns))
    # Bigger readable type; wrap keeps cells from overlapping neighbors
    body_size = 9 if n_cols <= 12 else 8
    head_size = 9 if n_cols <= 12 else 8
    leading = body_size + 2
    header_style = ParagraphStyle(
        "pdf_hdr",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=head_size,
        leading=leading,
        textColor=colors.white,
        alignment=TA_LEFT,
        splitLongWords=1,
        wordWrap="LTR",
    )
    cell_style = ParagraphStyle(
        "pdf_cell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=body_size,
        leading=leading,
        textColor=colors.HexColor("#1A2332"),
        alignment=TA_LEFT,
        splitLongWords=1,
        wordWrap="LTR",
    )

    def _cell(value: Any, *, header: bool = False) -> Paragraph:
        text = _xml_escape(str(value if value is not None else "")).replace("\\n", "<br/>")
        return Paragraph(text or "&nbsp;", header_style if header else cell_style)

    data = [[_cell(c, header=True) for c in columns]]
    row_list = list(rows)
    if not row_list:
        data.append([_cell("No records" if i == 0 else "") for i in range(n_cols)])
    else:
        for row in row_list:
            vals = list(row)
            if len(vals) < n_cols:
                vals = vals + [""] * (n_cols - len(vals))
            data.append([_cell(vals[i]) for i in range(n_cols)])

    page_w, _page_h = landscape(A4)
    usable = page_w - document.leftMargin - document.rightMargin
    weights = [_pdf_col_weight(c) for c in columns]
    wsum = sum(weights) or 1.0
    col_widths = [usable * (w / wsum) for w in weights]
    table = Table(data, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6F9")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )'''

    if old_fn not in dt:
        raise SystemExit("build_pdf_report block not found for wrap patch")
    doc.write_text(dt.replace(old_fn, new_fn, 1), encoding="utf-8")
    # Fix accidental double-escape in _cell — we used \\n in the string which becomes \n in file
    # Actually in the write we have .replace("\\n", "<br/>") in the source string which is correct for Python file as .replace("\n", ...)
    # Wait - in the triple-quoted new_fn inside this script, I wrote .replace("\\n", "<br/>") which writes .replace("\n", ...) - good.
    ast.parse(doc.read_text(encoding="utf-8"))
    print("build_pdf_report wrap ok")
else:
    print("build_pdf_report already wraps")

print("DONE backend wire")
