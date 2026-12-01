"""Bring forward a loan that already exists, without paying it out of the bank again.

greytHR and Zoho Payroll take an original amount and the amount already recovered.
The schedule is built on the original amount, the balance shown is what is left,
and the ledger records only that balance against opening equity — never cash.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.domain.models import DomainError
from airfare_management.domain.services import (
    build_amortization_schedule,
    quantize_money,
    resolve_loan_terms,
)
from airfare_management.infrastructure import finance_ledger as finance_gl
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.repositories import LoanRepository
from airfare_management.infrastructure.schema import LoanPaymentRow, LoanRow

OPENING_REFERENCE = "Opening balance"


def create_opening_loan(
    session: Session,
    *,
    employee_id: UUID,
    principal: Decimal,
    already_paid: Decimal,
    annual_rate: Decimal,
    installments: int | None,
    emi_amount: Decimal | None,
    first_due_date: date,
    as_of: date,
    actor: str,
) -> dict[str, Any]:
    """Create the loan, its schedule and the opening journal. Nothing is posted to cash."""
    principal = quantize_money(principal)
    already_paid = quantize_money(already_paid)
    if principal <= 0:
        raise DomainError("invalid_amount", "Principal must be above zero.")
    if already_paid < 0:
        raise DomainError("invalid_amount", "Amount already paid cannot be negative.")
    if already_paid >= principal:
        raise DomainError(
            "nothing_outstanding",
            "This loan is already fully paid, so there is no balance to bring forward.",
        )
    employee = session.scalar(
        select(EmployeeRow).where(
            EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
        )
    )
    if employee is None:
        raise DomainError("not_found", "Employee not found.")
    if not employee.active:
        raise DomainError("inactive_employee", "Opening loans are for active employees.")
    existing = next(
        (
            row
            for row in session.scalars(
                select(LoanRow).where(
                    LoanRow.employee_id == employee_id,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.first_due_date == first_due_date,
                )
            )
            if quantize_money(Decimal(str(row.principal))) == principal
        ),
        None,
    )
    if existing is not None:
        raise DomainError(
            "duplicate_opening_loan",
            f"Employee {employee.code} already has a loan of {principal} from {first_due_date}.",
        )
    terms = resolve_loan_terms(
        principal,
        annual_rate,
        installments=installments,
        fixed_payment=emi_amount,
    )
    outstanding = quantize_money(principal - already_paid)
    loan = LoanRow(
        employee_id=employee_id,
        principal=principal,
        annual_rate=annual_rate,
        installments=terms.installments,
        monthly_installment=terms.payment,
        repayment_basis=terms.basis,
        outstanding=outstanding,
        status="active",
        first_due_date=first_due_date,
    )
    session.add(loan)
    session.flush()
    LoanRepository(session).replace_schedule(
        loan.id,
        build_amortization_schedule(
            principal,
            annual_rate,
            terms.installments,
            first_due_date,
            payment=terms.payment,
        ),
    )
    if already_paid > 0:
        session.add(
            LoanPaymentRow(
                loan_id=loan.id,
                amount=already_paid,
                paid_on=as_of,
                reference=OPENING_REFERENCE,
            )
        )
        session.flush()
    finance_gl.safe_post(
        session,
        finance_gl.post_loan_opening,
        company_id=employee.company_id,
        employee_id=employee_id,
        loan_id=loan.id,
        entry_date=as_of,
        outstanding=outstanding,
        actor=actor,
    )
    return {
        "id": loan.id,
        "employee_id": str(employee_id),
        "employee_code": employee.code,
        "principal": principal,
        "already_paid": already_paid,
        "outstanding": outstanding,
        "installments": terms.installments,
        "monthly_installment": terms.payment,
        "repayment_basis": terms.basis,
        "first_due_date": first_due_date.isoformat(),
        "version": loan.version,
    }


def opening_paid(session: Session, loan_id: str) -> Decimal:
    """Amount recorded as brought forward, or zero."""
    total = session.scalar(
        select(func.coalesce(func.sum(LoanPaymentRow.amount), 0)).where(
            LoanPaymentRow.loan_id == loan_id,
            LoanPaymentRow.deleted_at.is_(None),
            LoanPaymentRow.reference == OPENING_REFERENCE,
        )
    )
    return quantize_money(Decimal(str(total or 0)))
