"""Smart Payroll Control Center API — /v1/payroll/*."""

# NOTE: do not enable from __future__ import annotations here.
# Depends(database)/Depends(view) must evaluate against create_payroll_router locals
# (same pattern as hrms.py). Future annotations would turn them into forward refs
# that resolve in module globals and break DI (session/claims become query params).

from collections.abc import Callable, Generator
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.application.payroll_attendance_input import build_attendance_input
from airfare_management.application import payroll_service as svc
from airfare_management.company_ids import CompanyId, enforce_company_scope
from airfare_management.domain.models import DomainError

EDIT_ROLES = ("admin", "hr", "SYSTEM_ADMIN", "HR_MANAGER")
VIEW_ROLES = ("admin", "hr", "manager", "SYSTEM_ADMIN", "HR_MANAGER")


class DraftRunIn(BaseModel):
    company_id: str
    period_id: str
    force: bool = False


class PeriodIn(BaseModel):
    company_id: str
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    country_code: str = "BH"


def create_payroll_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
) -> APIRouter:
    router = APIRouter(prefix="/v1/payroll", tags=["payroll"])
    view = authorized(*VIEW_ROLES)
    edit = authorized(*EDIT_ROLES)

    def _gate(session: Session, claims: Claims, company_id: str | CompanyId) -> str:
        return enforce_company_scope(
            session,
            roles=claims.roles,
            user_id=str(claims.subject),
            company_id=str(company_id),
        )

    @router.get("/control-center")
    def control_center(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view)],
        company_id: CompanyId,
        year: int | None = None,
        month: int | None = None,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        return svc.control_center(session, company_id=cid, year=year, month=month)

    @router.get("/attendance-input")
    def attendance_input(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view)],
        company_id: CompanyId,
        date_from: date = Query(...),
        date_to: date = Query(...),
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        return build_attendance_input(
            session, company_id=cid, date_from=date_from, date_to=date_to
        )

    @router.post("/periods", status_code=201)
    def create_period(
        payload: PeriodIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate(session, claims, payload.company_id)
        period = svc.ensure_period(
            session,
            company_id=cid,
            year=payload.year,
            month=payload.month,
            country_code=payload.country_code,
        )
        return {
            "id": period.id,
            "period_code": period.period_code,
            "date_from": period.date_from.isoformat(),
            "date_to": period.date_to.isoformat(),
            "status": period.status,
            "country_code": period.country_code,
        }

    @router.get("/periods")
    def periods(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        rows = svc.list_periods(session, company_id=cid)
        return {"count": len(rows), "rows": rows}

    @router.post("/runs/draft", status_code=201)
    def draft_run(
        payload: DraftRunIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate(session, claims, payload.company_id)
        actor = str(claims.subject)
        return svc.create_draft_run(
            session,
            company_id=cid,
            period_id=payload.period_id,
            actor=actor,
            force=payload.force,
        )

    @router.get("/runs")
    def runs(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view)],
        company_id: CompanyId,
        period_id: str | None = None,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        rows = svc.list_runs(session, company_id=cid, period_id=period_id)
        return {"count": len(rows), "rows": rows}

    @router.get("/runs/{run_id}")
    def run_detail(
        run_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(view)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        return svc.get_run_detail(session, company_id=cid, run_id=run_id)

    @router.post("/runs/{run_id}/approve")
    def approve(
        run_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        return svc.approve_run(
            session, company_id=cid, run_id=run_id, actor=str(claims.subject)
        )

    @router.post("/runs/{run_id}/post")
    def post(
        run_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        return svc.post_run(session, company_id=cid, run_id=run_id)

    @router.get("/runs/{run_id}/bank-file")
    def bank_file(
        run_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
        company_id: CompanyId,
        format: Literal["json", "csv"] = "json",
    ) -> Any:
        cid = _gate(session, claims, company_id)
        rows = svc.bank_file_rows(session, company_id=cid, run_id=run_id)
        if format == "json":
            return {"count": len(rows), "rows": rows}
        import csv
        import io

        buf = io.StringIO()
        writer = csv.DictWriter(
            buf, fieldnames=["employee_code", "employee_name", "iban", "amount", "currency"]
        )
        writer.writeheader()
        writer.writerows(rows)
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="bank-{run_id[:8]}.csv"'},
        )

    @router.get("/runs/{run_id}/sio-export")
    def sio_export(
        run_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        rows = svc.sio_export_rows(session, company_id=cid, run_id=run_id)
        return {"count": len(rows), "rows": rows}

    @router.post("/seed-structure")
    def seed_structure(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
        company_id: CompanyId,
        country_code: str = "BH",
    ) -> dict[str, Any]:
        cid = _gate(session, claims, company_id)
        sid = svc.ensure_default_structure(
            session, company_id=cid, country_code=country_code
        )
        return {"structure_id": sid, "code": "MONTHLY"}

    return router
