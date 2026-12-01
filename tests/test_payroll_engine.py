"""Unit tests for country-neutral payroll engine + pay-code mapping."""

from __future__ import annotations

from decimal import Decimal

import pytest

from airfare_management.application.payroll_attendance_input import (
    PAY_LOP,
    PAY_PAID_LEAVE,
    PAY_UNPAID_LEAVE,
    PAY_WORK,
    pay_code_for_day,
)
from airfare_management.application.payroll_engine import (
    StructureLine,
    calculate_payslip,
    default_bahrain_structure_lines,
)
from airfare_management.domain.models import DomainError


def test_pay_code_mapping() -> None:
    assert pay_code_for_day(kind="present") == PAY_WORK
    assert pay_code_for_day(kind="leave") == PAY_PAID_LEAVE
    assert pay_code_for_day(kind="leave", leave_is_paid=False) == PAY_UNPAID_LEAVE
    assert pay_code_for_day(kind="leave", absence_type="unpaid") == PAY_UNPAID_LEAVE
    assert pay_code_for_day(kind="absent") == PAY_LOP


def _bh_lines() -> list[StructureLine]:
    return [
        StructureLine(
            component_code=b["code"],
            component_name=b["name"],
            component_type=b["component_type"],
            sequence=b["sequence"],
            amount_mode=b["amount_mode"],
            amount_value=Decimal(str(b["amount_value"])),
            formula=b["formula"],
        )
        for b in default_bahrain_structure_lines()
    ]


def test_bahrain_payslip_basic_sio_ot_lop() -> None:
    result = calculate_payslip(
        lines=_bh_lines(),
        basic=Decimal("300"),
        hra=Decimal("100"),
        sda=Decimal("50"),
        inputs={
            "OT_HOURS": 8,
            "UNPAID_DAYS": 1,
            "LOP_DAYS": 0,
            "PAYABLE_DAYS": 29,
            "WORKED_DAYS": 20,
            "PAID_LEAVE_DAYS": 2,
        },
        country_code="BH",
        calendar_days=30,
    )
    # Basic 300 + HRA 100 + SDA 50 + OT - LOP - SIO_EE
    assert result["currency"] == "BHD"
    codes = {L["component_code"]: L["amount"] for L in result["lines"]}
    assert codes["BASIC"] == pytest.approx(300.0)
    assert codes["HRA"] == pytest.approx(100.0)
    assert codes["SDA"] == pytest.approx(50.0)
    # OT: (300/30/8)*1.25*8 = 12.5
    assert codes["OT"] == pytest.approx(12.5)
    # LOP: 1 * (300/30) = 10
    assert codes["LOP"] == pytest.approx(10.0)
    # SIO EE: 300 * 0.07 = 21
    assert codes["SIO_EE"] == pytest.approx(21.0)
    assert codes["SIO_ER"] == pytest.approx(45.0)
    assert result["gross"] == pytest.approx(300 + 100 + 50 + 12.5)
    assert result["deductions"] == pytest.approx(10 + 21)
    assert result["net"] == pytest.approx(result["gross"] - result["deductions"])


def test_formula_rejects_unsafe() -> None:
    lines = [
        StructureLine(
            component_code="X",
            component_name="Bad",
            component_type="earning",
            sequence=1,
            amount_mode="formula",
            amount_value=Decimal("0"),
            formula="__import__('os').system('x')",
        )
    ]
    with pytest.raises(DomainError):
        calculate_payslip(
            lines=lines,
            basic=Decimal("100"),
            hra=Decimal("0"),
            sda=Decimal("0"),
            inputs={},
        )
