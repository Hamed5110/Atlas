"""Give employees the same day-by-day shifts as their Focus roster (active Focus shifts only).

Dry run by default; pass --apply to write. Focus is only read (SELECT). Run import_focus_shifts.py
first. Re-running with the same period changes nothing; to refresh a later period from Focus, pass
--replace-future (assignments starting on or after --start are replaced).

    .venv\\Scripts\\python.exe scripts\\import_focus_roster.py --start 2026-10-25
    .venv\\Scripts\\python.exe scripts\\import_focus_roster.py --start 2026-10-25 --csv roster_plan.csv
    .venv\\Scripts\\python.exe scripts\\import_focus_roster.py --start 2026-10-25 --apply
"""

from __future__ import annotations

import argparse
import csv
import re
from collections import Counter
from datetime import date, timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from airfare_management.application.focus_roster_import import (
    FOCUS_EMPLOYEE_CODES_SQL,
    FOCUS_ROSTER_SQL,
    LOOKAHEAD_DAYS,
    apply_roster,
    focus_day,
    from_focus_day,
    load_hcm_side,
    plan_roster,
    whatsapp_alerts_on,
)
from airfare_management.config import get_settings
from airfare_management.infrastructure.schema import CompanyRow

LABELS = {
    "assign": "new roster",
    "replace": "roster replaces current HCM shift",
    "keep": "already the same as Focus",
    "conflict": "skipped: needs a person to decide",
    "skip_no_roster": "skipped: no active Focus shift",
    "skip_not_in_focus": "skipped: not in Focus",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=date.fromisoformat, default=date.today() + timedelta(days=1), help="first day, default tomorrow")
    parser.add_argument("--until", type=date.fromisoformat, help="last day with Focus exceptions copied, default start + 12 months")
    parser.add_argument("--focus-db", default="Focus8030")
    parser.add_argument("--company", default="0001")
    parser.add_argument("--csv", help="also write the per-employee plan to this CSV file")
    parser.add_argument("--apply", action="store_true", help="write the assignments (default is a dry run)")
    parser.add_argument("--replace-future", action="store_true", help="replace HCM assignments that start on or after --start")
    parser.add_argument("--allow-past", action="store_true", help="allow --apply with a start date before today")
    parser.add_argument(
        "--route-days", type=int, default=LOOKAHEAD_DAYS,
        help=f"take Focus route-shift days only this many days ahead of --start (default {LOOKAHEAD_DAYS}); re-run monthly",
    )
    args = parser.parse_args()
    until = args.until or (args.start + timedelta(days=364))
    route_until = args.start + timedelta(days=max(0, args.route_days))
    if not re.fullmatch(r"Focus[0-9A-Za-z]{1,12}", args.focus_db):
        parser.error("--focus-db must look like Focus8080")
    if until < args.start:
        parser.error("--until is before --start")
    if args.apply and args.start < date.today() and not args.allow_past:
        parser.error("start date is in the past; past attendance would change. Add --allow-past if that is intended.")

    engine = create_engine(get_settings().database_url)
    with engine.connect() as focus:
        ids_by_code: dict[str, set[int]] = {}
        for r in focus.execute(text(FOCUS_EMPLOYEE_CODES_SQL.format(database=args.focus_db))):
            ids_by_code.setdefault(r.code, set()).add(int(r.iMasterId))
        focus_codes = set(ids_by_code)
        ambiguous = frozenset(code for code, ids in ids_by_code.items() if len(ids) > 1)
        focus_days: dict[str, dict[date, int]] = {}
        params = {"first_day": focus_day(args.start), "last_day": focus_day(until + timedelta(days=LOOKAHEAD_DAYS))}
        for r in focus.execute(text(FOCUS_ROSTER_SQL.format(database=args.focus_db)), params):
            if r.employee_code not in ambiguous:
                focus_days.setdefault(r.employee_code, {})[from_focus_day(r.focus_day)] = int(r.focus_shift_id)

    with Session(engine) as session:
        company = session.get(CompanyRow, args.company)
        if company is None or company.deleted_at is not None:
            print(f"HCM company {args.company} not found.")
            return 1
        hcm = load_hcm_side(session, company.id)
        if not any(code.startswith("FS") for code in hcm["shifts_by_code"]):
            print("No imported Focus shifts (FS...) yet. Run import_focus_shifts.py --apply first.")
            return 1
        plan = plan_roster(
            start=args.start, until=until, focus_codes=focus_codes, focus_days=focus_days,
            replace_future=args.replace_future, ambiguous_codes=ambiguous, route_until=route_until, **hcm,
        )
        names = {code: row.name for code, row in hcm["shifts_by_code"].items()}

        counts = Counter(line.action for line in plan)
        print(f"Focus roster {args.start.isoformat()} .. {until.isoformat()} for {len(plan)} active employees of {company.name}:")
        for action, label in LABELS.items():
            if counts[action]:
                print(f"  {counts[action]:>4}  {label}")
        rostered = [line for line in plan if line.action in ("assign", "replace", "keep")]
        print(f"  assignment rows to write: {sum(len(line.segments) for line in plan)}")

        print("\nMain shift per employee:")
        for code, n in sorted(Counter(line.main_shift for line in rostered).items()):
            print(f"  {code}  {n:>4}  {names.get(code, '')}")
        with_exceptions = [line for line in rostered if line.exception_shifts]
        if with_exceptions:
            print(f"\n{len(with_exceptions)} employees also have other shifts on some days (as in Focus):")
            patterns = Counter(
                f"{line.main_shift} + " + ", ".join(f"{c} x{n} days" for c, n in sorted(line.exception_shifts.items()))
                for line in with_exceptions
            )
            for pattern, n in patterns.most_common():
                print(f"  {n:>4}  {pattern}")
        dropped = sum(line.route_days_dropped for line in rostered)
        if dropped:
            print(
                f"\n{dropped} Focus route days kept on the regular shift: on the route shift's weekly off "
                f"or after {route_until.isoformat()} (old route documents)."
            )
        partial = [line for line in rostered if line.days_without_shift]
        if partial:
            print("\nDays left without a shift (Focus shift not active or no roster that day):")
            for line in partial:
                print(f"  {line.employee_code:<8} {line.employee_name[:32]:<32} {line.days_without_shift:>3} days")
        others = [line for line in plan if line.action not in ("assign", "keep")]
        if others:
            print("\nEmployees that need a look:")
            for line in others:
                print(f"  {line.employee_code:<12} {line.employee_name[:32]:<32} {LABELS[line.action]:<36} {line.reason}")
        print("\nWhatsApp late alerts:", "ON - rostered employees can trigger them from the start date" if whatsapp_alerts_on(session, company.id) else "off")

        if args.csv:
            with open(args.csv, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["employee_code", "employee_name", "action", "main_shift", "other_shifts", "days_without_shift", "reason"])
                for line in plan:
                    other = "; ".join(f"{c} x{n}" for c, n in sorted(line.exception_shifts.items()))
                    writer.writerow([line.employee_code, line.employee_name, LABELS[line.action], line.main_shift, other, line.days_without_shift, line.reason])
            print(f"Plan written to {args.csv}")

        if not args.apply:
            print("\nDry run: nothing written. Re-run with --apply to write.")
            return 0
        applied = apply_roster(session, company.id, args.start, plan, hcm["shifts_by_code"])
        session.commit()
        print("\nApplied:", ", ".join(f"{LABELS.get(k, k)} {n}" for k, n in sorted(applied.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
