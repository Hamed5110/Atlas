"""Fill past days that have no HCM shift with the Focus daily roster, then recompute those days.

Only days before each employee's first current assignment are touched, so the live roster is
never changed. Route days are real in the past and are kept, except on the route shift's own
weekly off. Dry run by default; pass --apply to write. Focus is only read (SELECT).

    .venv\\Scripts\\python.exe scripts\\backfill_focus_roster_history.py --start 2026-09-12
    .venv\\Scripts\\python.exe scripts\\backfill_focus_roster_history.py --start 2026-09-12 --apply
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from airfare_management.application.focus_roster_import import (
    FOCUS_EMPLOYEE_CODES_SQL,
    FOCUS_ROSTER_SQL,
    Segment,
    build_segments,
    focus_day,
    from_focus_day,
    hcm_code,
    load_hcm_side,
    resolve_day,
    settle_route_days,
)
from airfare_management.application.time_tracking_service import recompute_company_day
from airfare_management.config import get_settings
from airfare_management.infrastructure.time_tracking_schema import TtAttendanceDayRow, TtEmployeeShiftRow
from airfare_management.infrastructure.schema import CompanyRow, new_id, utc_now

BACKUP_DIR = Path(r"var\backups\shift-fix")


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="first past day to fill")
    parser.add_argument("--end", type=date.fromisoformat, default=date.today() - timedelta(days=1), help="last day, default yesterday")
    parser.add_argument("--focus-db", default="Focus8030")
    parser.add_argument("--company", default="0001")
    parser.add_argument("--apply", action="store_true", help="write assignments and recompute (default is a dry run)")
    args = parser.parse_args()
    if not re.fullmatch(r"Focus[0-9A-Za-z]{1,12}", args.focus_db):
        parser.error("--focus-db must look like Focus8030")
    if args.end >= date.today() or args.end < args.start:
        parser.error("--end must be before today and not before --start")

    engine = create_engine(get_settings().database_url)
    with engine.connect() as focus:
        ids_by_code: dict[str, set[int]] = {}
        for r in focus.execute(text(FOCUS_EMPLOYEE_CODES_SQL.format(database=args.focus_db))):
            ids_by_code.setdefault(r.code, set()).add(int(r.iMasterId))
        ambiguous = {code for code, ids in ids_by_code.items() if len(ids) > 1}
        focus_days: dict[str, dict[date, int]] = {}
        params = {"first_day": focus_day(args.start), "last_day": focus_day(args.end)}
        for r in focus.execute(text(FOCUS_ROSTER_SQL.format(database=args.focus_db)), params):
            if r.employee_code not in ambiguous:
                focus_days.setdefault(r.employee_code, {})[from_focus_day(r.focus_day)] = int(r.focus_shift_id)

    with Session(engine) as session:
        company = session.get(CompanyRow, args.company)
        if company is None or company.deleted_at is not None:
            print(f"HCM company {args.company} not found.")
            return 1
        hcm = load_hcm_side(session, company.id)
        shifts_by_code = hcm["shifts_by_code"]
        usable = {code for code, row in shifts_by_code.items() if row.deleted_at is None}
        code_by_shift_id = {row.id: row.code for row in shifts_by_code.values()}
        by_employee: dict[str, list[TtEmployeeShiftRow]] = {}
        for a in hcm["assignments"]:
            by_employee.setdefault(str(a.employee_id), []).append(a)

        new_rows: list[tuple[str, object, Segment]] = []
        filled = Counter()
        no_roster: list[str] = []
        for emp in sorted(hcm["employees"], key=lambda e: e.code):
            own = by_employee.get(str(emp.id), [])
            existing = [Segment(a.effective_from, a.effective_to, code_by_shift_id.get(a.shift_id, "?")) for a in own]
            first_from = min((a.effective_from for a in own), default=args.end + timedelta(days=1))
            start = max(args.start, emp.join_date)
            end = min(args.end, first_from - timedelta(days=1))
            if end < start:
                continue
            window = [d for d in _days(start, end) if resolve_day(existing, d) is None]
            if not window:
                continue
            raw = focus_days.get(emp.code, {})
            daily = {d: (hcm_code(raw[d]) if d in raw else None) for d in _days(start, end)}
            daily = {d: (c if c in usable else None) for d, c in daily.items()}
            worked = Counter(c for c in daily.values() if c)
            if not worked:
                no_roster.append(f"{emp.code} {emp.full_name}")
                continue
            own_codes = frozenset(c for c, n in worked.items() if n * 2 >= len(daily))
            daily, _changed = settle_route_days(daily, shifts_by_code, None, own_codes)
            segments = build_segments(daily, start, end, end)
            for seg in segments:
                if seg.end is None or seg.end > end:
                    seg.end = end
            if any(resolve_day(segments, d) != daily[d] for d in window):
                raise AssertionError(f"history for {emp.code} does not replay to the Focus days")
            for seg in segments:
                new_rows.append((emp.code, emp.id, seg))
            filled[emp.code] = sum(1 for d in window if daily[d])

        print(f"Focus roster history {args.start} .. {args.end} for {company.name}:")
        print(f"  employees filled: {len(filled)}  days given a shift: {sum(filled.values())}  assignment rows: {len(new_rows)}")
        print("  shifts used:", dict(Counter(seg.shift_code for _c, _i, seg in new_rows).most_common()))
        if no_roster:
            print(f"  {len(no_roster)} employees without a Focus roster in the gap:", ", ".join(no_roster[:15]))
        if not args.apply:
            print("\nDry run: nothing written. Re-run with --apply to write and recompute.")
            return 0

        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup = BACKUP_DIR / f"attendance_days_before_backfill_{datetime.now():%Y%m%d_%H%M}.json"
        days = session.scalars(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company.id,
                TtAttendanceDayRow.work_date >= args.start,
                TtAttendanceDayRow.work_date <= args.end,
            )
        ).all()
        backup.write_text(
            json.dumps(
                [{c.key: (str(getattr(d, c.key)) if getattr(d, c.key) is not None else None) for c in d.__table__.columns} for d in days],
                indent=0,
            ),
            encoding="utf-8",
        )
        print(f"Backup of {len(days)} attendance days: {backup}")
        now = utc_now()
        for _code, emp_id, seg in new_rows:
            session.add(
                TtEmployeeShiftRow(
                    id=new_id(),
                    company_id=company.id,
                    employee_id=emp_id,
                    shift_id=shifts_by_code[seg.shift_code].id,
                    effective_from=seg.start,
                    effective_to=seg.end,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.flush()
        for d in _days(args.start, args.end):
            recompute_company_day(session, company_id=company.id, work_date=d)
        session.commit()
        print(f"Wrote {len(new_rows)} assignment rows and recomputed {len(_days(args.start, args.end))} days.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
