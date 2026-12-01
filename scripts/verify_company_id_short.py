"""Red-team verify short company_id=0001 after remap."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

from sqlalchemy import func, select, text

from airfare_management.config import get_settings
from airfare_management.infrastructure.database import EmployeeRow, create_session_factory
from airfare_management.infrastructure.schema import CompanyRow


def main() -> int:
    settings = get_settings()
    sessions = create_session_factory(settings)
    out: dict = {}
    with sessions() as session:
        cos = session.scalars(select(CompanyRow).where(CompanyRow.deleted_at.is_(None))).all()
        out["companies"] = [{"id": c.id, "code": c.code, "name": c.name} for c in cos]
        out["emp_0001"] = session.scalar(
            select(func.count()).select_from(EmployeeRow).where(
                EmployeeRow.company_id == "0001",
                EmployeeRow.deleted_at.is_(None),
            )
        )
        out["emp_legacy"] = session.scalar(
            select(func.count()).select_from(EmployeeRow).where(
                EmployeeRow.company_id == "11111111-1111-1111-1111-111111111111",
            )
        )
        out["legacy_company_row"] = session.get(CompanyRow, "11111111-1111-1111-1111-111111111111") is not None

    # HTTP
    body = json.dumps(
        {"username": settings.bootstrap_admin_username, "password": settings.bootstrap_admin_password}
    ).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:3389/v1/auth/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            tok = json.loads(resp.read().decode()).get("access_token")
        h = {"Authorization": f"Bearer {tok}"}
        with urllib.request.urlopen(
            urllib.request.Request("http://127.0.0.1:3389/v1/companies", headers=h), timeout=20
        ) as resp:
            cos = json.loads(resp.read().decode())
        items = cos if isinstance(cos, list) else cos.get("items", cos)
        out["http_company_ids"] = [c.get("id") for c in items]
        with urllib.request.urlopen(
            urllib.request.Request(
                "http://127.0.0.1:3389/v1/time-tracking/health?company_id=0001", headers=h
            ),
            timeout=30,
        ) as resp:
            out["tt_health_0001"] = resp.status
        # legacy UUID should coerce to 0001 at API layer
        try:
            with urllib.request.urlopen(
                urllib.request.Request(
                    "http://127.0.0.1:3389/v1/time-tracking/health?"
                    "company_id=11111111-1111-1111-1111-111111111111",
                    headers=h,
                ),
                timeout=30,
            ) as resp:
                out["tt_health_legacy"] = resp.status
        except urllib.error.HTTPError as exc:
            out["tt_health_legacy"] = exc.code
    except Exception as exc:  # noqa: BLE001
        out["http_error"] = str(exc)

    print(json.dumps(out, indent=2, default=str))
    ok = (
        any(c["id"] == "0001" for c in out.get("companies", []))
        and out.get("emp_legacy") == 0
        and out.get("legacy_company_row") is False
        and out.get("tt_health_0001") == 200
    )
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
