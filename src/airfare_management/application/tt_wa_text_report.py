"""Plain-text WhatsApp attendance reports: manager = own team first, then HR summary."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.database import EmployeeRow

NO_MANAGER = "No reporting manager"
NO_SUBSECTION = "No sub section"
HR_MAX_LINES = 80

# Keep WhatsApp body left-to-right (Bahrain phones often use RTL UI).
_LTR_MARK = "\u200E"  # LEFT-TO-RIGHT MARK — word starts from left
_LRE = "\u202A"  # LEFT-TO-RIGHT EMBEDDING
_PDF = "\u202C"  # POP DIRECTIONAL FORMATTING
_NBSP = "\u00A0"  # non-breaking space — WhatsApp keeps left indent

TITLES = {
    "late": "Late today",
    "not_reported_1h": "Still not in",
    "escalation_2h": "Still not in (escalation)",
    "missing_out": "No clock-out",
    "resolved": "Now clocked in",
    "test": "TEST - Late today",
    "digest_late": "Late report",
    "digest_absent": "Absent report",
    "digest_present": "Present report",
    "digest_normal": "Present report",
    "digest_full": "Full attendance report",
}

KIND_HEADINGS = {
    "late": "Came late",
    "no_punch": "Not in yet",
    "absent": "Absent",
    "no_out": "Forgot to clock out",
    "in_now": "Clocked in",
    "normal": "Present",
}
KIND_ORDER = ("late", "absent", "no_punch", "no_out", "normal", "in_now")


@dataclass
class ReportLine:
    """One employee row in a WhatsApp report."""

    employee_id: str
    name: str
    code: str
    kind: str
    shift_start: str = ""
    shift_end: str = ""
    first_in: datetime | None = None
    last_out: datetime | None = None
    late_minutes: int = 0
    manager: str = ""
    manager_code: str = ""
    sub_section: str = ""
    status: str = ""


def normalize_person_name(value: str | None) -> str:
    """Upper-case and collapse whitespace so 'NAVEEN KUMAR  KAMMARI' matches."""
    return " ".join((value or "").split()).upper()


class ManagerIndex:
    """Resolve ``reporting_officer_id`` (employee code *or* full name) to the manager row.

    Index is built from the full People master (any company) so cross-company
    reporting managers still resolve for WhatsApp digests and the Alerts grid.
    """

    def __init__(self, employees: Iterable[EmployeeRow]) -> None:
        """Index employees by code and by unique normalized name."""
        self._by_code: dict[str, EmployeeRow] = {}
        by_name: dict[str, list[EmployeeRow]] = defaultdict(list)
        for e in employees:
            if e.deleted_at is not None:
                continue
            if e.code:
                code_key = e.code.strip().upper()
                # Prefer active row when the same code appears in multiple companies.
                prev = self._by_code.get(code_key)
                if prev is None or (not prev.active and e.active):
                    self._by_code[code_key] = e
            if e.full_name:
                by_name[normalize_person_name(e.full_name)].append(e)
        self._by_name: dict[str, EmployeeRow] = {}
        for key, rows in by_name.items():
            active = [r for r in rows if r.active] or rows
            if len(active) == 1:
                self._by_name[key] = active[0]
            elif len(active) > 1:
                # Prefer a single distinct person when duplicates are same id/code.
                codes = {r.code.strip().upper() for r in active if r.code}
                if len(codes) == 1:
                    self._by_name[key] = active[0]

    def lookup(self, emp: EmployeeRow) -> tuple[str, EmployeeRow | None]:
        """Return (manager display name, manager row or None when not an employee)."""
        raw = (emp.reporting_officer_id or "").strip()
        if not raw:
            return "", None
        mgr = self._by_code.get(raw.upper()) or self._by_name.get(normalize_person_name(raw))
        if mgr is not None and mgr.id == emp.id:
            return "", None
        return (" ".join(mgr.full_name.split()) if mgr else " ".join(raw.split())), mgr


def build_manager_index(session: Session, company_id: str | None = None) -> ManagerIndex:
    """Load People master into a ManagerIndex.

    ``company_id`` is kept for call-site compatibility but managers are always
    resolved against the full master (any company) so Alerts / digests work.
    """
    _ = company_id
    return ManagerIndex(
        session.scalars(select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None)))
    )


def _hhmm(value: datetime | None) -> str:
    return value.strftime("%H:%M") if value else ""


def _day_label(work_date: date) -> str:
    return work_date.strftime("%a %d %b %Y")


def _clean(value: str | None, fallback: str = "") -> str:
    return " ".join((value or "").split()) or fallback


def _in_time(line: ReportLine) -> str:
    """Clock-in HH:MM, or — when missing."""
    punched = _hhmm(line.first_in)
    if punched and line.kind == "late" and line.late_minutes:
        return f"{punched} (+{int(line.late_minutes)}m)"
    return punched or "—"


def _out_time(line: ReportLine) -> str:
    """Clock-out HH:MM when present; empty when no out punch."""
    return _hhmm(line.last_out)


def _state_label(line: ReportLine) -> str:
    """Attendance state column (Late / Absent / Present / …)."""
    if line.status:
        return _clean(line.status)
    return {
        "late": "Late",
        "absent": "Absent",
        "no_punch": "Absent",
        "normal": "Present",
        "no_out": "Missing Punch",
        "in_now": "Present",
    }.get(line.kind, line.kind or "—")


def format_line(line: ReportLine) -> str:
    """Employee row: ``CODE / Name / in [/ out] / state`` — out only when punched."""
    code = _clean(line.code, "?").ljust(6)
    name = _clean(line.name, "?")
    inn = _in_time(line)
    out = _out_time(line)
    state = _state_label(line)
    if out:
        return f"{code} / {name} / in {inn} / out {out} / {state}"
    return f"{code} / {name} / in {inn} / {state}"


def format_lm_header(line: ReportLine) -> str:
    """Line-manager header: ``Line manager / code / time`` (time = team shift start)."""
    mgr = _clean(line.manager, NO_MANAGER)
    code = _clean(line.manager_code, "—")
    time = line.shift_start or "—"
    return f"Line manager / {mgr} / {code} / {time}"


def _preserve_left_spaces(line: str) -> str:
    """Keep leading left spaces (WhatsApp strips normal spaces; use NBSP)."""
    i = 0
    while i < len(line) and line[i] == " ":
        i += 1
    if not i:
        return line
    return (_NBSP * i) + line[i:]


def _force_ltr(text: str) -> str:
    """Force entire message to start from the left and keep left spacing."""
    lines: list[str] = []
    for raw in text.split("\n"):
        preserved = _preserve_left_spaces(raw)
        lines.append(f"{_LTR_MARK}{preserved}" if preserved else preserved)
    return f"{_LRE}{chr(10).join(lines)}{_PDF}"


def _footer(alert_type: str, late_after: int) -> str:
    if alert_type in ("late", "test", "digest_late"):
        return f"Late = clock-in more than {late_after} min after shift start (shift Late Mark)."
    if alert_type == "digest_absent":
        return "No punch on an assigned shift = Absent. Please follow up or mark leave."
    if alert_type in ("digest_present", "digest_normal"):
        return "Present only — punched and marked Present."
    if alert_type == "digest_full":
        return "Full roster — all attendance statuses (no Late/Absent/Present filter)."
    if alert_type in ("not_reported_1h", "escalation_2h"):
        return "Please call them or mark leave in ATLAS."
    if alert_type == "missing_out":
        return "Please ask them to correct the punch."
    return ""


def _sorted(lines: Iterable[ReportLine]) -> list[ReportLine]:
    rank = {k: i for i, k in enumerate(KIND_ORDER)}
    return sorted(
        lines,
        key=lambda ln: (
            _clean(ln.sub_section).lower(),
            _clean(ln.manager).lower(),
            rank.get(ln.kind, 9),
            ln.shift_start,
            ln.code,
            ln.name,
        ),
    )


def _serial_label(n: int, *, pad: int) -> str:
    """``1.`` or zero-padded ``0001.`` when pad>=4 (full roster)."""
    if pad >= 4:
        return f"{n:0{pad}d}."
    return f"{n:>2}."


def _emit_grouped_lines(
    out: list[str],
    lines: list[ReportLine],
    *,
    max_lines: int | None = None,
    start_n: int = 0,
    show_lm: bool = True,
    serial_pad: int = 0,
    restart_serial_per_sub: bool = False,
) -> int:
    """Append subsection → LM (once) → ``code / name / time`` rows. Returns lines shown.

    Line manager header is printed at most once per sub section (not repeated for
    every manager group inside the same sub).
    """
    shown = 0
    n = start_n
    by_sub: dict[str, list[ReportLine]] = defaultdict(list)
    for ln in _sorted(lines):
        by_sub[_clean(ln.sub_section, NO_SUBSECTION)].append(ln)
    for sub in sorted(by_sub, key=lambda s: (s == NO_SUBSECTION, s.lower())):
        if max_lines is not None and shown >= max_lines:
            break
        if restart_serial_per_sub:
            n = 0
        out.append("")
        out.append(f"*Sub section: {sub}*")
        group = by_sub[sub]
        if show_lm and group:
            # One LM line for the whole sub section — prefer a real manager over "No reporting manager".
            sample = next(
                (ln for ln in group if _clean(ln.manager) and _clean(ln.manager) != NO_MANAGER),
                group[0],
            )
            out.append(
                format_lm_header(
                    ReportLine(
                        employee_id="",
                        name="",
                        code="",
                        kind=sample.kind,
                        shift_start=sample.shift_start,
                        manager=_clean(sample.manager, NO_MANAGER),
                        manager_code=_clean(sample.manager_code),
                        sub_section=sub,
                    )
                )
            )
        for ln in group:
            if max_lines is not None and shown >= max_lines:
                break
            n += 1
            shown += 1
            # 2-space left indent under subsection/LM; full report uses 0001.
            out.append(f"  {_serial_label(n, pad=serial_pad)} {format_line(ln)}")
    return shown


def _full_report_opts(alert_type: str) -> dict[str, int | bool]:
    """Serial 0001… by sub section for the full roster digest."""
    if alert_type != "digest_full":
        return {}
    return {"serial_pad": 4, "restart_serial_per_sub": True}


def _emit_serial_by_code(
    out: list[str],
    lines: list[ReportLine],
    *,
    max_lines: int | None = None,
) -> int:
    """Flat serial list by employee code (0001., 0002., …). Same row text as old report."""
    shown = 0
    for i, ln in enumerate(_sorted_by_code(lines), start=1):
        if max_lines is not None and shown >= max_lines:
            break
        out.append(f"  {_serial_label(i, pad=4)} {format_line(ln)}")
        shown += 1
    return shown


def format_manager_report(
    *,
    alert_type: str,
    work_date: date,
    manager_name: str,
    lines: list[ReportLine],
    late_after: int,
    company_name: str = "",
    group_by: str = "subsection",
) -> str:
    """One short message for one manager listing only their own team."""
    first = manager_name.split()[0].title() if manager_name.strip() else "Manager"
    out = [f"*{TITLES.get(alert_type, alert_type)}* - {_day_label(work_date)}"]
    out.append(f"Hi {first}, your team: {len(lines)}")
    if (group_by or "").strip().lower() == "employee":
        out.append("")
        _emit_serial_by_code(out, lines)
    else:
        full_opts = _full_report_opts(alert_type)
        kinds = {ln.kind for ln in lines}
        if alert_type != "digest_full" and len(kinds) > 1:
            for kind in KIND_ORDER:
                group = [ln for ln in lines if ln.kind == kind]
                if not group:
                    continue
                out.append("")
                out.append(f"{KIND_HEADINGS[kind]} ({len(group)})")
                _emit_grouped_lines(out, group, show_lm=False, **full_opts)
        else:
            _emit_grouped_lines(out, lines, show_lm=False, **full_opts)
    out.append("")
    foot = _footer(alert_type, late_after)
    if foot:
        out.append(foot)
    out.append(f"- {company_name or 'ATLAS'} HR")
    return _force_ltr("\n".join(out))


def format_hr_report(
    *,
    alert_type: str,
    work_date: date,
    lines: list[ReportLine],
    managers_sent: set[str],
    late_after: int,
    company_name: str = "",
    max_lines: int | None = None,
    group_by: str = "subsection",
) -> str:
    """Company summary: subsection → LM → rows, or flat serial by employee code."""
    real_managers = sorted({_clean(ln.manager) for ln in lines if _clean(ln.manager)})
    sent = [m for m in real_managers if m in managers_sent]
    full_opts = _full_report_opts(alert_type)
    limit = max_lines
    if limit is None:
        limit = None if alert_type == "digest_full" else HR_MAX_LINES

    counts: dict[str, int] = defaultdict(int)
    for ln in lines:
        counts[ln.kind] += 1
    if alert_type == "digest_full":
        status_counts: dict[str, int] = defaultdict(int)
        for ln in lines:
            status_counts[_state_label(ln)] += 1
        summary = ", ".join(f"{k} {v}" for k, v in sorted(status_counts.items()))
    else:
        summary = ", ".join(f"{KIND_HEADINGS[k].lower()} {counts[k]}" for k in KIND_ORDER if counts[k])

    out = [f"*{TITLES.get(alert_type, alert_type)}* - {_day_label(work_date)}"]
    out.append(f"HR summary: {len(lines)} people ({summary})")
    if (group_by or "").strip().lower() == "employee":
        out.append("")
        shown = _emit_serial_by_code(out, lines, max_lines=limit)
    else:
        shown = _emit_grouped_lines(out, lines, max_lines=limit, show_lm=True, **full_opts)
    if limit is not None and len(lines) > shown:
        more = len(lines) - shown
        out.append(f"...and {more} more. Full list: ATLAS > Time Tracking > Attendance.")
    out.append("")
    if real_managers:
        out.append(f"Managers informed: {len(sent)} of {len(real_managers)}.")
        if len(sent) < len(real_managers):
            out.append("Add manager WhatsApp numbers in Time Tracking > Alerts.")
    foot = _footer(alert_type, late_after)
    if foot:
        out.append(foot)
    out.append(f"- {company_name or 'ATLAS'} HR")
    return _force_ltr("\n".join(out))


def split_lines_by_sub_section(lines: list[ReportLine]) -> list[tuple[str, list[ReportLine]]]:
    """Ordered (sub_section, lines) groups for full-report WhatsApp chunks."""
    by_sub: dict[str, list[ReportLine]] = defaultdict(list)
    for ln in _sorted(lines):
        by_sub[_clean(ln.sub_section, NO_SUBSECTION)].append(ln)
    return [(sub, by_sub[sub]) for sub in sorted(by_sub, key=lambda s: (s == NO_SUBSECTION, s.lower()))]


NO_COMPANY = "No company"
NO_REPORTING_MANAGER = "No reporting manager"
FULL_GROUP_BY = frozenset({"subsection", "company", "reporting_manager", "employee"})


def _sorted_by_code(lines: Iterable[ReportLine]) -> list[ReportLine]:
    """Serial order by employee code (0001, 0002, …) then name."""
    return sorted(
        lines,
        key=lambda ln: ((ln.code or "").strip().upper(), (ln.name or "").strip().upper()),
    )


def split_lines_by_group(
    lines: list[ReportLine],
    *,
    group_by: str = "subsection",
    company_label: Callable[[ReportLine], str] | None = None,
) -> list[tuple[str, list[ReportLine]]]:
    """Group report lines by sub section, company, reporting manager, or employee code order.

    ``employee`` = one flat list serial by code (0001, 0002, …); no band headers.
    """
    mode = (group_by or "subsection").strip().lower()
    if mode not in FULL_GROUP_BY:
        mode = "subsection"
    if mode == "employee":
        # Empty label → PDF/chat keep columns, no group band; rows serial by code.
        return [("", _sorted_by_code(lines))]
    buckets: dict[str, list[ReportLine]] = defaultdict(list)
    for ln in _sorted(lines):
        if mode == "company":
            if company_label is not None:
                try:
                    label = _clean(str(company_label(ln) or ""), NO_COMPANY)
                except Exception:  # noqa: BLE001
                    label = NO_COMPANY
            else:
                label = NO_COMPANY
        elif mode == "reporting_manager":
            label = _clean(ln.manager, NO_REPORTING_MANAGER)
        else:
            label = _clean(ln.sub_section, NO_SUBSECTION)
        buckets[label].append(ln)

    def _empty_last(name: str) -> tuple[bool, str]:
        empties = {NO_SUBSECTION, NO_COMPANY, NO_REPORTING_MANAGER}
        return (name in empties, name.lower())

    return [(name, buckets[name]) for name in sorted(buckets, key=_empty_last)]
