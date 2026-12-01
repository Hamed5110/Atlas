"""Local AI / SAA / support routes — extracted from api.main composition root."""

from collections.abc import Callable, Generator
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import LoanRow, TicketRow


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpenseAnomalyRequest(ApiModel):
    claim_amount: Decimal = Field(gt=0)
    pay_group: str = Field(default="", max_length=100)


class EmiRiskRequest(ApiModel):
    principal: Decimal = Field(gt=0)
    tenure_months: int = Field(gt=0, le=600)
    employee_id: UUID | None = None
    entitlement: Decimal | None = Field(default=None, ge=0)


class AgentChatRequest(ApiModel):
    message: str = Field(min_length=1, max_length=2000)
    apply_fix: str | None = Field(default=None, max_length=80)
    auto_repair_mode: bool = False
    apply_token: str | None = Field(default=None, max_length=64)
    confirm: str | None = Field(default=None, max_length=20)


class AgentRepairApplyRequest(ApiModel):
    apply_token: str = Field(min_length=8, max_length=64)
    confirm: Literal["APPLY"]
    auto_repair_mode: bool = True


class SaaSilentFixRequest(ApiModel):
    codes: list[str] = Field(default_factory=lambda: ["update_statistics"])
    confirm: Literal["SILENT_APPLY"] = "SILENT_APPLY"


def create_ai_router(
    database: Callable[[], Generator[Session, None, None]],
    authenticated: Callable[..., Any],
    authorized: Callable[..., Callable[[Claims], Claims]],
    require_active_employee: Callable[[Session, UUID], EmployeeRow],
) -> APIRouter:
    """Wire /v1/ai/* endpoints using app-scoped auth and DB dependencies."""
    router = APIRouter(tags=["ai"])

    @router.post("/v1/ai/expense-anomaly")
    def ai_expense_anomaly(
        payload: ExpenseAnomalyRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.travel_intelligence import detect_expense_anomaly

        peers_query = select(TicketRow.ticket_cost).where(TicketRow.deleted_at.is_(None))
        if payload.pay_group:
            peer_employees = select(EmployeeRow.id).where(
                EmployeeRow.pay_group == payload.pay_group,
                EmployeeRow.deleted_at.is_(None),
            )
            peers_query = peers_query.where(TicketRow.employee_id.in_(peer_employees))
        peers = list(session.scalars(peers_query.limit(500)))
        return detect_expense_anomaly(payload.claim_amount, peers).as_dict()

    @router.post("/v1/ai/emi-risk")
    def ai_emi_risk(
        payload: EmiRiskRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.travel_intelligence import score_emi_default_risk

        outstanding = Decimal("0")
        prior_defaults = 0
        entitlement = payload.entitlement
        if payload.employee_id is not None:
            outstanding = session.scalar(
                select(func.coalesce(func.sum(LoanRow.outstanding), 0)).where(
                    LoanRow.employee_id == payload.employee_id,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.status.in_(["active", "deferred"]),
                )
            ) or Decimal("0")
            prior_defaults = int(
                session.scalar(
                    select(func.count())
                    .select_from(LoanRow)
                    .where(
                        LoanRow.employee_id == payload.employee_id,
                        LoanRow.deleted_at.is_(None),
                        LoanRow.status == "deferred",
                        LoanRow.deferred_until < date.today(),
                    )
                )
                or 0
            )
            employee = session.get(EmployeeRow, payload.employee_id)
            if employee is not None and entitlement is None:
                entitlement = employee.max_entitlement_cap_rate or employee.custom_airfare_rate
        return score_emi_default_risk(
            principal=payload.principal,
            tenure_months=payload.tenure_months,
            outstanding_loans=outstanding,
            prior_defaults=prior_defaults,
            entitlement=entitlement,
        ).as_dict()

    @router.post("/v1/ai/anomalies")
    def ai_anomalies(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.anomaly_detector import score_ticket_anomalies

        rows = [
            {
                "ticket_cost": str(t.ticket_cost),
                "entitlement": str(t.entitlement if t.entitlement is not None else "0"),
                "employee_id": str(t.employee_id),
            }
            for t in session.scalars(select(TicketRow).where(TicketRow.deleted_at.is_(None)).limit(500))
        ]
        try:
            flagged = score_ticket_anomalies(rows)
        except Exception as exc:  # noqa: BLE001
            return {
                "count": 0,
                "items": [],
                "ok": False,
                "error": "anomaly_scan_failed",
                "detail": str(exc)[:400],
            }
        return {"count": len(flagged), "items": flagged, "ok": True}

    @router.post("/v1/ai/loans/{loan_id}/risk-score")
    def ai_loan_risk_score(
        loan_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.risk_engine import loan_risk_score

        loan = session.get(LoanRow, str(loan_id))
        if loan is None or loan.deleted_at is not None:
            raise DomainError("not_found", "Loan not found.")
        outstanding = session.scalar(
            select(func.coalesce(func.sum(LoanRow.outstanding), 0)).where(
                LoanRow.employee_id == loan.employee_id,
                LoanRow.deleted_at.is_(None),
                LoanRow.status.in_(("active", "deferred")),
            )
        ) or Decimal("0")
        prior = int(
            session.scalar(
                select(func.count())
                .select_from(LoanRow)
                .where(
                    LoanRow.employee_id == loan.employee_id,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.status == "deferred",
                    LoanRow.deferred_until < date.today(),
                )
            )
            or 0
        )
        return loan_risk_score(
            principal=loan.outstanding,
            tenure_months=loan.installments,
            outstanding_loans=outstanding,
            prior_defaults=prior,
        )

    @router.get("/v1/ai/forecasts/budget")
    def ai_budget_forecast(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.forecaster import forecast_monthly_spend

        history = session.scalars(
            select(TicketRow.ticket_cost)
            .where(TicketRow.deleted_at.is_(None))
            .order_by(TicketRow.travel_date.desc())
            .limit(24)
        )
        return forecast_monthly_spend(list(history))

    @router.post("/v1/ai/ess-sentiment")
    def ai_ess_sentiment(
        payload: dict[str, str],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.sentiment import analyze_sentiment

        return analyze_sentiment(str(payload.get("text") or ""))

    @router.get("/v1/ai/employees/{employee_id}/rate-recommendation")
    def ai_rate_recommendation(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.recommender import recommend_rate

        employee = require_active_employee(session, employee_id)
        tenure_years = max(0, date.today().year - employee.join_date.year)
        costs = session.scalars(
            select(TicketRow.ticket_cost).where(
                TicketRow.employee_id == employee_id, TicketRow.deleted_at.is_(None)
            )
        )
        return recommend_rate(
            tenure_years=tenure_years,
            pay_group=employee.pay_group,
            repair_center=employee.repair_center,
            historical_ticket_costs=list(costs),
        )

    @router.get("/v1/ai/support/diagnose")
    def ai_support_diagnose(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.application import support

        return support.run_diagnostics(session, actor=claims.username)

    @router.post("/v1/ai/support/remediate")
    def ai_support_remediate(
        payload: dict[str, str],
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        from airfare_management.application import support

        check_code = str(payload.get("check_code") or "").strip()
        if not check_code:
            raise HTTPException(status_code=422, detail="check_code is required")
        try:
            return support.apply_remediation(session, check_code, actor=claims.username)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/v1/ai/support/feedback")
    def ai_support_feedback(
        payload: dict[str, Any],
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.application import support

        check_code = str(payload.get("check_code") or "").strip()
        if not check_code:
            raise HTTPException(status_code=422, detail="check_code is required")
        return support.record_feedback(
            session,
            check_code=check_code,
            worked=bool(payload.get("worked")),
            notes=str(payload.get("notes") or ""),
            actor=claims.username,
        )

    @router.get("/v1/ai/support/learning")
    def ai_support_learning(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.application import support

        return support.learning_stats(session)

    @router.post("/v1/ai/support/train")
    def ai_support_train(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.knowledge_brain import brain_stats
        from airfare_management.ai_agent.local_llm import llm_status
        from airfare_management.ai_agent.product_knowledge import (
            KNOWLEDGE_VERSION,
            ensure_product_knowledge_learned,
        )
        from airfare_management.application import support
        from airfare_management.config import get_settings

        from airfare_management.application.help_knowledge import sync_help_library

        settings = get_settings()
        touched = ensure_product_knowledge_learned(session, actor=claims.username)
        help_sync = sync_help_library(
            session, doc_paths=settings.ai_help_doc_paths, exclude=settings.ai_help_exclude
        )
        session.commit()
        return {
            "trained": True,
            "knowledge_version": KNOWLEDGE_VERSION,
            "product_knowledge_upserts": touched,
            "help_sync": help_sync,
            "learning": support.learning_stats(session),
            "brain": brain_stats(session),
            "llm": llm_status(
                ollama_enabled=settings.ai_ollama_enabled,
                ollama_base_url=settings.ai_ollama_base_url,
                ollama_model=settings.ai_ollama_model,
                deepseek_api_key=settings.ai_deepseek_api_key or None,
                deepseek_base_url=settings.ai_deepseek_base_url,
                deepseek_model=settings.ai_deepseek_model,
                provider=settings.ai_llm_provider,
                openai_compat_enabled=settings.ai_openai_compat_enabled,
                openai_compat_base_url=settings.ai_openai_compat_base_url,
                openai_compat_model=settings.ai_openai_compat_model,
                openai_compat_api_key=settings.ai_openai_compat_api_key,
            ),
        }

    @router.get("/v1/ai/knowledge/help")
    def ai_help_library(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.application.help_knowledge import help_sources, help_stats

        return {**help_stats(session), "sources": help_sources(session)}

    @router.post("/v1/ai/knowledge/sync")
    def ai_help_library_sync(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        from airfare_management.application.help_knowledge import help_stats, sync_help_library
        from airfare_management.config import get_settings

        settings = get_settings()
        result = sync_help_library(
            session, doc_paths=settings.ai_help_doc_paths, exclude=settings.ai_help_exclude
        )
        session.commit()
        return {**result, **help_stats(session)}

    @router.get("/v1/ai/llm/status")
    def ai_llm_status(
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance", "auditor"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.local_llm import llm_status
        from airfare_management.config import get_settings

        settings = get_settings()
        return llm_status(
            ollama_enabled=settings.ai_ollama_enabled,
            ollama_base_url=settings.ai_ollama_base_url,
            ollama_model=settings.ai_ollama_model,
            deepseek_api_key=settings.ai_deepseek_api_key or None,
            deepseek_base_url=settings.ai_deepseek_base_url,
            deepseek_model=settings.ai_deepseek_model,
            provider=settings.ai_llm_provider,
            openai_compat_enabled=settings.ai_openai_compat_enabled,
            openai_compat_base_url=settings.ai_openai_compat_base_url,
            openai_compat_model=settings.ai_openai_compat_model,
            openai_compat_api_key=settings.ai_openai_compat_api_key,
        )

    @router.post("/v1/ai/agent/chat")
    def ai_agent_chat(
        payload: AgentChatRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.smart_agent import run_agent

        try:
            result = run_agent(
                session,
                message=payload.message,
                apply_fix=payload.apply_fix,
                auto_repair_mode=payload.auto_repair_mode,
                apply_token=payload.apply_token,
                confirm=payload.confirm,
                actor=claims.username,
            )
            return result.model_dump(mode="json")
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            return {
                "intent": "error",
                "outcome": "error",
                "reply": (
                    "### Think\n- Agent hit an unexpected server error.\n"
                    "### Logic\n- TRUE MODE: fail closed without crashing the UI.\n"
                    f"### Answer\nAgent error: {str(exc)[:300]}\n"
                    "### Next\n- Retry, or ask a narrower question (e.g. Teach me finance ledger export)."
                ),
                "confidence_score": 0.2,
                "tools_used": ["error_guard"],
                "sql": [],
                "sql_preview": [],
                "findings": [],
                "schema_version": "hcm-airfare-v3",
                "error": str(exc)[:400],
            }

    @router.post("/v1/ai/agent/repair/apply")
    def ai_agent_repair_apply(
        payload: AgentRepairApplyRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.smart_agent import apply_repair_token

        if not payload.auto_repair_mode:
            raise DomainError("auto_repair_off", "Auto-Repair Mode must be enabled.")
        try:
            return apply_repair_token(
                session,
                apply_token=payload.apply_token,
                confirm=payload.confirm,
                actor=claims.username,
            )
        except ValueError as exc:
            raise DomainError("repair_rejected", str(exc)) from exc

    @router.get("/v1/ai/agent/schema")
    def ai_agent_schema(
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance", "auditor"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.schema_dictionary import as_public_dict

        return as_public_dict()

    @router.post("/v1/ai/saa/baseline")
    def ai_saa_baseline(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.smart_system_agent import run_baseline

        return run_baseline(session, actor=claims.username).model_dump(mode="json")

    @router.post("/v1/ai/saa/silent-fixes")
    def ai_saa_silent_fixes(
        payload: SaaSilentFixRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        from airfare_management.ai_agent.smart_system_agent import apply_silent_fixes

        if payload.confirm != "SILENT_APPLY":
            raise DomainError("saa_confirm_required", "confirm must be SILENT_APPLY")
        return apply_silent_fixes(session, codes=payload.codes, actor=claims.username)

    return router
