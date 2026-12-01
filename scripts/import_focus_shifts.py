"""Copy the active Focus shifts (tPay_Shift, bIsActive = 1) into the Time Tracking shift master.

With --include-in-use, shifts flagged inactive in Focus that live employees are still rostered on
(today and the next LOOKAHEAD days) are imported too, so the roster import can use them.

Dry run by default; pass --apply to write. Focus is only read (SELECT). Re-running is safe: shifts
are keyed by code FS<Focus id>, existing ones are left alone unless --update-existing is given.

    .venv\\Scripts\\python.exe scripts\\import_focus_shifts.py
    .venv\\Scripts\\python.exe scripts\\import_focus_shifts.py --apply
"""

from __future__ import annotations

import argparse
import re
from datetime import date, timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from airfare_management.application.focus_roster_import import FOCUS_ROSTER_SQL, LOOKAHEAD_DAYS, focus_day, load_hcm_side
from airfare_management.application.focus_shift_import import (
    FOCUS_SHIFT_SQL,
    FocusShift,
    apply_plan,
    existing_shifts,
    plan_import,
)
from airfare_management.config import get_settings
from airfare_management.infrastructure.schema import CompanyRow


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--focus-db", default="Focus8030", help="Focus company database (default Focus8030)")
    parser.add_argument("--include-in-use", action="store_true", help="also import inactive Focus shifts that live employees are rostered on")
    parser.add_argument("--company", default="0001", help="HCM company id (default 0001)")
    parser.add_argument("--apply", action="store_true", help="write the changes (default is a dry run)")
    parser.add_argument("--update-existing", action="store_true", help="also update or deactivate FS shifts imported earlier")
    args = parser.parse_args()
    if not re.fullmatch(r"Focus[0-9A-Za-z]{1,12}", args.focus_db):
        parser.error("--focus-db must look like Focus8080")

    engine = create_engine(get_settings().database_url)
    with engine.connect() as focus:
        focus_company = focus.execute(text(f"SELECT TOP 1 sCompanyName FROM [{args.focus_db}].dbo.mCore_Company")).scalar() or ""
        focus_shifts = [FocusShift.from_row(r) for r in focus.execute(text(FOCUS_SHIFT_SQL.format(database=args.focus_db)))]
        rostered: list[tuple[str, int]] = []
        if args.include_in_use:
            today = date.today()
            params = {"first_day": focus_day(today), "last_day": focus_day(today + timedelta(days=LOOKAHEAD_DAYS))}
            sql = text(FOCUS_ROSTER_SQL.format(database=args.focus_db))
            rostered = [(r.employee_code, int(r.focus_shift_id)) for r in focus.execute(sql, params)]

    with Session(engine) as session:
        company = session.get(CompanyRow, args.company)
        if company is None or company.deleted_at is not None:
            print(f"HCM company {args.company} not found.")
            return 1
        if _norm(company.name) not in _norm(focus_company):
            print(f"Company mismatch: HCM '{company.name}' vs {args.focus_db} '{focus_company}'. Nothing written.")
            return 1

        active_codes = {emp.code for emp in load_hcm_side(session, company.id)["employees"]}
        in_use = frozenset(shift_id for code, shift_id in rostered if code in active_codes)
        plan = plan_import(
            focus_shifts, existing_shifts(session, company.id), update_existing=args.update_existing, in_use=in_use
        )
        print(f"{args.focus_db} '{focus_company}' -> HCM {company.id} '{company.name}': {len(focus_shifts)} Focus shifts")
        for item in plan:
            if item.action == "skip_inactive":
                continue
            v = item.values
            if v:
                ot = (
                    f"OT {v['ot_min_minutes']}-{v['ot_max_minutes']}m after {v['ot_after_minutes']}m"
                    if v["ot_enabled"]
                    else "no OT"
                )
                detail = (
                    f"{v['start_time']}-{v['end_time']} grace {v['grace_minutes']}m full-day {v['half_day_minutes']}m "
                    f"{v['shift_type']} off {v['weekly_off_days']} {ot}  {v['name']}"
                )
            else:
                detail = ""
            print(f"  {item.action:<11} {item.code}  {detail}  {item.reason}".rstrip())
            for key, (old, new) in item.changes.items():
                print(f"              {key}: {old!r} -> {new!r}")
        skipped = sum(1 for item in plan if item.action == "skip_inactive")
        print(f"  skipped {skipped} shifts that are not active in Focus")

        if not args.apply:
            print("Dry run: nothing written. Re-run with --apply to write.")
            return 0
        counts = apply_plan(session, company.id, plan)
        session.commit()
        print("Applied:", ", ".join(f"{k} {n}" for k, n in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
