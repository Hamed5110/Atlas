"""Employee Master pay breakup: Basic + HRA + Special Duty → monthly_salary."""

from __future__ import annotations

from decimal import Decimal

from airfare_management.api.routers.employees import apply_salary_components


def test_monthly_salary_sums_components() -> None:
    fields: dict = {
        "basic_salary": Decimal("400"),
        "hra": Decimal("100"),
        "special_duty_allowance": Decimal("50"),
    }
    apply_salary_components(fields)
    assert fields["monthly_salary"] == Decimal("550")


def test_null_component_counts_as_zero_when_others_set() -> None:
    fields: dict = {"basic_salary": Decimal("200"), "hra": None}
    apply_salary_components(fields)
    assert fields["monthly_salary"] == Decimal("200")


def test_no_components_leaves_monthly_alone() -> None:
    fields: dict = {"monthly_salary": Decimal("999")}
    apply_salary_components(fields)
    assert fields["monthly_salary"] == Decimal("999")
