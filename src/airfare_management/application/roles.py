"""Custom roles: SAP-style screen/report ACL (Read / Write / Delete) over built-in bases.

Built-in roles remain the ceiling. Custom roles grant an ACL of screens and reports with
activities ``read`` | ``write`` | ``delete`` (SAP ACTVT 03 / 01+02 / 06).

Effective access:
- **Grants** = union of built-ins (direct + custom bases).
- **ACL** = union of custom screen/report ACLs (legacy denied_modules synthesize full RWD
  for remaining screens). Empty ACL means no ACL gate (built-in-only users).
- **Denies** = modules with no screen that has ``read`` (derived) ∪ legacy denied_modules.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

BUILTIN_ROLES: dict[str, tuple[str, str]] = {
    "SYSTEM_ADMIN": (
        "System Admin",
        "Everything, including users, roles, settings, backups, WhatsApp setup and AI repairs.",
    ),
    "HR_MANAGER": (
        "HR Manager",
        "Employees, opening balances, allocation, HR letters, attendance and ESS approvals.",
    ),
    "FINANCE_MANAGER": (
        "Finance Manager",
        "Loans and EMI, finance ledger, reports, payroll export and audit views.",
    ),
    "EMPLOYEE": ("Employee", "Self-service only: own requests and balances."),
}

ROLE_ALIASES: dict[str, str] = {
    "admin": "SYSTEM_ADMIN",
    "hr": "HR_MANAGER",
    "manager": "HR_MANAGER",
    "finance": "FINANCE_MANAGER",
    "auditor": "FINANCE_MANAGER",
}

ROLE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,39}$")

Activity = Literal["read", "write", "delete"]
ACTIVITIES: frozenset[str] = frozenset({"read", "write", "delete"})
ALL_ACTIVITIES: tuple[str, ...] = ("read", "write", "delete")

# SAP PFCG-style delivered templates: copy-and-tailor into custom role_definitions.
ROLE_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "hr_desk",
        "name": "HR Desk",
        "description": "Day-to-day HR: people, allocation, ESS approvals — no finance ledger or user admin.",
        "base_roles": ["HR_MANAGER"],
        "denied_modules": ["finance", "users", "admin", "commissions"],
    },
    {
        "id": "finance_desk",
        "name": "Finance Desk",
        "description": "Loans, ledger, reports and commissions — no employee master edits or user admin.",
        "base_roles": ["FINANCE_MANAGER"],
        "denied_modules": ["employees", "users", "admin", "hr_documents", "time_tracking"],
    },
    {
        "id": "auditor_read",
        "name": "Auditor (read-heavy)",
        "description": "Finance manager base with admin tools denied; suited to review and export.",
        "base_roles": ["FINANCE_MANAGER"],
        "denied_modules": ["admin", "users", "settings", "ai"],
    },
    {
        "id": "ticket_issuer",
        "name": "Ticket Issuer",
        "description": "Allocation and ESS desk without loans, finance ledger or platform admin.",
        "base_roles": ["HR_MANAGER"],
        "denied_modules": [
            "loans",
            "finance",
            "commissions",
            "users",
            "admin",
            "settings",
            "opening_balances",
        ],
    },
)


@dataclass(frozen=True, slots=True)
class Module:
    """A deniable slice of the application: API groups plus the screens that use them."""

    id: str
    label: str
    api_groups: tuple[str, ...]
    screens: tuple[str, ...]


MODULES: tuple[Module, ...] = (
    Module("employees", "Employees", ("employees",), ("/employees",)),
    Module(
        "allocation",
        "Air ticket allocation",
        ("allocations", "tickets", "pending-tickets", "leave"),
        ("/allocation",),
    ),
    Module("opening_balances", "Opening balances", ("opening-balances",), ("/opening-balances",)),
    Module(
        "entitlement",
        "Entitlement engine and rates",
        ("entitlement", "entitlements", "entitlement-rates"),
        (
            "/rates",
            "/entitlement/accounts",
            "/entitlement/rules",
            "/entitlement/reconcile",
            "/entitlement/year-end",
            "/entitlement/payroll-export",
        ),
    ),
    Module("loans", "Loans and EMI", ("loans",), ("/loans",)),
    Module("commissions", "Commissions", ("commissions",), ("/commissions",)),
    Module("finance", "Finance ledger", ("finance", "gl"), ("/finance",)),
    Module("reports", "Reports and designer", ("reports", "report-templates", "crystal"), ("/reports",)),
    Module(
        "hr_documents",
        "HR letters and forms",
        ("documents", "hr-lifecycle"),
        (
            "/offer-letters",
            "/contracts",
            "/warning-letters",
            "/salary-revisions",
            "/experience-certificates",
            "/relieving-certificates",
            "/disciplinary-notices",
            "/promotion-notices",
            "/mistake-fines",
            "/hr-forms",
        ),
    ),
    Module("time_tracking", "Time tracking", ("time-tracking",), ("/time-tracking",)),
    Module("ess", "Employee self-service", ("ess",), ("/ess",)),
    Module("ai", "AI insights", ("ai",), ("/ai-insights",)),
    Module("settings", "Settings", ("settings", "preferences"), ("/settings",)),
    Module("users", "Users and roles", ("users", "roles"), ("/users", "/roles")),
    Module("admin", "Backups, audit and data tools", ("admin", "audit"), ("/backups", "/audit")),
)
MODULE_IDS = frozenset(m.id for m in MODULES)
_GROUP_TO_MODULE = {group: m.id for m in MODULES for group in m.api_groups}
_SCREEN_TO_MODULE = {screen: m.id for m in MODULES for screen in m.screens}
ALL_SCREENS = frozenset(_SCREEN_TO_MODULE)
# Every signed-in user needs these regardless of role (own theme and language).
_CORE_PATHS = frozenset({"/v1/preferences/me"})

# Canonical report ids (must stay aligned with api.schemas.report.ReportName).
REPORT_IDS: frozenset[str] = frozenset(
    {
        "employee-master",
        "opening-balances",
        "entitlements",
        "entitlement-balance-summary",
        "ticket-register",
        "booking-register",
        "travel-summary",
        "ticket-cost",
        "ticket-standard",
        "loan-outstanding",
        "loan-statement",
        "loan-recovery-ledger",
        "commission-details",
        "commission-summary",
        "commission-bi",
        "liability-projections",
        "excess-recovery",
        "airfare-payable",
        "airfare-payable-summary",
        "airfare-payable-exceptions",
        "airfare-amount-balance",
        "hcm-attendance",
        "tt-latecomers",
        "tt-absences",
        "tt-missing-punch",
        "tt-employee-summary",
        "tt-department-summary",
        "tt-muster-roll",
        "tt-early-out",
        "tt-overtime",
        "tt-absence-pattern",
        "travel-spend-trend",
        "top-routes",
        "ticket-cost-anomalies",
        "travel-gap",
        "document-expiry",
        "headcount-summary",
        "service-milestones",
        "loan-arrears",
    }
)

REPORT_CATALOG: tuple[dict[str, str], ...] = (
    {"id": "ticket-standard", "label": "Ticket Standard"},
    {"id": "travel-summary", "label": "New Ticket (Pending)"},
    {"id": "ticket-register", "label": "Travel Summary"},
    {"id": "ticket-cost", "label": "Ticket Cost"},
    {"id": "travel-spend-trend", "label": "Travel Spend Trend"},
    {"id": "airfare-amount-balance", "label": "Airfare Amount Balance"},
    {"id": "employee-master", "label": "Employee Master"},
    {"id": "headcount-summary", "label": "Headcount & Diversity"},
    {"id": "document-expiry", "label": "Passport & Visa Expiry"},
    {"id": "service-milestones", "label": "Service Milestones"},
    {"id": "loan-outstanding", "label": "Loan Outstanding"},
    {"id": "loan-statement", "label": "Loan Statement"},
    {"id": "liability-projections", "label": "Liability Projections"},
    {"id": "commission-details", "label": "Commission Details"},
    {"id": "commission-summary", "label": "Commission Summary"},
    {"id": "commission-bi", "label": "Commission BI"},
    {"id": "hcm-attendance", "label": "HCM Attendance"},
    {"id": "tt-latecomers", "label": "Latecomers"},
    {"id": "tt-absences", "label": "Absences"},
    {"id": "tt-missing-punch", "label": "Missing Punch"},
    {"id": "tt-employee-summary", "label": "Employee Summary"},
    {"id": "tt-department-summary", "label": "Department Summary"},
    {"id": "tt-muster-roll", "label": "Muster Roll"},
    {"id": "tt-early-out", "label": "Early Out"},
    {"id": "tt-overtime", "label": "Overtime"},
    {"id": "tt-absence-pattern", "label": "Absence Pattern"},
)


def module_for_path(path: str) -> str | None:
    """Module an API path belongs to; None for core paths that can never be denied."""
    if path in _CORE_PATHS:
        return None
    parts = path.split("/")
    if len(parts) < 3 or parts[1] != "v1":
        return None
    return _GROUP_TO_MODULE.get(parts[2])


def module_for_screen(screen: str) -> str | None:
    return _SCREEN_TO_MODULE.get(screen)


def hidden_screens(deny: Iterable[str]) -> list[str]:
    denied = set(deny)
    return sorted(screen for m in MODULES if m.id in denied for screen in m.screens)


def hidden_screens_from_acl(acl: Mapping[str, Any] | None) -> list[str]:
    """Screens with no read grant when ACL is active."""
    if not acl or not acl.get("screens"):
        return []
    screens = acl.get("screens") or {}
    return sorted(s for s in ALL_SCREENS if "read" not in set(screens.get(s) or []))


def custom_roles(session: Session, *, active_only: bool = False) -> list[Any]:
    from airfare_management.infrastructure.ops_store_schema import RoleDefinitionRow

    query = select(RoleDefinitionRow).order_by(RoleDefinitionRow.name)
    if active_only:
        query = query.where(RoleDefinitionRow.active == True)  # noqa: E712 - MSSQL needs = 1
    return list(session.scalars(query))


def _normalize_acts(raw: Any) -> list[str]:
    acts = {str(a).lower() for a in (raw or []) if str(a).lower() in ACTIVITIES}
    if "write" in acts or "delete" in acts:
        acts.add("read")
    return [a for a in ALL_ACTIVITIES if a in acts]


def normalize_acl(
    screen_acl: Mapping[str, Any] | None,
    report_acl: Mapping[str, Any] | None,
) -> dict[str, dict[str, list[str]]]:
    """Validate and normalize ACL maps; drop unknown keys; enforce write/delete ⇒ read."""
    from airfare_management.domain.models import DomainError

    screens_out: dict[str, list[str]] = {}
    for key, acts in (screen_acl or {}).items():
        path = str(key)
        if path not in ALL_SCREENS:
            raise DomainError("validation_error", f"Unknown screen: {path}.")
        normalized = _normalize_acts(acts)
        if normalized:
            screens_out[path] = normalized

    reports_out: dict[str, list[str]] = {}
    for key, acts in (report_acl or {}).items():
        rid = str(key)
        if rid not in REPORT_IDS:
            raise DomainError("validation_error", f"Unknown report: {rid}.")
        normalized = _normalize_acts(acts)
        if normalized:
            reports_out[rid] = normalized

    # Any report grant implies workspace screen Read (SAP catalog → tile).
    if reports_out:
        screen_acts = set(screens_out.get("/reports") or [])
        screen_acts.add("read")
        screens_out["/reports"] = [a for a in ALL_ACTIVITIES if a in screen_acts]

    return {"screens": screens_out, "reports": reports_out}


def derive_denied_modules(screen_acl: Mapping[str, Iterable[str]]) -> list[str]:
    """Module is denied when none of its screens have read."""
    denied: list[str] = []
    for module in MODULES:
        if not any("read" in set(screen_acl.get(s) or []) for s in module.screens):
            denied.append(module.id)
    return denied


def acl_from_denied_modules(denied_modules: Iterable[str]) -> dict[str, dict[str, list[str]]]:
    """Legacy: full RWD on every screen/report outside denied modules."""
    denied = set(denied_modules) & MODULE_IDS
    screens = {
        s: list(ALL_ACTIVITIES)
        for m in MODULES
        if m.id not in denied
        for s in m.screens
    }
    reports: dict[str, list[str]] = {}
    if "reports" not in denied:
        reports = {rid: ["read"] for rid in sorted(REPORT_IDS)}
    return {"screens": screens, "reports": reports}


def merge_acl_union(*acls: Mapping[str, Any]) -> dict[str, dict[str, list[str]]]:
    screens: dict[str, set[str]] = {}
    reports: dict[str, set[str]] = {}
    for acl in acls:
        if not acl:
            continue
        for path, acts in (acl.get("screens") or {}).items():
            screens.setdefault(path, set()).update(_normalize_acts(acts))
        for rid, acts in (acl.get("reports") or {}).items():
            reports.setdefault(rid, set()).update(_normalize_acts(acts))
    return {
        "screens": {k: [a for a in ALL_ACTIVITIES if a in v] for k, v in sorted(screens.items())},
        "reports": {k: [a for a in ALL_ACTIVITIES if a in v] for k, v in sorted(reports.items())},
    }


def acl_payload(acl: Mapping[str, Any] | None) -> dict[str, dict[str, list[str]]] | None:
    """Compact JWT/me payload; None when ACL gate is inactive."""
    if not acl:
        return None
    screens = acl.get("screens") or {}
    reports = acl.get("reports") or {}
    if not screens and not reports:
        return None
    return {
        "screens": {k: list(v) for k, v in screens.items()},
        "reports": {k: list(v) for k, v in reports.items()},
    }


def acl_allows(acl: Mapping[str, Any] | None, *, kind: str, key: str, activity: str) -> bool:
    """True when ACL is inactive, or the object grants the activity."""
    if not acl or (not acl.get("screens") and not acl.get("reports")):
        return True
    bucket = acl.get("screens") if kind == "screen" else acl.get("reports")
    return activity in set((bucket or {}).get(key) or [])


def module_allows_activity(acl: Mapping[str, Any] | None, module_id: str, activity: str) -> bool:
    """API-group check: any screen in the module with the activity."""
    if not acl or not acl.get("screens"):
        return True
    module = next((m for m in MODULES if m.id == module_id), None)
    if module is None:
        return True
    screens = acl.get("screens") or {}
    return any(activity in set(screens.get(s) or []) for s in module.screens)


def activity_for_method(method: str) -> str:
    m = method.upper()
    if m in {"GET", "HEAD", "OPTIONS"}:
        return "read"
    if m == "DELETE":
        return "delete"
    return "write"


def row_acl(row: Any) -> dict[str, dict[str, list[str]]]:
    """ACL stored on a RoleDefinitionRow, synthesizing from denied_modules when empty."""
    screen_raw = getattr(row, "screen_acl", None) or {}
    report_raw = getattr(row, "report_acl", None) or {}
    if screen_raw or report_raw:
        # Already stored; still normalize activities without re-validating unknowns lightly
        screens = {str(k): _normalize_acts(v) for k, v in screen_raw.items() if str(k) in ALL_SCREENS}
        reports = {str(k): _normalize_acts(v) for k, v in report_raw.items() if str(k) in REPORT_IDS}
        return {"screens": screens, "reports": reports}
    return acl_from_denied_modules(row.denied_modules or [])


def effective_access(
    session: Session, codes: Iterable[str]
) -> tuple[set[str], frozenset[str], dict[str, dict[str, list[str]]] | None]:
    """Token roles, denied modules, and optional ACL for a user's assigned role codes."""
    assigned = {str(c) for c in codes}
    grants: set[str] = set()
    deny_union: set[str] = set()
    acl_parts: list[dict[str, dict[str, list[str]]]] = []
    has_custom = False

    for code in assigned:
        if code in BUILTIN_ROLES or code in ROLE_ALIASES:
            grants.add(ROLE_ALIASES.get(code, code))

    custom_codes = assigned - set(BUILTIN_ROLES) - set(ROLE_ALIASES)
    if custom_codes:
        for row in custom_roles(session, active_only=True):
            if row.code not in custom_codes:
                continue
            has_custom = True
            for base in row.base_roles or []:
                grants.add(ROLE_ALIASES.get(base, base))
            acl = row_acl(row)
            acl_parts.append(acl)
            deny_union.update(derive_denied_modules(acl.get("screens") or {}))
            deny_union.update(set(row.denied_modules or []) & MODULE_IDS)

    token_roles = set(assigned) | grants
    acl = merge_acl_union(*acl_parts) if has_custom else None
    if acl is not None and not acl.get("screens") and not acl.get("reports"):
        acl = None
    return token_roles, frozenset(deny_union & MODULE_IDS), acl


def validate_role_codes(session: Session, codes: Iterable[str]) -> None:
    from airfare_management.domain.models import DomainError

    known = set(BUILTIN_ROLES) | {row.code for row in custom_roles(session, active_only=True)}
    unknown = sorted(set(codes) - known)
    if unknown:
        raise DomainError("validation_error", f"Unknown or inactive role: {', '.join(unknown)}.")


def _route_roles(route: Any) -> set[str] | None:
    """Built-in roles a route accepts; None when any signed-in user may call it."""
    allowed: set[str] | None = None
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        stack.extend(dep.dependencies)
        call = dep.call
        if not getattr(call, "__qualname__", "").endswith("authorized.<locals>.dependency"):
            continue
        roles = inspect.getclosurevars(call).nonlocals.get("roles") or ()
        mapped = {ROLE_ALIASES.get(r, r) for r in roles}
        allowed = mapped if allowed is None else allowed & mapped
    return allowed


def access_matrix(routes: Iterable[tuple[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per module: endpoint count and how many of them each built-in role may call."""
    matrix: dict[str, dict[str, Any]] = {
        m.id: {"total": 0, "roles": dict.fromkeys(BUILTIN_ROLES, 0)} for m in MODULES
    }
    seen: set[tuple[str, str]] = set()
    for path, route in routes:
        module = module_for_path(path)
        if module is None:
            continue
        key = (path, ",".join(sorted(route.methods)))
        if key in seen:
            continue
        seen.add(key)
        allowed = _route_roles(route)
        cell = matrix[module]
        cell["total"] += 1
        for role in BUILTIN_ROLES:
            if allowed is None or role in allowed:
                cell["roles"][role] += 1
    return matrix


def role_access(matrix: dict[str, dict[str, Any]], base_roles: Iterable[str], deny: Iterable[str]) -> dict[str, int]:
    """Endpoints per module reachable by a custom role (best base role, minus denied modules)."""
    bases = list(base_roles)
    denied = set(deny)
    return {
        module: 0 if module in denied else max((cell["roles"].get(r, 0) for r in bases), default=0)
        for module, cell in matrix.items()
    }


def role_templates() -> list[dict[str, Any]]:
    """Delivered job templates for Create-from-template on the Roles page."""
    out: list[dict[str, Any]] = []
    for item in ROLE_TEMPLATES:
        acl = acl_from_denied_modules(item["denied_modules"])
        out.append(
            {
                "id": item["id"],
                "name": item["name"],
                "description": item["description"],
                "base_roles": list(item["base_roles"]),
                "denied_modules": list(item["denied_modules"]),
                "screen_acl": acl["screens"],
                "report_acl": acl["reports"],
            }
        )
    return out
