"""Correct or remove a posted EMI (loan recovery) payment.

A paid EMI is never edited in place without trace: the loan balance and status are
recomputed, the finance ledger gets a reversing journal (plus a fresh recovery journal
for an edit), and an explicit audit row keeps the old values and the reason.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.domain.models import DomainError
from airfare_management.domain.services import quantize_money
from airfare_management.infrastructure import finance_ledger as finance_gl
from airfare_management.infrastructure.database import (
    AuditRow,
    EmployeeRow,
    actor_context,
    correlation_context,
    ip_context,
    session_context,
)
from airfare_management.infrastructure.schema import LoanPaymentRow, LoanRow, UserRow

EDITABLE_LOAN_STATUSES = ("active", "deferred", "settled")
CHANGE_ACTIONS = ("emi_edit", "emi_delete")


def _refuse_opening(payment: LoanPaymentRow) -> None:
    """The brought-forward receipt is the loan's opening figure, not a cash EMI."""
    from airfare_management.application.opening_loans import OPENING_REFERENCE

    if (payment.reference or "") == OPENING_REFERENCE:
        raise DomainError(
            "opening_balance_locked",
            "This receipt is the balance brought forward. Remove the loan and import it again "
            "to correct it.",
        )


def _load(
    session: Session, loan_id: str, payment_id: str, version: int
) -> tuple[LoanRow, LoanPaymentRow]:
    loan = session.get(LoanRow, str(loan_id))
    if loan is None or loan.deleted_at is not None:
        raise DomainError("not_found", "Loan not found.")
    if loan.status not in EDITABLE_LOAN_STATUSES:
        raise DomainError(
            "invalid_payment_change", f"Payments on a {loan.status} loan cannot be changed."
        )
    payment = session.get(LoanPaymentRow, str(payment_id))
    if payment is None or payment.deleted_at is not None or payment.loan_id != loan.id:
        raise DomainError("not_found", "Payment not found on this loan.")
    if payment.version != version:
        raise DomainError(
            "stale_version", "The payment was changed by another user. Reload and retry."
        )
    return loan, payment


def _reason(reason: str) -> str:
    text = (reason or "").strip()
    if len(text) < 3:
        raise DomainError(
            "reason_required", "Enter a reason (at least 3 characters) for changing a paid EMI."
        )
    return text[:300]


def _settle_status(loan: LoanRow) -> None:
    if loan.outstanding <= 0:
        loan.outstanding = Decimal("0")
        loan.status = "settled"
    elif loan.status == "settled":
        loan.status = "active"


def _company_id(session: Session, loan: LoanRow) -> str | None:
    employee = session.scalar(
        select(EmployeeRow).where(
            EmployeeRow.id == loan.employee_id, EmployeeRow.deleted_at.is_(None)
        )
    )
    return str(employee.company_id) if employee is not None else None


def _audit(session: Session, action: str, payment: LoanPaymentRow, changes: dict[str, Any]) -> None:
    session.add(
        AuditRow(
            occurred_at=datetime.now(UTC),
            actor_id=actor_context.get(),
            correlation_id=correlation_context.get(),
            ip_address=ip_context.get(),
            session_id=session_context.get(),
            action=action,
            entity_type="LoanPayment",
            entity_id=str(payment.id),
            changes=changes,
        )
    )


def _result(loan: LoanRow, payment: LoanPaymentRow) -> dict[str, Any]:
    return {
        "payment": {
            "id": payment.id,
            "amount": payment.amount,
            "paid_on": payment.paid_on,
            "reference": payment.reference,
            "version": payment.version,
            "deleted": payment.deleted_at is not None,
        },
        "loan": {
            "id": loan.id,
            "outstanding": loan.outstanding,
            "status": loan.status,
            "version": loan.version,
        },
    }


def payment_ledger(
    session: Session, loan: LoanRow, *, include_reversed: bool = False
) -> list[dict[str, Any]]:
    """Payments of a loan, newest first, each with its edit / reversal history.

    Reversed payments stay readable (struck through in the UI) so the trail shows
    what was posted, what replaced it and why.
    """
    query = select(LoanPaymentRow).where(LoanPaymentRow.loan_id == loan.id)
    if not include_reversed:
        query = query.where(LoanPaymentRow.deleted_at.is_(None))
    payments = list(
        session.scalars(
            query.order_by(LoanPaymentRow.paid_on.desc(), LoanPaymentRow.created_at.desc())
        )
    )
    events = list(
        session.scalars(
            select(AuditRow)
            .where(
                AuditRow.entity_type == "LoanPayment",
                AuditRow.action.in_(CHANGE_ACTIONS),
                AuditRow.entity_id.in_([payment.id for payment in payments] or [""]),
            )
            .order_by(AuditRow.occurred_at.asc(), AuditRow.id.asc())
        )
    )
    actor_ids = {event.actor_id for event in events if event.actor_id}
    names = {
        user.id: user.display_name or user.username
        for user in session.scalars(select(UserRow).where(UserRow.id.in_(actor_ids or {""})))
    }
    history: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        changes = event.changes or {}
        history.setdefault(event.entity_id, []).append(
            {
                "action": "reversed" if event.action == "emi_delete" else "edited",
                "at": event.occurred_at,
                "by": names.get(event.actor_id or "", event.actor_id or "system"),
                "reason": changes.get("reason", ""),
                "amount": changes.get("amount"),
                "paid_on": changes.get("paid_on"),
                "reference": changes.get("reference"),
            }
        )
    return [
        {
            "id": payment.id,
            "amount": payment.amount,
            "paid_on": payment.paid_on,
            "reference": payment.reference,
            "version": payment.version,
            "created_at": payment.created_at,
            "reversed": payment.deleted_at is not None,
            "reversed_at": payment.deleted_at,
            "history": history.get(payment.id, []),
        }
        for payment in payments
    ]


def edit_loan_payment(
    session: Session,
    loan_id: str,
    payment_id: str,
    *,
    amount: Decimal,
    paid_on: date,
    reference: str,
    reason: str,
    version: int,
    today: date,
) -> dict[str, Any]:
    """Change amount / date / reference of a paid EMI and rebalance the loan."""
    loan, payment = _load(session, loan_id, payment_id, version)
    _refuse_opening(payment)
    why = _reason(reason)
    new_amount = quantize_money(Decimal(str(amount)))
    if new_amount <= 0:
        raise DomainError(
            "invalid_amount", "Amount must be above zero. Delete the payment to remove it."
        )
    old_amount = quantize_money(Decimal(str(payment.amount)))
    old_paid_on = payment.paid_on
    if paid_on > today and paid_on != old_paid_on:
        raise DomainError("paid_on_in_future", "A payment cannot be moved to a future date.")
    old_reference = payment.reference or ""
    reference = (reference or "").strip()[:100]
    if new_amount == old_amount and paid_on == old_paid_on and reference == old_reference:
        return _result(loan, payment)

    new_outstanding = Decimal(str(loan.outstanding)) + old_amount - new_amount
    if new_outstanding < 0:
        most = Decimal(str(loan.outstanding)) + old_amount
        raise DomainError(
            "overpayment",
            f"Payment cannot exceed the outstanding balance; the most this EMI can be is {most}.",
        )

    payment.amount = new_amount
    payment.paid_on = paid_on
    payment.reference = reference
    payment.version += 1
    loan.outstanding = new_outstanding
    _settle_status(loan)
    loan.version += 1

    money_changed = new_amount != old_amount or paid_on != old_paid_on
    company_id = _company_id(session, loan)
    if (
        money_changed
        and company_id is not None
        and finance_gl.journal_exists_for_source(
            session, source_type="loan_recovery", source_id=payment.id
        )
    ):
        common = {
            "company_id": company_id,
            "employee_id": loan.employee_id,
            "loan_id": loan.id,
            "payment_id": payment.id,
            "actor": actor_context.get() or "system",
        }
        finance_gl.safe_post(
            session,
            finance_gl.post_loan_recovery_reversal,
            entry_date=old_paid_on,
            amount=old_amount,
            reason=f"(edit: {why})",
            **common,
        )
        finance_gl.safe_post(
            session, finance_gl.post_loan_recovery, entry_date=paid_on, amount=new_amount, **common
        )

    _audit(
        session,
        "emi_edit",
        payment,
        {
            "loan_id": loan.id,
            "reason": why,
            "amount": {"old": str(old_amount), "new": str(new_amount)},
            "paid_on": {"old": old_paid_on.isoformat(), "new": paid_on.isoformat()},
            "reference": {"old": old_reference, "new": reference},
        },
    )
    session.flush()
    return _result(loan, payment)


def delete_loan_payment(
    session: Session,
    loan_id: str,
    payment_id: str,
    *,
    reason: str,
    version: int,
) -> dict[str, Any]:
    """Remove a paid EMI: soft-delete it, restore the balance and reverse its journal."""
    loan, payment = _load(session, loan_id, payment_id, version)
    _refuse_opening(payment)
    why = _reason(reason)
    amount = quantize_money(Decimal(str(payment.amount)))

    payment.deleted_at = datetime.now(UTC)
    payment.version += 1
    loan.outstanding = Decimal(str(loan.outstanding)) + amount
    _settle_status(loan)
    loan.version += 1

    company_id = _company_id(session, loan)
    if company_id is not None and finance_gl.journal_exists_for_source(
        session, source_type="loan_recovery", source_id=payment.id
    ):
        finance_gl.safe_post(
            session,
            finance_gl.post_loan_recovery_reversal,
            company_id=company_id,
            employee_id=loan.employee_id,
            loan_id=loan.id,
            payment_id=payment.id,
            entry_date=payment.paid_on,
            amount=amount,
            reason=f"(delete: {why})",
            actor=actor_context.get() or "system",
        )

    _audit(
        session,
        "emi_delete",
        payment,
        {
            "loan_id": loan.id,
            "reason": why,
            "amount": str(amount),
            "paid_on": payment.paid_on.isoformat(),
            "reference": payment.reference or "",
        },
    )
    session.flush()
    return _result(loan, payment)
