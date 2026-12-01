"""Add employees that exist in Focus but not yet in HCM (new joiners), with their master fields.

Dry run by default; pass --apply to write. Focus is only read (SELECT). Only codes that HCM does
not have at all (in any state) are created; existing employees are never changed. Salary, bank and
Focus login fields are not copied. Run import_focus_roster.py afterwards to give them shifts.

    .venv\\Scripts\\python.exe scripts\\import_focus_employees.py --codes 0113,0117
    .venv\\Scripts\\python.exe scripts\\import_focus_employees.py --codes 0113,0117 --apply
"""

from __future__ import annotations

import argparse
import re
from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import bindparam, create_engine, select, text
from sqlalchemy.orm import Session

from airfare_management.api.main import EmployeeCreate
from airfare_management.application.focus_roster_import import from_focus_day
from airfare_management.config import get_settings
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import CompanyRow

FOCUS_EMPLOYEE_SQL = """
SELECT LTRIM(RTRIM(e.sCode)) AS code, LTRIM(RTRIM(e.sName)) AS full_name, u.dDateofJoining AS join_day,
       LTRIM(RTRIM(dep.sName)) AS department, LTRIM(RTRIM(pg.sName)) AS pay_group,
       LTRIM(RTRIM(des.sName)) AS designation, LTRIM(RTRIM(nat.sName)) AS nationality,
       LTRIM(RTRIM(sub.sName)) AS sub_section, LTRIM(RTRIM(mgr.sName)) AS reporting_to,
       p.iGender AS gender, p.dDateofBirth AS birth_day, LTRIM(RTRIM(p.sPassportNumber)) AS passport_no,
       p.dPassportExpiryDt AS passport_expiry_day, LTRIM(RTRIM(u.NationalIdentifierBahrainID)) AS cpr_no
FROM [{database}].dbo.mPay_Employee e
JOIN [{database}].dbo.muPay_Employee u ON u.iMasterId = e.iMasterId
LEFT JOIN [{database}].dbo.muPay_Employee_PersonalInformation p ON p.iMasterId = e.iMasterId
LEFT JOIN [{database}].dbo.mPay_EmployeeDepartment dep ON dep.iMasterId = u.EmpDepartment
LEFT JOIN [{database}].dbo.cPay_PayGroup pg ON pg.iPayGroupId = u.iPayGroup
LEFT JOIN [{database}].dbo.mPay_Designation des ON des.iMasterId = u.iDesignation
LEFT JOIN [{database}].dbo.mPay_Nationality nat ON nat.iMasterId = p.iNationality
LEFT JOIN [{database}].dbo.mCore_subsection sub ON sub.iMasterId = u.SubSection
LEFT JOIN [{database}].dbo.mPay_Employee mgr ON mgr.iMasterId = u.iReportingTo
WHERE e.iStatus = 0 AND e.iMasterId > 0 AND LTRIM(RTRIM(e.sCode)) IN :codes
"""
GENDERS = {1: "Male", 2: "Female"}


def _day(value: int | None) -> date | None:
    if not value or value <= 0:
        return None
    try:
        return from_focus_day(int(value))
    except ValueError:
        return None


def to_payload(row: object, company_id: str) -> EmployeeCreate:
    join_date = _day(row.join_day)
    if join_date is None:
        raise ValueError("no date of joining in Focus")
    return EmployeeCreate(
        code=row.code,
        full_name=row.full_name,
        company_id=company_id,
        join_date=join_date,
        department=row.department or "",
        pay_group=row.pay_group or "",
        designation=row.designation or "",
        nationality=(row.nationality or "").upper(),
        sub_section=row.sub_section or "",
        reporting_officer_id=row.reporting_to or None,
        gender=GENDERS.get(row.gender or 0, ""),
        date_of_birth=_day(row.birth_day),
        passport_no=row.passport_no or "",
        passport_expiry=_day(row.passport_expiry_day),
        cpr_no=row.cpr_no or "",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--codes", required=True, help="comma-separated employee codes to add")
    parser.add_argument("--focus-db", default="Focus8030")
    parser.add_argument("--company", default="0001")
    parser.add_argument("--apply", action="store_true", help="write the employees (default is a dry run)")
    args = parser.parse_args()
    if not re.fullmatch(r"Focus[0-9A-Za-z]{1,12}", args.focus_db):
        parser.error("--focus-db must look like Focus8030")
    codes = sorted({c.strip() for c in args.codes.split(",") if c.strip()})

    engine = create_engine(get_settings().database_url)
    with engine.connect() as focus:
        sql = text(FOCUS_EMPLOYEE_SQL.format(database=args.focus_db)).bindparams(bindparam("codes", expanding=True))
        rows = focus.execute(sql, {"codes": codes}).all()
    by_code: dict[str, list[object]] = {}
    for row in rows:
        by_code.setdefault(row.code, []).append(row)

    with Session(engine) as session:
        company = session.get(CompanyRow, args.company)
        if company is None or company.deleted_at is not None:
            print(f"HCM company {args.company} not found.")
            return 1
        existing = set(session.scalars(select(EmployeeRow.code).where(EmployeeRow.code.in_(codes))))
        to_add: list[EmployeeCreate] = []
        for code in codes:
            found = by_code.get(code, [])
            if code in existing:
                print(f"  skip    {code}  already in HCM")
            elif len(found) != 1:
                print(f"  skip    {code}  {'not a live Focus employee' if not found else 'code used twice in Focus'}")
            else:
                try:
                    payload = to_payload(found[0], company.id)
                except ValueError as exc:
                    print(f"  skip    {code}  {exc}")
                    continue
                to_add.append(payload)
                print(
                    f"  add     {code}  {payload.full_name[:32]:<32} joined {payload.join_date}  {payload.department} / "
                    f"{payload.sub_section} / {payload.designation}  reports to {payload.reporting_officer_id or '-'}"
                )
        if not args.apply:
            print(f"Dry run: {len(to_add)} employees would be added. Re-run with --apply to write.")
            return 0
        now = datetime.now(UTC)
        for payload in to_add:
            fields = payload.model_dump()
            fields["company_id"] = str(fields["company_id"])
            session.add(EmployeeRow(id=uuid4(), active=True, version=1, created_at=now, updated_at=now, **fields))
        session.commit()
        print(f"Added {len(to_add)} employees.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
