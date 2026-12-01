"""Ticket CRUD — extracted from api.main."""

from datetime import UTC, datetime
from collections.abc import Callable, Generator
from decimal import Decimal
from typing import Annotated, Any, Literal
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from airfare_management.api.dependencies import Claims, has_role
from airfare_management.application.loan_terms import is_emi_basis
from airfare_management.application.sod import forbid_self_approval
from airfare_management.company_ids import enforce_company_scope, scoped_company_id
from airfare_management.config import Settings
from airfare_management.domain.models import DomainError


def create_tickets_router(
    database: Callable[[], Generator[Session, None, None]],
    authenticated: Callable[..., Any],
    authorized: Callable[..., Callable[[Claims], Claims]],
    scoped_employee_id: Callable[[Session, Claims], UUID | None],
    config: Settings,
) -> APIRouter:
    """Wire /v1/tickets* with lazy binding to main helpers."""
    import airfare_management.api.main as M

    g = M.__dict__
    TicketCreate = g["TicketCreate"]
    TicketUpdate = g["TicketUpdate"]
    TicketWhatsAppNotifyRequest = g.get("TicketWhatsAppNotifyRequest")
    StatusChange = g["StatusChange"]
    TicketRow = g["TicketRow"]
    EmployeeRow = g["EmployeeRow"]
    LoanRow = g["LoanRow"]
    _row = g["_row"]
    _ticket_display = g["_ticket_display"]
    _loan_display = g["_loan_display"]
    _attach_employees = g["_attach_employees"]
    _require_active_employee = g["_require_active_employee"]
    _active_source_loan = g["_active_source_loan"]
    _loan_has_payments = g["_loan_has_payments"]
    _soft_delete_loan = g["_soft_delete_loan"]
    _ticket_recovery_changed = g["_ticket_recovery_changed"]
    _parse_whatsapp_recipients = g["_parse_whatsapp_recipients"]
    _resolve_allocation_wa_recipients = g["_resolve_allocation_wa_recipients"]
    settle_excess_ticket = g["settle_excess_ticket"]
    ticket_drawn_amount = g["ticket_drawn_amount"]
    ExcessSettlementOption = g["ExcessSettlementOption"]
    ValidationError = g["ValidationError"]
    conditional_format = g["conditional_format"]
    get_settings = g["get_settings"]
    load_policy = g["load_policy"]
    _assert_unlocked = g["_assert_unlocked"]
    _create_loan_from_settlement = g["_create_loan_from_settlement"]
    _notify_allocation_whatsapp = g["_notify_allocation_whatsapp"]
    _ticket_edit_has_changes = g["_ticket_edit_has_changes"]
    _allocation_saved_message = g.get("_allocation_saved_message")
    _sync_ess_for_ticket = g["_sync_ess_for_ticket"]
    _assert_no_same_date_ticket = g["_assert_no_same_date_ticket"]
    _assert_ticket_date_order = g["_assert_ticket_date_order"]
    attachment_root = Path(config.attachment_root).resolve()

    router = APIRouter(tags=["tickets"])

    @router.get("/v1/tickets")
    def tickets(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        search: Annotated[str, Query(max_length=100)] = "",
        status: Literal["draft", "submitted", "approved", "rejected", "paid"] | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort_by: Literal[
            "travel_date", "ticket_cost", "entitlement", "status", "created_at", "ticket_number"
        ] = "travel_date",
        sort_order: Literal["asc", "desc"] = "desc",
        employee_id: Annotated[UUID | None, Query()] = None,
    ) -> list[dict[str, Any]]:
        query = select(TicketRow).where(TicketRow.deleted_at.is_(None))
        scope = scoped_employee_id(session, claims)
        joined_employee = False
        if scope is not None:
            query = query.where(TicketRow.employee_id == scope)
        elif employee_id is not None:
            query = query.where(TicketRow.employee_id == str(employee_id))
        else:
            company_scope = scoped_company_id(
                session, roles=claims.roles, user_id=str(claims.subject)
            )
            if company_scope is not None:
                query = query.join(EmployeeRow).where(EmployeeRow.company_id == company_scope)
                joined_employee = True
        if search:
            term = f"%{search}%"
            if not joined_employee:
                query = query.join(EmployeeRow)
            query = query.where(
                EmployeeRow.code.ilike(term)
                | EmployeeRow.full_name.ilike(term)
                | TicketRow.notes.ilike(term)
            )
        if status is not None:
            query = query.where(TicketRow.status == status)
        sort_column = {
            "travel_date": TicketRow.travel_date,
            "ticket_cost": TicketRow.ticket_cost,
            "entitlement": TicketRow.entitlement,
            "status": TicketRow.status,
            "created_at": TicketRow.created_at,
            "ticket_number": TicketRow.ticket_number,
        }[sort_by]
        ordering = sort_column.desc() if sort_order == "desc" else sort_column.asc()
        # Stable tie-break (MSSQL forbids repeating the same ORDER BY column).
        if sort_by == "ticket_number":
            order_clauses = (ordering, TicketRow.id)
        elif sort_by == "created_at":
            order_clauses = (ordering, TicketRow.ticket_number.desc(), TicketRow.id)
        else:
            order_clauses = (ordering, TicketRow.created_at.desc(), TicketRow.id)
        items = list(
            session.scalars(query.order_by(*order_clauses).limit(limit).offset(offset))
        )
        return _ticket_rows(session, items)

    @router.get("/v1/tickets/{ticket_id}")
    def ticket_detail(
        ticket_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """One ticket in the register shape, so a deep link can open it even beyond the first page."""
        item = session.get(TicketRow, str(ticket_id))
        scope = scoped_employee_id(session, claims)
        if item is None or item.deleted_at is not None or (scope is not None and str(item.employee_id) != str(scope)):
            raise DomainError("not_found", "Ticket not found.")
        return _ticket_rows(session, [item])[0]

    def _ticket_rows(session: Session, items: list[Any]) -> list[dict[str, Any]]:
        loan_by_ticket = {
            loan.source_ticket_id: loan
            for loan in session.scalars(
                select(LoanRow).where(
                    LoanRow.deleted_at.is_(None),
                    LoanRow.source_ticket_id.in_([item.id for item in items] or ["__none__"]),
                )
            )
            if loan.source_ticket_id
        }
        return _attach_employees(
            session,
            [
                {
                    **_row(
                        item,
                        "id",
                        "employee_id",
                        "travel_date",
                        "origin_code",
                        "destination_code",
                        "ticket_cost",
                        "entitlement",
                        "company_paid",
                        "excess_handling",
                        "status",
                        "notes",
                        "leave_start_date",
                        "leave_end_date",
                        "created_at",
                        "version",
                    ),
                    **_ticket_display(item),
                    **_loan_display(loan_by_ticket.get(item.id)),
                    "tenure_months": item.tenure_months,
                    "excess_cost": item.excess_cost,
                    "excess_amount": item.excess_amount,
                    # Register one-line desk: company / employee pays + funds.
                    "company_payout": getattr(item, "company_payout", None)
                    or item.company_paid,
                    "employee_payable": getattr(item, "employee_payable", None),
                    "format": conditional_format(status=item.status, amount=item.excess_amount),
                }
                for item in items
            ],
        )

    @router.post("/v1/tickets", status_code=201)
    def create_ticket(
        payload: TicketCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
    ) -> dict[str, Any]:
        if payload.origin_code.upper() == payload.destination_code.upper():
            raise DomainError("invalid_route", "Origin and destination must differ.")
        _require_active_employee(session, payload.employee_id)
        _assert_no_same_date_ticket(session, payload.employee_id, payload.travel_date)
        _assert_ticket_date_order(session, payload.employee_id, payload.travel_date)
        values = payload.model_dump(exclude={"origin_code", "destination_code"})
        values["entitlement"] = ticket_drawn_amount(
            payload.ticket_cost, payload.entitlement, payload.excess_handling
        )
        item = TicketRow(
            **values,
            origin_code=payload.origin_code.upper(),
            destination_code=payload.destination_code.upper(),
        )
        session.add(item)
        session.flush()
        return {
            **_row(
                item,
                "id",
                "employee_id",
                "travel_date",
                "origin_code",
                "destination_code",
                "ticket_cost",
                "entitlement",
                "company_paid",
                "excess_handling",
                "status",
                "leave_start_date",
                "leave_end_date",
                "version",
            ),
            **_ticket_display(item),
            "excess_amount": item.excess_amount,
        }

    @router.put("/v1/tickets/{ticket_id}")
    def update_ticket(
        ticket_id: UUID,
        payload: TicketUpdate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(TicketRow, str(ticket_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Ticket not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The ticket was modified by another user.")
        employee_for_scope = session.get(EmployeeRow, item.employee_id)
        if employee_for_scope is not None and getattr(employee_for_scope, "company_id", None):
            enforce_company_scope(
                session,
                roles=claims.roles,
                user_id=str(claims.subject),
                company_id=str(employee_for_scope.company_id),
            )
        if payload.origin_code.upper() == payload.destination_code.upper():
            raise DomainError("invalid_route", "Origin and destination must differ.")
        if payload.travel_date != item.travel_date and item.status != "rejected":
            _assert_no_same_date_ticket(
                session, item.employee_id, payload.travel_date, exclude_ticket_id=item.id
            )
            _assert_ticket_date_order(
                session,
                item.employee_id,
                payload.travel_date,
                exclude_ticket_id=item.id,
                previous_date=item.travel_date,
            )

        handling = "CONVERT_TO_LOAN" if payload.excess_handling == "LOAN" else payload.excess_handling
        linked_loan = _active_source_loan(session, item.id)
        emi_amount = payload.emi_amount
        if (
            emi_amount is None
            and linked_loan is not None
            and is_emi_basis(linked_loan)
            and payload.tenure_months in (None, linked_loan.installments)
        ):
            # Clients that only send months keep the loan's fixed EMI.
            emi_amount = linked_loan.monthly_installment
        try:
            settlement = settle_excess_ticket(
                payload.ticket_cost,
                payload.entitlement,
                ExcessSettlementOption(handling),
                payload.tenure_months or item.tenure_months,
                emi_amount,
            )
        except ValidationError as exc:
            raise DomainError(getattr(exc, "code", "invalid_settlement"), str(exc)) from exc

        drawn = ticket_drawn_amount(payload.ticket_cost, payload.entitlement, settlement.option)
        money_changed = payload.ticket_cost != item.ticket_cost or drawn != item.entitlement
        loan_aliases = {"LOAN", "CONVERT_TO_LOAN"}
        handling_same = payload.excess_handling == item.excess_handling or (
            payload.excess_handling in loan_aliases and item.excess_handling in loan_aliases
        )
        revise_recovery = _ticket_recovery_changed(
            linked_loan=linked_loan,
            settlement=settlement,
            money_changed=money_changed,
            handling_same=handling_same,
        )
        if revise_recovery and linked_loan is not None:
            if _loan_has_payments(session, linked_loan.id):
                raise DomainError(
                    "loan_has_payments",
                    "This ticket's recovery loan has posted payments. Reverse those "
                    "payments before changing amount, tenure, or excess handling.",
                )
            _soft_delete_loan(session, linked_loan)
            linked_loan = None

        approval_ref = str(payload.manager_approval or "").strip()
        employee_row = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == item.employee_id,
                EmployeeRow.deleted_at.is_(None),
            )
        )
        wa_plan = _resolve_allocation_wa_recipients(
            manager_sources=[payload.manager_whatsapp_numbers, payload.manager_whatsapp],
            employee=employee_row,
            session=session,
        )
        wa_recipients = list(wa_plan["recipients"])
        if payload.notify_whatsapp:
            settings = get_settings()
            if settings.evolution_enabled and not wa_recipients:
                raise DomainError(
                    "manager_whatsapp_required",
                    "No WhatsApp recipients resolved. Set the manager/HR/MD lists in Settings, "
                    "or ensure the employee master WhatsApp is on file.",
                )

        # SELF_PAID_FULL / COMPANY_PAID: settlement excess is 0; keep fare−pot marker.
        # Edit forms often send drawn entitlement (0) — recover prior pot from the marker.
        stored_excess = settlement.excess_cost
        if settlement.option in {
            ExcessSettlementOption.SELF_PAID_FULL,
            ExcessSettlementOption.COMPANY_PAID,
        }:
            pot = settlement.final_entitlement_amount
            prior_key = (item.excess_handling or "").upper()
            if pot <= 0 and prior_key in {"SELF_PAID_FULL", "COMPANY_PAID"}:
                prior_gap = item.excess_cost if item.excess_cost is not None else Decimal("0")
                pot = max(Decimal("0"), item.ticket_cost - prior_gap)
            elif pot <= 0 and payload.entitlement > 0:
                pot = payload.entitlement
            stored_excess = max(Decimal("0"), payload.ticket_cost - pot)
        item.travel_date = payload.travel_date
        item.origin_code = payload.origin_code.upper()
        item.destination_code = payload.destination_code.upper()
        item.ticket_cost = payload.ticket_cost
        item.entitlement = drawn
        item.company_paid = settlement.company_payout
        item.excess_handling = settlement.option.value
        item.excess_cost = stored_excess
        item.employee_payable = settlement.employee_payable
        item.company_payout = settlement.company_payout
        item.tenure_months = settlement.tenure_months
        item.leave_start_date = payload.leave_start_date
        item.leave_end_date = payload.leave_end_date
        item.notes = payload.notes
        item.version += 1

        loan = linked_loan
        loan_created = False
        if loan is None:
            policy = load_policy(session)
            loan = _create_loan_from_settlement(
                session, ticket=item, settlement=settlement, policy=policy
            )
            loan_created = loan is not None

        whatsapp_notify: dict[str, Any] | None = None
        if payload.notify_whatsapp:
            # Save & WhatsApp is an explicit re-send opt-in (Create already sends on issue).
            # Do not skip on "no field changes" — operators re-notify after QR reconnect,
            # attachment fix, or missed first send. (Silent Save keeps notify_whatsapp=false.)
            material = _ticket_edit_has_changes(item, payload, drawn=drawn) or revise_recovery
            whatsapp_notify = _notify_allocation_whatsapp(
                manager_wa=wa_recipients,
                approval_ref=approval_ref,
                ticket=item,
                employee=employee_row,
                session=session,
                attachment_root=attachment_root,
                linked_loan=loan,
                prepared_by=claims.username or "",
                purpose="update",
                include_slip=bool(getattr(payload, "wa_include_slip", True)),
                include_ticket_doc=bool(getattr(payload, "wa_include_ticket_doc", True)),
                include_leave_doc=bool(getattr(payload, "wa_include_leave_doc", True)),
                include_merged=bool(getattr(payload, "wa_include_merged", False)),
            )
            whatsapp_notify.update(
                {
                    k: wa_plan[k]
                    for k in ("managers", "employee", "include_employee", "employee_on_file")
                }
            )
            whatsapp_notify["ticket_fields_changed"] = bool(material)

        body = {
            **_row(
                item,
                "id",
                "employee_id",
                "travel_date",
                "origin_code",
                "destination_code",
                "ticket_cost",
                "entitlement",
                "company_paid",
                "excess_handling",
                "status",
                "notes",
                "leave_start_date",
                "leave_end_date",
                "version",
            ),
            **_ticket_display(item),
            **_loan_display(loan),
            "tenure_months": item.tenure_months,
            "excess_cost": item.excess_cost,
            "excess_amount": item.excess_amount,
            "loan_revised": bool(revise_recovery and loan_created),
            "loan_created": bool(loan_created and not revise_recovery),
        }
        if whatsapp_notify is not None:
            body["whatsapp"] = whatsapp_notify
        return body

    @router.patch("/v1/tickets/{ticket_id}/status")
    def change_ticket_status(
        ticket_id: str,
        payload: StatusChange,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(TicketRow, ticket_id)
        if item is None or item.deleted_at is not None:
            raise HTTPException(404, "Ticket not found.")
        transitions = {
            "draft": {"submitted"},
            "submitted": {"approved", "rejected"},
            # Waiting for payment: Mark paid, or Reject (before payment posts).
            "approved": {"paid", "rejected"},
            "rejected": {"draft"},
            "paid": set(),
        }
        if payload.status not in transitions.get(item.status, set()):
            raise DomainError(
                "invalid_transition", f"Cannot change {item.status} to {payload.status}."
            )
        if payload.status in {"approved", "rejected", "paid"}:
            forbid_self_approval(
                session,
                actor_user_id=claims.subject,
                subject_employee_id=item.employee_id,
                action=payload.status,
            )
        # Finance may only Mark paid (approved → paid). Use has_role so canonical
        # tokens (FINANCE_MANAGER / HR_MANAGER / SYSTEM_ADMIN) resolve via ROLE_ALIASES.
        if not has_role(claims, ("admin", "hr", "manager")):
            if not (item.status == "approved" and payload.status == "paid"):
                raise DomainError(
                    "forbidden_transition",
                    "Finance may only mark approved tickets as paid.",
                )
        if item.status == "rejected":
            _assert_no_same_date_ticket(
                session, item.employee_id, item.travel_date, exclude_ticket_id=item.id
            )
            _assert_ticket_date_order(
                session, item.employee_id, item.travel_date, exclude_ticket_id=item.id
            )
        # Atomic compare-and-swap before financial side effects (loan / GL).
        table = TicketRow.__table__
        claimed = session.execute(
            update(table)
            .where(table.c.id == item.id, table.c.version == if_match)
            .values(version=if_match + 1)
        )
        if claimed.rowcount != 1:
            raise DomainError(
                "stale_version", "The ticket was modified by another user."
            )
        set_committed_value(item, "version", if_match + 1)
        reject_reason = " ".join((payload.reason or "").split()).strip()
        if payload.status == "rejected" and reject_reason:
            stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
            note = f"Rejected {stamp}: {reject_reason}"
            existing = (item.notes or "").strip()
            item.notes = f"{existing}\n{note}".strip() if existing else note
        # Reject before payment: drop staged recovery loan (no posted EMIs) + reverse GL + free ESS.
        if payload.status == "rejected":
            staged = _active_source_loan(session, item.id)
            if staged is not None:
                if _loan_has_payments(session, staged.id):
                    raise DomainError(
                        "loan_has_payments",
                        "This ticket's recovery loan has posted payments. Reverse those "
                        "payments before rejecting the ticket.",
                    )
                _soft_delete_loan(session, staged)
            from airfare_management.infrastructure import finance_ledger as finance_gl

            employee_row = session.scalar(
                select(EmployeeRow).where(
                    EmployeeRow.id == item.employee_id,
                    EmployeeRow.deleted_at.is_(None),
                )
            )
            if employee_row is not None:
                finance_gl.safe_post(
                    session,
                    finance_gl.post_ticket_issue_reversal,
                    company_id=employee_row.company_id,
                    employee_id=item.employee_id,
                    ticket_id=item.id,
                    entry_date=item.travel_date,
                    company_payout=item.company_payout or item.company_paid,
                    loan_principal=(
                        (item.excess_cost or item.employee_payable)
                        if (item.excess_handling or "").upper() in {"CONVERT_TO_LOAN", "LOAN"}
                        else None
                    ),
                    employee_payable=item.employee_payable or 0,
                    ticket_cost=item.ticket_cost,
                    excess_handling=item.excess_handling,
                    entitlement_drawn=item.entitlement,
                    actor=claims.username or "system",
                )
            _sync_ess_for_ticket(session, item.id, released=True)
        item.status = payload.status
        if payload.status == "paid":
            _sync_ess_for_ticket(session, item.id, paid=True)
        loan = _active_source_loan(session, item.id)
        if (
            payload.status in {"approved", "paid"}
            and item.excess_handling in {"CONVERT_TO_LOAN", "LOAN"}
            and loan is None
        ):
            tenure = item.tenure_months or 12
            try:
                settlement = settle_excess_ticket(
                    item.ticket_cost,
                    item.entitlement,
                    ExcessSettlementOption.CONVERT_TO_LOAN,
                    tenure,
                )
            except ValidationError as exc:
                raise DomainError(getattr(exc, "code", "invalid_settlement"), str(exc)) from exc
            policy = load_policy(session)
            loan = _create_loan_from_settlement(
                session, ticket=item, settlement=settlement, policy=policy
            )
            if settlement.tenure_months and item.tenure_months is None:
                item.tenure_months = settlement.tenure_months
            if settlement.excess_cost is not None:
                item.excess_cost = settlement.excess_cost
        return {
            **_row(item, "id", "status", "version"),
            **_loan_display(loan),
        }

    @router.delete("/v1/tickets/{ticket_id}", status_code=204)
    def delete_ticket(
        ticket_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = session.get(TicketRow, str(ticket_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Ticket not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The ticket was modified by another user.")
        linked_loan = _active_source_loan(session, item.id)
        if linked_loan is not None:
            if _loan_has_payments(session, linked_loan.id):
                raise DomainError(
                    "loan_has_payments",
                    "This ticket's recovery loan has posted payments. Reverse those "
                    "payments before deleting the ticket.",
                )
            _soft_delete_loan(session, linked_loan)
        _assert_unlocked(session, item.created_at, "Tickets")
        item.deleted_at = datetime.now(UTC)
        item.version += 1
        _sync_ess_for_ticket(session, item.id, released=True)
        return Response(status_code=204)


    @router.post("/v1/tickets/{ticket_id}/whatsapp-notify")
    def ticket_whatsapp_notify(
        ticket_id: UUID,
        payload: TicketWhatsAppNotifyRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
    ) -> dict[str, Any]:
        """Send WA text + A4 PDF for an existing ticket after optional uploads."""
        item = session.get(TicketRow, str(ticket_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Ticket not found.")
        employee = session.get(EmployeeRow, item.employee_id)
        # Same tenant gate as allocation print PDF — block cross-company WA by UUID.
        if employee is not None and getattr(employee, "company_id", None):
            enforce_company_scope(
                session,
                roles=claims.roles,
                user_id=str(claims.subject),
                company_id=str(employee.company_id),
            )
        wa_plan = _resolve_allocation_wa_recipients(
            manager_sources=[payload.manager_whatsapp_numbers, payload.manager_whatsapp],
            employee=employee,
            session=session,
            include_employee=payload.include_employee,
        )
        if not wa_plan["recipients"]:
            raise DomainError(
                "manager_whatsapp_required",
                "No WhatsApp recipients resolved. Set the manager/HR/MD lists in Settings, "
                "or ensure the employee master WhatsApp is on file.",
            )
        loan = _active_source_loan(session, item.id)
        settings = get_settings()
        result = _notify_allocation_whatsapp(
            manager_wa=wa_plan["recipients"],
            approval_ref=str(payload.manager_approval or "").strip(),
            ticket=item,
            employee=employee,
            session=session,
            attachment_root=Path(settings.attachment_root).resolve(),
            linked_loan=loan,
            prepared_by=claims.username or "",
            purpose=payload.purpose,
            trip_type=payload.trip_type,
            include_slip=bool(getattr(payload, "wa_include_slip", True)),
            include_ticket_doc=bool(getattr(payload, "wa_include_ticket_doc", True)),
            include_leave_doc=bool(getattr(payload, "wa_include_leave_doc", True)),
            include_merged=bool(getattr(payload, "wa_include_merged", False)),
        )
        result.update(
            {
                k: wa_plan[k]
                for k in ("managers", "employee", "include_employee", "employee_on_file")
            }
        )
        return {"ticket_id": str(item.id), "whatsapp": result}

    return router
