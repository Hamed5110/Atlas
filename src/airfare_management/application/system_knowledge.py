"""Live system facts for the local AI: screens, API catalog, settings, lookups, companies, counts.

Each source is plain markdown keyed "system/<name>"; the help library re-chunks a source only
when its text changes, so live settings and record counts stay current at every sync.
Employee-level data is deliberately excluded — the agent's schema-gated SQL tools cover that.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from airfare_management.application.help_knowledge import APP_ROOT
from airfare_management.infrastructure.schema import CompanyRow, LookupRow, PreferenceRow

# Installed layout ships messages.ts under the app root; development reads the frontend checkout.
_MESSAGES_CANDIDATES = (
    APP_ROOT / "data" / "i18n" / "messages.ts",
    APP_ROOT.parent / "Airfare_Allowance" / "atlas-next" / "lib" / "i18n" / "messages.ts",
)
MESSAGES_TS = next((p for p in _MESSAGES_CANDIDATES if p.is_file()), _MESSAGES_CANDIDATES[-1])
_SECRET_KEY = re.compile(r"(?i)(secret|password|token|api[_-]?key|apikey|private)")
_SNAPSHOT_TABLES = (
    ("employees", "Employees"),
    ("companies", "Companies"),
    ("opening_balances", "Opening balances"),
    ("entitlement_rates", "Entitlement rates"),
    ("tickets", "Tickets"),
    ("loans", "Loans"),
    ("ess_requests", "ESS requests"),
    ("documents", "HR documents"),
    ("users", "User accounts"),
)

RouteInfo = tuple[str, str, str]


def iter_api_routes(routes: Any, prefix: str = "") -> Any:
    """Yield (full_path, APIRoute) including routes inside included routers.

    FastAPI 0.14x keeps included routers as wrapper objects in ``app.routes``
    rather than copying their routes, so a flat scan misses most of the API.
    """
    from fastapi.routing import APIRoute

    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
            continue
        inner = getattr(route, "original_router", None)
        if inner is not None:
            context = getattr(route, "include_context", None)
            yield from iter_api_routes(inner.routes, prefix + getattr(context, "prefix", ""))


def route_catalog(app: Any) -> list[RouteInfo]:
    """(methods, path, summary) for every /v1 API route of a FastAPI app."""
    out: set[RouteInfo] = set()
    for path, route in iter_api_routes(app.routes):
        if not path.startswith("/v1/"):
            continue
        doc = (route.endpoint.__doc__ or "").strip().splitlines()
        summary = route.summary or (doc[0] if doc else route.name.replace("_", " "))
        methods = ",".join(sorted(m for m in route.methods if m != "HEAD"))
        out.add((methods, path, summary))
    return sorted(out, key=lambda r: (r[1], r[0]))


def _screens_doc(messages_path: Path) -> str | None:
    if not messages_path.is_file():
        return None
    source = messages_path.read_text(encoding="utf-8")
    english = source.split("const ar", 1)[0]
    pairs = dict(re.findall(r'"((?:page|nav)\.[\w.]+)":\s*"((?:[^"\\]|\\.)*)"', english))
    pages: dict[str, dict[str, str]] = defaultdict(dict)
    for key, value in pairs.items():
        match = re.fullmatch(r"page\.([\w.]+)\.(title|subtitle)", key)
        if match:
            pages[match.group(1)][match.group(2)] = value
    lines = ["# Screens and menu", "", "Every screen in ATLAS HCM with what it is for.", ""]
    for page_id in sorted(pages):
        info = pages[page_id]
        if info.get("title"):
            lines.append(f"- **{info['title']}**: {info.get('subtitle', '')}".rstrip(": "))
    menu = [v for k, v in pairs.items() if k.startswith("nav.") and not k.startswith("nav.section.")]
    if menu:
        lines += ["", "## Menu items", "", ", ".join(menu)]
    return "\n".join(lines)


def _api_docs(routes: list[RouteInfo]) -> list[tuple[str, str]]:
    groups: dict[str, list[RouteInfo]] = defaultdict(list)
    for route in routes:
        parts = route[1].split("/")
        groups[parts[2] if len(parts) > 2 else "root"].append(route)
    docs = []
    for group, items in sorted(groups.items()):
        lines = [f"# API: {group}", "", f"Endpoints of the ATLAS HCM API under /v1/{group}.", ""]
        lines += [f"- {methods} {path} — {summary}" for methods, path, summary in items]
        docs.append((f"system/api/{group}", "\n".join(lines)))
    return docs


def _settings_doc(session: Session) -> str:
    rows = session.scalars(
        select(PreferenceRow)
        .where(PreferenceRow.scope_type == "global", PreferenceRow.deleted_at.is_(None))
        .order_by(PreferenceRow.preference_key)
    ).all()
    lines = [
        "# Current company settings",
        "",
        "Live values from Settings (company-wide defaults). Users may override some for themselves.",
        "",
    ]
    for row in rows:
        if _SECRET_KEY.search(row.preference_key):
            continue
        value = row.value if isinstance(row.value, str) else json.dumps(row.value, default=str, ensure_ascii=False)
        label = row.preference_key.replace("_", " ").replace(".", " ")
        lines.append(f"- {label} ({row.preference_key}) is currently set to: {value[:200]}")
    return "\n".join(lines)


def _lookups_doc(session: Session) -> str:
    rows = session.execute(
        select(LookupRow.lookup_type, LookupRow.name)
        .where(LookupRow.deleted_at.is_(None), LookupRow.active == True)  # noqa: E712 — MSSQL rejects IS 1 from .is_(True)
        .order_by(LookupRow.lookup_type, LookupRow.name)
    ).all()
    grouped: dict[str, list[str]] = defaultdict(list)
    for lookup_type, name in rows:
        grouped[lookup_type].append(name)
    lines = ["# Lookup lists", "", "Drop-down values maintained on the Lookups screen.", ""]
    for lookup_type, names in grouped.items():
        more = f" (+{len(names) - 60} more)" if len(names) > 60 else ""
        lines.append(f"- **{lookup_type}**: {', '.join(names[:60])}{more}")
    return "\n".join(lines)


def _companies_doc(session: Session) -> str:
    rows = session.execute(
        select(CompanyRow.code, CompanyRow.name, CompanyRow.currency).order_by(CompanyRow.code)
    ).all()
    lines = ["# Companies", "", "Companies configured in ATLAS HCM (Settings → Company profile).", ""]
    lines += [f"- {code} — {name} ({currency})" for code, name, currency in rows]
    return "\n".join(lines)


def _snapshot_doc(session: Session) -> str:
    lines = ["# System snapshot", "", "Record counts in the MSSQL database at the last sync.", ""]
    for table, label in _SNAPSHOT_TABLES:
        try:
            with session.begin_nested():
                count = session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()  # noqa: S608
        except Exception:  # noqa: BLE001
            continue
        lines.append(f"- {label}: {int(count or 0)}")
    return "\n".join(lines)


def _shift_line(shift: Any) -> str:
    kind = "Route shift (R)" if shift.shift_type == "route" else "Regular shift"
    parts = [f"- {shift.code} — {shift.name}: {shift.start_time[:5]} to {shift.end_time[:5]}, {kind}"]
    if shift.is_overnight:
        parts.append("overnight")
    if shift.weekly_off_days:
        parts.append(f"weekly off {shift.weekly_off_days}")
    if shift.ot_enabled:
        cap = f", max {shift.ot_max_minutes} min/day" if shift.ot_max_minutes else ""
        parts.append(f"overtime on (counts from {shift.ot_min_minutes} min{cap})")
    if not shift.is_active:
        parts.append("inactive")
    return ", ".join(parts)


def _time_tracking_doc(session: Session) -> str:
    from airfare_management.application.tt_wa_text_report import build_manager_index
    from airfare_management.infrastructure.schema import EmployeeRow
    from airfare_management.infrastructure.time_tracking_schema import (
        TtCompanyAlertSettingsRow,
        TtEmployeeShiftRow,
        TtShiftRow,
    )

    lines = [
        "# Time tracking live setup",
        "",
        "Current attendance rules, shifts and WhatsApp alert setup per company (Time Tracking screen).",
    ]
    for company in session.scalars(select(CompanyRow).order_by(CompanyRow.code)):
        settings = session.scalar(
            select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company.id)
        )
        shifts = session.scalars(
            select(TtShiftRow)
            .where(TtShiftRow.company_id == company.id, TtShiftRow.deleted_at.is_(None))
            .order_by(TtShiftRow.code)
        ).all()
        assigned = session.scalar(
            select(func.count(func.distinct(TtEmployeeShiftRow.employee_id))).where(
                TtEmployeeShiftRow.company_id == company.id, TtEmployeeShiftRow.deleted_at.is_(None)
            )
        )
        if not shifts and settings is None:
            continue
        late_after = settings.late_after_minutes if settings else 15
        lines += [
            "",
            f"## {company.name}",
            f"- Late rule: an employee is late when the first punch is more than {late_after} minutes after"
            " the shift start time (counted from the start, same for every shift).",
            f"- WhatsApp HR number: {'set' if settings and settings.hr_whatsapp else 'not set'}; escalation number:"
            f" {'set' if settings and settings.escalation_whatsapp else 'not set'}; time zone"
            f" {settings.timezone if settings else 'Asia/Bahrain'}.",
            f"- Employees with a shift assigned: {int(assigned or 0)}.",
        ]
        employees = session.scalars(
            select(EmployeeRow).where(
                EmployeeRow.company_id == company.id,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            )
        ).all()
        if employees:
            index = build_manager_index(session, company.id)
            managers: dict[str, bool] = {}
            no_manager = 0
            for emp in employees:
                name, mgr = index.lookup(emp)
                if not name:
                    no_manager += 1
                    continue
                managers[name] = managers.get(name, False) or bool(mgr is not None and mgr.whatsapp_mobile)
            with_wa = sum(managers.values())
            lines.append(
                f"- Reporting managers: {len(managers)}, of which {with_wa} have a WhatsApp number"
                f" ({len(managers) - with_wa} missing). Employees with no 'Reporting to': {no_manager}."
            )
        if shifts:
            lines += ["", "Shifts:", *(_shift_line(s) for s in shifts)]
    return "\n".join(lines)


def build_system_sources(
    session: Session,
    *,
    routes: list[RouteInfo] | None = None,
    messages_path: Path = MESSAGES_TS,
) -> list[tuple[str, str]]:
    """All live system sources as (label, markdown)."""
    from airfare_management.ai_agent.ui_knowledge import build_screen_sources

    sources: list[tuple[str, str]] = []
    screens = _screens_doc(messages_path)
    if screens:
        sources.append(("system/screens", screens))
    try:
        sources += build_screen_sources(messages_path.parents[2], messages_path)
    except Exception:  # noqa: BLE001
        pass
    if routes:
        sources += _api_docs(routes)
    for label, builder in (
        ("system/settings", _settings_doc),
        ("system/lookups", _lookups_doc),
        ("system/companies", _companies_doc),
        ("system/snapshot", _snapshot_doc),
        ("system/time-tracking", _time_tracking_doc),
    ):
        try:
            with session.begin_nested():
                sources.append((label, builder(session)))
        except Exception:  # noqa: BLE001
            continue
    return sources
