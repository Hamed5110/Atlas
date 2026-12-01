"""Focus-style report views: Standard, Grouped (sub-totals) and Summary layouts.

Mirrors the Focus 8 report designer conventions (named layouts, a group-by
dimension, Sum/Count column functions, "print zero" toggle) so exports match
what the user sees on screen. The frontend applies the same rules in
``atlas-next/lib/report-view.ts``; keep the two regexes in sync.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

ViewLayout = Literal["standard", "grouped", "summary", "share", "ranked", "calendar"]
RowKind = Literal["data", "group", "subtotal", "total"]

_SUM_RE = re.compile(
    r"amount|amt|total|balance|paid|\bpays\b|payable|payout|outstanding|arrears|cost|fare|spend|value|salary"
    r"|earned|deduct|recover|opening|closing|debit|credit|liabilit|commission|net|gross|trips"
    r"|tickets|count|headcount|installment|days|hours|minutes|qty|quantity|entries|employees"
    r"|principal|excess|entitlement|allowance|fine|bonus|advance|payment|charge|fee|tax|vat|expense"
    r"|off\b|holiday|\bleave\b"
    r"|budget|variance|accrued|utilised|utilized|lapsed|adjusted",
    re.IGNORECASE,
)
_NO_SUM_RE = re.compile(
    r"rate|year|\bage\b|%|pct|percent|share|score|avg|average|median|mean|ratio|since|tenure"
    r"|slope|trend|number|\bno\b|\bid\b|code|month",
    re.IGNORECASE,
)

# Reports whose rows already close with their own grand-total row.
SELF_TOTALLED = frozenset({"headcount-summary"})


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def numeric_columns(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> set[int]:
    result: set[int] = set()
    for idx in range(len(columns)):
        values = [row[idx] for row in rows if idx < len(row) and row[idx] not in (None, "")]
        if values and all(_is_number(v) for v in values):
            result.add(idx)
    return result


def summable_columns(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[int]:
    """Numeric columns whose header reads like an amount or a quantity (Focus "Sum")."""
    numeric = numeric_columns(columns, rows)
    return [
        idx
        for idx, name in enumerate(columns)
        if idx in numeric and _SUM_RE.search(name) and not _NO_SUM_RE.search(name)
    ]


def _sum(rows: Sequence[Sequence[Any]], idx: int) -> Any:
    total: Any = 0
    for row in rows:
        value = row[idx] if idx < len(row) else None
        if _is_number(value):
            total = total + (Decimal(str(value)) if isinstance(value, float) else value)
    return total


def _label(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return text or "(blank)"


def _amount(value: Any) -> Decimal:
    return Decimal(str(value)) if _is_number(value) else Decimal(0)


def _share(part: Any, whole: Any) -> Decimal | str:
    """One-decimal percent of the total; blank when the total is zero."""
    total = _amount(whole)
    if total == 0:
        return ""
    return (_amount(part) / total * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def apply_report_view(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    layout: ViewLayout = "standard",
    group_col: int | None = None,
    hide_zero: bool = False,
    with_total: bool = True,
) -> tuple[list[str], list[tuple[Any, ...]], list[RowKind]]:
    """Return ``(columns, rows, kinds)`` for the chosen layout.

    ``kinds`` marks each output row as data, group header, sub-total or total so
    renderers can style them; label cells keep ``Total`` for legacy detection.
    """
    cols = list(columns)
    data = [tuple(row) for row in rows]
    sums = summable_columns(cols, data)
    if hide_zero and sums:
        data = [row for row in data if any(_is_number(row[i]) and row[i] != 0 for i in sums)]

    def total_row(source: Sequence[Sequence[Any]], label: str, width: int, idxs: list[int]) -> tuple[Any, ...]:
        out: list[Any] = [""] * width
        for i in idxs:
            out[i] = _sum(source, i)
        out[0] = label
        return tuple(out)

    if layout == "ranked" and sums:
        measure = sums[0]
        whole = _sum(data, measure)
        ordered_rows = sorted(
            enumerate(data),
            key=lambda item: (_amount(item[1][measure]), -item[0]),
            reverse=True,
        )
        out_cols = ["Rank", *cols, "Share %"]
        out_rows = [
            (rank, *row, _share(row[measure], whole))
            for rank, (_index, row) in enumerate(ordered_rows, start=1)
        ]
        out_kinds: list[RowKind] = ["data"] * len(out_rows)
        if with_total and out_rows:
            total: list[Any] = [""] * len(out_cols)
            total[0] = "Total"
            for i in sums:
                total[i + 1] = _sum(data, i)
            total[-1] = _share(whole, whole)
            out_rows.append(tuple(total))
            out_kinds.append("total")
        return out_cols, out_rows, out_kinds

    if layout == "standard" or group_col is None or not 0 <= group_col < len(cols):
        kinds: list[RowKind] = ["data"] * len(data)
        if with_total and sums and data:
            data.append(total_row(data, "Total", len(cols), sums))
            kinds.append("total")
        return cols, data, kinds

    groups: dict[str, list[tuple[Any, ...]]] = {}
    for row in data:
        groups.setdefault(_label(row[group_col]), []).append(row)
    ordered = sorted(groups.items(), key=lambda item: item[0].lower())

    if layout == "summary":
        out_cols = [cols[group_col], "Records", *(cols[i] for i in sums if i != group_col)]
        value_idxs = [i for i in sums if i != group_col]
        out_rows: list[tuple[Any, ...]] = [
            (name, len(members), *(_sum(members, i) for i in value_idxs)) for name, members in ordered
        ]
        out_kinds: list[RowKind] = ["data"] * len(out_rows)
        if with_total and out_rows:
            out_rows.append(("Total", len(data), *(_sum(data, i) for i in value_idxs)))
            out_kinds.append("total")
        return out_cols, out_rows, out_kinds

    if layout == "share":
        value_idxs = [i for i in sums if i != group_col]
        wholes = {i: _sum(data, i) for i in value_idxs}
        out_cols = [cols[group_col], "Records"]
        for i in value_idxs:
            out_cols += [cols[i], f"{cols[i]} %"]
        out_rows = []
        for name, members in ordered:
            cells: list[Any] = [name, len(members)]
            for i in value_idxs:
                amount = _sum(members, i)
                cells += [amount, _share(amount, wholes[i])]
            out_rows.append(tuple(cells))
        out_kinds = ["data"] * len(out_rows)
        if with_total and out_rows:
            total_cells: list[Any] = ["Total", len(data)]
            for i in value_idxs:
                total_cells += [wholes[i], _share(wholes[i], wholes[i])]
            out_rows.append(tuple(total_cells))
            out_kinds.append("total")
        return out_cols, out_rows, out_kinds

    out_rows = []
    out_kinds = []
    width = len(cols)
    for name, members in ordered:
        header: list[Any] = [""] * width
        header[0] = f"{cols[group_col]}: {name} ({len(members)})"
        out_rows.append(tuple(header))
        out_kinds.append("group")
        out_rows.extend(members)
        out_kinds.extend(["data"] * len(members))
        if sums:
            out_rows.append(total_row(members, f"Sub-total - {name}", width, sums))
            out_kinds.append("subtotal")
    if with_total and data and sums:
        out_rows.append(total_row(data, "Total", width, sums))
        out_kinds.append("total")
    return cols, out_rows, out_kinds
