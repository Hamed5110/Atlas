"""Fare check before issue: compare a ticket price with what the company paid on the route.

The benchmark is the median cost of issued tickets (any status except draft/rejected) on the
same route in either direction over the lookback window. When the route has too few tickets
it falls back to the same destination from any origin; with no usable history the light is
``none`` and nothing is enforced.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Any

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.policy import load_settings
from airfare_management.infrastructure.schema import TicketRow

UNSPENT_TICKET_STATUSES = ("draft", "rejected")
MIN_SAMPLES = 3
SAMPLE_LIMIT = 500
SETTING_KEYS = ("fare_check_mode", "fare_check_tolerance_pct", "fare_check_lookback_months")
MILLS = Decimal("0.001")


@dataclass(frozen=True, slots=True)
class FareBenchmark:
    """Median paid fare and the history it was computed from."""

    median: Decimal
    low: Decimal
    high: Decimal
    samples: int
    basis: str


def _money(value: Decimal) -> str:
    return str(value.quantize(MILLS))


def _months_back(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    return date(index // 12, index % 12 + 1, min(day.day, 28))


def _costs(
    session: Session, route_filter: ColumnElement[bool], since: date, exclude: str | None
) -> list[Decimal]:
    query = (
        select(TicketRow.ticket_cost)
        .where(
            route_filter,
            TicketRow.deleted_at.is_(None),
            TicketRow.status.not_in(UNSPENT_TICKET_STATUSES),
            TicketRow.travel_date >= since,
            TicketRow.ticket_cost > 0,
        )
        .order_by(TicketRow.travel_date.desc())
        .limit(SAMPLE_LIMIT)
    )
    if exclude:
        query = query.where(TicketRow.id != exclude)
    return [Decimal(cost) for cost in session.scalars(query).all()]


def fare_benchmark(
    session: Session,
    origin: str,
    destination: str,
    as_of: date,
    *,
    lookback_months: int = 12,
    min_samples: int = MIN_SAMPLES,
    exclude_ticket_id: str | None = None,
) -> FareBenchmark | None:
    """Return the route benchmark, falling back to the destination, or None without history."""
    origin, destination = origin.strip().upper(), destination.strip().upper()
    since = _months_back(as_of, lookback_months)
    route = or_(
        and_(TicketRow.origin_code == origin, TicketRow.destination_code == destination),
        and_(TicketRow.origin_code == destination, TicketRow.destination_code == origin),
    )
    tiers = (("route", route), ("destination", TicketRow.destination_code == destination))
    for basis, route_filter in tiers:
        costs = _costs(session, route_filter, since, exclude_ticket_id)
        if len(costs) >= min_samples:
            return FareBenchmark(
                median=Decimal(median(costs)),
                low=min(costs),
                high=max(costs),
                samples=len(costs),
                basis=basis,
            )
    return None


def check_fare(
    session: Session,
    origin: str,
    destination: str,
    amount: Decimal,
    as_of: date,
    *,
    exclude_ticket_id: str | None = None,
) -> dict[str, Any]:
    """Grade ``amount`` green/amber/red against the benchmark under the configured policy."""
    settings = load_settings(session, SETTING_KEYS)
    mode = str(settings["fare_check_mode"])
    tolerance = int(settings["fare_check_tolerance_pct"])
    lookback = int(settings["fare_check_lookback_months"])
    route = f"{origin.strip().upper()}-{destination.strip().upper()}"
    result: dict[str, Any] = {
        "mode": mode,
        "light": "off" if mode == "off" else "none",
        "route": route,
        "amount": _money(amount),
        "tolerance_pct": tolerance,
        "lookback_months": lookback,
        "benchmark": None,
        "threshold": None,
        "low": None,
        "high": None,
        "samples": 0,
        "basis": None,
        "over_pct": None,
        "reason_required": False,
        "message": "",
    }
    if mode == "off" or amount <= 0:
        return result
    bench = fare_benchmark(
        session,
        origin,
        destination,
        as_of,
        lookback_months=lookback,
        exclude_ticket_id=exclude_ticket_id,
    )
    if bench is None or bench.median <= 0:
        result["message"] = (
            f"Not enough issued tickets on {route} in the last {lookback} months to benchmark."
        )
        return result
    threshold = bench.median * (Decimal(100 + tolerance) / Decimal(100))
    over_pct = ((amount / bench.median) - 1) * 100
    if amount <= bench.median:
        light = "green"
    elif amount <= threshold:
        light = "amber"
    else:
        light = "red"
    scope = route if bench.basis == "route" else f"any route to {route[-3:]}"
    if over_pct == 0:
        comparison = "matches the median"
    else:
        comparison = f"is {abs(over_pct):.1f}% {'above' if over_pct > 0 else 'below'} the median"
    result.update(
        {
            "light": light,
            "benchmark": _money(bench.median),
            "threshold": _money(threshold),
            "low": _money(bench.low),
            "high": _money(bench.high),
            "samples": bench.samples,
            "basis": bench.basis,
            "over_pct": float(over_pct.quantize(Decimal("0.1"))),
            "reason_required": light == "red" and mode == "enforce",
            "message": (
                f"{_money(amount)} {comparison} "
                f"{_money(bench.median)} for {scope} ({bench.samples} tickets, "
                f"{lookback} months)."
            ),
        }
    )
    return result
