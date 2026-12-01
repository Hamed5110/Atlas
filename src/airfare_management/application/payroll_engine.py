"""Country-neutral payroll calculation engine with pluggable country packs.

Formulas evaluate against a context of master pay + period inputs.
Bahrain pack supplies SIO rates; other packs plug in the same way.
"""

from __future__ import annotations

import ast
import operator
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Mapping

from airfare_management.domain.models import DomainError

Money = Decimal
Q = Decimal("0.001")  # BHD fils precision


def money(value: Any) -> Money:
    return Decimal(str(value or 0)).quantize(Q, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CountryPack:
    code: str
    name: str
    currency: str
    # Extra symbols injected into formula context (rates, caps).
    symbols: Mapping[str, Decimal] = field(default_factory=dict)
    # Optional post-processors: (context, lines) -> mutated context / extra lines
    post_process: Callable[[dict[str, Decimal], list[dict[str, Any]]], None] | None = None


# Bahrain Social Insurance — configurable; defaults match common private-sector practice.
# Employee share typically 7% of SIO wage; employer 15% (pension + unemployment variants exist).
BH_PACK = CountryPack(
    code="BH",
    name="Bahrain",
    currency="BHD",
    symbols={
        "SIO_EE_RATE": Decimal("0.07"),
        "SIO_ER_RATE": Decimal("0.15"),
        "OT_MULTIPLIER": Decimal("1.25"),
        "STANDARD_DAYS": Decimal("30"),
        "STANDARD_HOURS": Decimal("8"),
    },
)

COUNTRY_PACKS: dict[str, CountryPack] = {
    "BH": BH_PACK,
    "BAHRAIN": BH_PACK,
}


def get_country_pack(country_code: str) -> CountryPack:
    key = (country_code or "BH").strip().upper()
    return COUNTRY_PACKS.get(key, BH_PACK)


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _safe_eval(expr: str, names: Mapping[str, Decimal]) -> Decimal:
    """Evaluate a simple arithmetic formula — no calls, attrs, or names outside context."""
    text = (expr or "").strip()
    if not text:
        return Decimal("0")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise DomainError("bad_formula", f"Invalid formula: {expr}") from exc

    def _eval(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            if node.id not in names:
                raise DomainError("unknown_symbol", f"Unknown symbol in formula: {node.id}")
            return Decimal(str(names[node.id]))
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                return Decimal("0")
            return Decimal(str(_BIN_OPS[type(node.op)](left, right)))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return Decimal(str(_UNARY_OPS[type(node.op)](_eval(node.operand))))
        raise DomainError("bad_formula", f"Unsupported expression: {expr}")

    return money(_eval(tree))


@dataclass
class StructureLine:
    component_code: str
    component_name: str
    component_type: str  # earning | deduction | employer_cost | statutory
    sequence: int
    amount_mode: str  # fixed | percent_of_basic | formula | master
    amount_value: Decimal
    formula: str


def build_context(
    *,
    basic: Decimal,
    hra: Decimal,
    sda: Decimal,
    inputs: Mapping[str, float | Decimal],
    pack: CountryPack,
    calendar_days: int = 30,
) -> dict[str, Decimal]:
    """Symbol table for formula evaluation."""
    basic_m = money(basic)
    hra_m = money(hra)
    sda_m = money(sda)
    monthly = money(basic_m + hra_m + sda_m)
    ot_hours = money(inputs.get("OT_HOURS", 0))
    unpaid = money(inputs.get("UNPAID_DAYS", 0)) + money(inputs.get("LOP_DAYS", 0))
    payable = money(inputs.get("PAYABLE_DAYS", calendar_days))
    std_days = money(pack.symbols.get("STANDARD_DAYS", Decimal(str(calendar_days))))
    std_hours = money(pack.symbols.get("STANDARD_HOURS", Decimal("8")))
    ot_mult = money(pack.symbols.get("OT_MULTIPLIER", Decimal("1.25")))
    daily = money(basic_m / std_days) if std_days else Decimal("0")
    hourly = money(daily / std_hours) if std_hours else Decimal("0")
    ot_amount = money(ot_hours * hourly * ot_mult)
    lop_deduction = money(unpaid * daily)

    ctx: dict[str, Decimal] = {
        "BASIC": basic_m,
        "HRA": hra_m,
        "SDA": sda_m,
        "MONTHLY": monthly,
        "OT_HOURS": ot_hours,
        "UNPAID_DAYS": unpaid,
        "LOP_DAYS": money(inputs.get("LOP_DAYS", 0)),
        "PAID_LEAVE_DAYS": money(inputs.get("PAID_LEAVE_DAYS", 0)),
        "WORKED_DAYS": money(inputs.get("WORKED_DAYS", 0)),
        "PAYABLE_DAYS": payable,
        "DAILY_RATE": daily,
        "HOURLY_RATE": hourly,
        "OT_AMOUNT": ot_amount,
        "LOP_DEDUCTION": lop_deduction,
        "STANDARD_DAYS": std_days,
        "OT_MULTIPLIER": ot_mult,
        "SIO_EE_RATE": money(pack.symbols.get("SIO_EE_RATE", 0)),
        "SIO_ER_RATE": money(pack.symbols.get("SIO_ER_RATE", 0)),
        # SIO wage base = Basic (common Bahrain practice); packs can override via formula.
        "SIO_WAGE": basic_m,
        "SIO_EE": money(basic_m * money(pack.symbols.get("SIO_EE_RATE", 0))),
        "SIO_ER": money(basic_m * money(pack.symbols.get("SIO_ER_RATE", 0))),
    }
    for k, v in pack.symbols.items():
        ctx.setdefault(k, money(v))
    return ctx


def evaluate_line(line: StructureLine, ctx: dict[str, Decimal]) -> Decimal:
    mode = (line.amount_mode or "fixed").strip().lower()
    if mode == "fixed":
        return money(line.amount_value)
    if mode == "percent_of_basic":
        return money(ctx.get("BASIC", 0) * money(line.amount_value) / Decimal("100"))
    if mode == "master":
        # Pull from context by component code (BASIC/HRA/SDA/OT_AMOUNT/...)
        key = (line.formula or line.component_code or "").strip().upper()
        if key in ctx:
            return money(ctx[key])
        return money(0)
    if mode == "formula":
        expr = line.formula or "0"
        # Allow bare symbol as formula
        return _safe_eval(expr, ctx)
    raise DomainError("bad_amount_mode", f"Unknown amount_mode: {line.amount_mode}")


def calculate_payslip(
    *,
    lines: list[StructureLine],
    basic: Decimal,
    hra: Decimal,
    sda: Decimal,
    inputs: Mapping[str, float | Decimal],
    country_code: str = "BH",
    calendar_days: int = 30,
) -> dict[str, Any]:
    """Run structure lines → component amounts, gross/net/employer cost."""
    pack = get_country_pack(country_code)
    ctx = build_context(
        basic=basic,
        hra=hra,
        sda=sda,
        inputs=inputs,
        pack=pack,
        calendar_days=calendar_days,
    )
    result_lines: list[dict[str, Any]] = []
    for line in sorted(lines, key=lambda L: L.sequence):
        amount = evaluate_line(line, ctx)
        # Expose computed component into context for later formulas
        ctx[line.component_code.upper()] = amount
        result_lines.append(
            {
                "component_code": line.component_code,
                "component_name": line.component_name,
                "component_type": line.component_type,
                "sequence": line.sequence,
                "amount": float(amount),
            }
        )

    if pack.post_process:
        pack.post_process(ctx, result_lines)

    gross = money(
        sum(
            Decimal(str(L["amount"]))
            for L in result_lines
            if L["component_type"] == "earning"
        )
    )
    deductions = money(
        sum(
            Decimal(str(L["amount"]))
            for L in result_lines
            if L["component_type"] in {"deduction", "statutory"}
            and L["component_type"] != "employer_cost"
        )
    )
    # statutory employee share counted in deductions; employer_cost separate
    statutory_ee = money(
        sum(
            Decimal(str(L["amount"]))
            for L in result_lines
            if L["component_type"] == "statutory"
            and not str(L["component_code"]).upper().endswith("_ER")
        )
    )
    employer = money(
        sum(
            Decimal(str(L["amount"]))
            for L in result_lines
            if L["component_type"] == "employer_cost"
            or str(L["component_code"]).upper().endswith("_ER")
        )
    )
    # Avoid double-count: deductions = non-earning employee-side
    deductions = money(
        sum(
            Decimal(str(L["amount"]))
            for L in result_lines
            if L["component_type"] in {"deduction", "statutory"}
            and L["component_type"] != "employer_cost"
            and not str(L["component_code"]).upper().endswith("_ER")
        )
    )
    net = money(gross - deductions)
    return {
        "currency": pack.currency,
        "country_code": pack.code,
        "gross": float(gross),
        "deductions": float(deductions),
        "net": float(net),
        "employer_cost": float(employer),
        "sio_ee": float(statutory_ee) if statutory_ee else float(ctx.get("SIO_EE", 0)),
        "context": {k: float(v) for k, v in ctx.items()},
        "lines": result_lines,
        "worked_days": float(ctx.get("WORKED_DAYS", 0)),
        "payable_days": float(ctx.get("PAYABLE_DAYS", 0)),
        "ot_hours": float(ctx.get("OT_HOURS", 0)),
        "lop_days": float(ctx.get("LOP_DAYS", 0)) + float(ctx.get("UNPAID_DAYS", 0)),
    }


def default_bahrain_structure_lines() -> list[dict[str, Any]]:
    """Seed blueprint for BH monthly structure (Basic + HRA + SDA + OT − LOP − SIO)."""
    return [
        {
            "code": "BASIC",
            "name": "Basic Salary",
            "component_type": "earning",
            "sequence": 10,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "BASIC",
        },
        {
            "code": "HRA",
            "name": "Housing Allowance",
            "component_type": "earning",
            "sequence": 20,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "HRA",
        },
        {
            "code": "SDA",
            "name": "Special Duty Allowance",
            "component_type": "earning",
            "sequence": 30,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "SDA",
        },
        {
            "code": "OT",
            "name": "Overtime",
            "component_type": "earning",
            "sequence": 40,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "OT_AMOUNT",
        },
        {
            "code": "LOP",
            "name": "Loss of Pay",
            "component_type": "deduction",
            "sequence": 50,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "LOP_DEDUCTION",
        },
        {
            "code": "SIO_EE",
            "name": "SIO Employee",
            "component_type": "statutory",
            "sequence": 60,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "SIO_EE",
        },
        {
            "code": "SIO_ER",
            "name": "SIO Employer",
            "component_type": "employer_cost",
            "sequence": 70,
            "amount_mode": "master",
            "amount_value": 0,
            "formula": "SIO_ER",
        },
    ]
