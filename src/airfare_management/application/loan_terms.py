"""Loan repayment terms shared by the API, ticket flows and reports.

A loan is either tenure based (the balance is spread over a number of months)
or EMI based (every instalment is a fixed amount and the last one is whatever
remains, as in Zoho Payroll and greytHR "instalment amount" loans).
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from airfare_management.domain.services import (
    REPAYMENT_BASIS_EMI,
    REPAYMENT_BASIS_TENURE,
    LoanInstallment,
    build_amortization_schedule,
    resolve_loan_terms,
)


class _LoanLike(Protocol):
    principal: Decimal
    annual_rate: Decimal
    installments: int
    monthly_installment: Decimal
    outstanding: Decimal
    status: str
    first_due_date: date
    repayment_basis: str | None


def is_emi_basis(loan: Any) -> bool:
    """True when the loan keeps a fixed instalment amount."""
    return (getattr(loan, "repayment_basis", None) or "") == REPAYMENT_BASIS_EMI


def loan_basis(loan: Any) -> str:
    """Repayment basis with older rows (NULL) treated as tenure based."""
    return REPAYMENT_BASIS_EMI if is_emi_basis(loan) else REPAYMENT_BASIS_TENURE


def rebuild_loan_plan(
    loan: _LoanLike, base: Decimal, first_due: date
) -> tuple[LoanInstallment, ...]:
    """Re-plan *base* from *first_due*, keeping the loan's basis.

    EMI-based loans keep their instalment and get a new instalment count;
    tenure-based loans keep the count and get a new instalment. The loan's
    ``installments`` and ``monthly_installment`` are updated to match.
    """
    if base <= 0:
        return ()
    if is_emi_basis(loan) and Decimal(loan.monthly_installment or 0) > 0:
        terms = resolve_loan_terms(
            base, loan.annual_rate, fixed_payment=Decimal(loan.monthly_installment)
        )
        loan.installments = terms.installments
        return build_amortization_schedule(
            base,
            loan.annual_rate,
            terms.installments,
            first_due,
            payment=Decimal(loan.monthly_installment),
        )
    if loan.installments <= 0:
        return ()
    terms = resolve_loan_terms(base, loan.annual_rate, installments=loan.installments)
    loan.monthly_installment = terms.payment
    return build_amortization_schedule(base, loan.annual_rate, loan.installments, first_due)


def fallback_plan(loan: _LoanLike, base: Decimal | None = None) -> tuple[LoanInstallment, ...]:
    """Schedule for a loan with no stored plan, without changing the loan."""
    amount = Decimal(base if base is not None else loan.principal)
    if amount <= 0:
        return ()
    if is_emi_basis(loan) and Decimal(loan.monthly_installment or 0) > 0:
        payment = Decimal(loan.monthly_installment)
        terms = resolve_loan_terms(amount, loan.annual_rate, fixed_payment=payment)
        return build_amortization_schedule(
            amount, loan.annual_rate, terms.installments, loan.first_due_date, payment=payment
        )
    if loan.installments <= 0:
        return ()
    return build_amortization_schedule(
        amount, loan.annual_rate, loan.installments, loan.first_due_date
    )


def plan_summary(loan: _LoanLike, plan: Sequence[Any]) -> dict[str, Any]:
    """Remaining instalments, next and last instalment, and end date of a plan.

    The amount recovered so far is applied to the plan oldest first, the same
    way the schedule screen shows paid and partial instalments.
    """
    if not plan:
        return {
            "remaining_installments": 0,
            "next_due_date": None,
            "last_installment": None,
            "end_date": None,
        }
    base = Decimal(str(plan[0].opening_balance))
    if loan.status == "settled":
        recovered = base
    else:
        recovered = min(base, max(Decimal("0"), base - Decimal(str(loan.outstanding))))
    remaining = 0
    next_due: date | None = None
    for part in plan:
        payment = Decimal(str(part.payment))
        paid = min(payment, recovered)
        recovered -= paid
        if payment - paid > 0:
            remaining += 1
            if next_due is None:
                next_due = part.due_date
    last = plan[-1]
    return {
        "remaining_installments": remaining,
        "next_due_date": next_due,
        "last_installment": Decimal(str(last.payment)),
        "end_date": last.due_date,
    }


__all__ = [
    "fallback_plan",
    "is_emi_basis",
    "loan_basis",
    "plan_summary",
    "rebuild_loan_plan",
]
