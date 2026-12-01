"""Custom roles: list with permission matrix, create, update, delete (admin only)."""

import re
from collections import Counter
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.application.roles import (
    BUILTIN_ROLES,
    MODULE_IDS,
    MODULES,
    REPORT_CATALOG,
    REPORT_IDS,
    ROLE_ALIASES,
    ROLE_CODE,
    access_matrix,
    acl_from_denied_modules,
    custom_roles,
    derive_denied_modules,
    normalize_acl,
    role_access,
    role_templates,
    row_acl,
)
from airfare_management.application.system_knowledge import iter_api_routes
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import AuditRow
from airfare_management.infrastructure.ops_store_schema import RoleDefinitionRow
from airfare_management.infrastructure.schema import UserRow


def _iam_role_audit(
    session: Session,
    *,
    actor_id: str,
    action: str,
    code: str,
    changes: dict[str, Any],
) -> None:
    session.add(
        AuditRow(
            occurred_at=datetime.now(UTC),
            actor_id=actor_id,
            action=action,
            entity_type="role",
            entity_id=code,
            changes=changes,
        )
    )


BuiltinRole = Literal["SYSTEM_ADMIN", "HR_MANAGER", "FINANCE_MANAGER", "EMPLOYEE"]


class RoleCreate(BaseModel):
    """New custom role: base built-ins plus screen/report ACL (or legacy denied_modules)."""

    name: str = Field(min_length=2, max_length=120)
    code: str | None = Field(default=None, max_length=40)
    description: str = Field(default="", max_length=400)
    base_roles: set[BuiltinRole] = Field(min_length=1)
    denied_modules: set[str] = Field(default_factory=set)
    screen_acl: dict[str, list[str]] | None = None
    report_acl: dict[str, list[str]] | None = None
    active: bool = True


class RoleUpdate(BaseModel):
    """Partial custom role update."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    base_roles: set[BuiltinRole] | None = Field(default=None, min_length=1)
    denied_modules: set[str] | None = None
    screen_acl: dict[str, list[str]] | None = None
    report_acl: dict[str, list[str]] | None = None
    active: bool | None = None


def _code_from_name(name: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^A-Z0-9]", "_", name.upper())).strip("_")[:40]


def _check_modules(modules: set[str]) -> None:
    unknown = sorted(modules - MODULE_IDS)
    if unknown:
        raise DomainError("validation_error", f"Unknown module: {', '.join(unknown)}.")


def _resolve_acl(payload_screen: Any, payload_report: Any, denied: set[str]) -> dict[str, Any]:
    if payload_screen is not None or payload_report is not None:
        return normalize_acl(payload_screen or {}, payload_report or {})
    _check_modules(denied)
    return acl_from_denied_modules(denied)


def _user_counts(session: Session) -> Counter[str]:
    counts: Counter[str] = Counter()
    for roles in session.scalars(select(UserRow.roles).where(UserRow.deleted_at.is_(None))):
        counts.update(set(roles or []))
    return counts


def create_roles_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
    app_routes: Callable[[], Any],
) -> APIRouter:
    """Wire custom-role endpoints; the matrix is computed from the live API routes."""
    router = APIRouter(tags=["roles"])
    admin = authorized("admin")
    matrix_cache: dict[str, Any] = {}

    def matrix() -> dict[str, dict[str, Any]]:
        if "value" not in matrix_cache:
            matrix_cache["value"] = access_matrix(iter_api_routes(app_routes()))
        return matrix_cache["value"]

    def serialize(row: RoleDefinitionRow, counts: Counter[str]) -> dict[str, Any]:
        acl = row_acl(row)
        return {
            "code": row.code,
            "name": row.name,
            "description": row.description,
            "base_roles": sorted(row.base_roles or []),
            "denied_modules": sorted(row.denied_modules or []),
            "screen_acl": acl.get("screens") or {},
            "report_acl": acl.get("reports") or {},
            "active": row.active,
            "users": counts.get(row.code, 0),
            "builtin": False,
            "access": role_access(matrix(), row.base_roles or [], row.denied_modules or []),
            "updated_at": row.updated_at,
        }

    @router.get("/v1/roles")
    def list_roles(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(admin)],
    ) -> dict[str, Any]:
        """Built-in and custom roles with the module access matrix and ACL catalogs."""
        counts = _user_counts(session)
        grid = matrix()
        builtin = [
            {
                "code": code,
                "name": name,
                "description": description,
                "users": counts.get(code, 0)
                + sum(n for alias, n in counts.items() if ROLE_ALIASES.get(alias) == code),
                "builtin": True,
                "access": {module: cell["roles"][code] for module, cell in grid.items()},
                "screen_acl": {s: ["read", "write", "delete"] for m in MODULES for s in m.screens},
                "report_acl": {rid: ["read", "write", "delete"] for rid in sorted(REPORT_IDS)},
            }
            for code, (name, description) in BUILTIN_ROLES.items()
        ]
        return {
            "builtin": builtin,
            "custom": [serialize(row, counts) for row in custom_roles(session)],
            "templates": role_templates(),
            "modules": [
                {
                    "id": m.id,
                    "label": m.label,
                    "screens": list(m.screens),
                    "endpoints": grid[m.id]["total"],
                }
                for m in MODULES
            ],
            "reports": list(REPORT_CATALOG),
            "activities": ["read", "write", "delete"],
        }

    @router.post("/v1/roles", status_code=201)
    def create_role(
        payload: RoleCreate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(admin)],
    ) -> dict[str, Any]:
        """Create a custom role with screen/report ACL (SAP ACTVT-style)."""
        code = (payload.code or _code_from_name(payload.name)).upper()
        if not ROLE_CODE.fullmatch(code):
            raise DomainError(
                "validation_error",
                "Role code must start with a letter and use 3-40 capital letters, digits or _.",
            )
        if code in BUILTIN_ROLES or code.lower() in ROLE_ALIASES:
            raise DomainError("validation_error", f"{code} is a built-in role; choose another code.")
        if session.get(RoleDefinitionRow, code) is not None:
            raise DomainError("stale_version", f"A role with code {code} already exists.")
        acl = _resolve_acl(payload.screen_acl, payload.report_acl, payload.denied_modules)
        denied = derive_denied_modules(acl.get("screens") or {})
        row = RoleDefinitionRow(
            code=code,
            name=payload.name.strip(),
            description=payload.description.strip(),
            base_roles=sorted(payload.base_roles),
            denied_modules=denied,
            screen_acl=acl.get("screens") or {},
            report_acl=acl.get("reports") or {},
            active=payload.active,
            created_by=str(claims.subject),
            updated_by=str(claims.subject),
        )
        session.add(row)
        _iam_role_audit(
            session,
            actor_id=str(claims.subject),
            action="create",
            code=code,
            changes={
                "name": {"old": None, "new": row.name},
                "base_roles": {"old": None, "new": row.base_roles},
                "denied_modules": {"old": None, "new": row.denied_modules},
                "screen_acl": {"old": None, "new": row.screen_acl},
                "report_acl": {"old": None, "new": row.report_acl},
            },
        )
        session.flush()
        return serialize(row, Counter())

    @router.put("/v1/roles/{code}")
    def update_role(
        code: str,
        payload: RoleUpdate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(admin)],
    ) -> dict[str, Any]:
        """Change a custom role; holders get the new access at their next sign-in or token refresh."""
        row = session.get(RoleDefinitionRow, code.upper())
        if row is None:
            raise DomainError("not_found", "Role not found.")
        before = {
            "name": row.name,
            "base_roles": list(row.base_roles or []),
            "denied_modules": list(row.denied_modules or []),
            "screen_acl": dict(getattr(row, "screen_acl", None) or {}),
            "report_acl": dict(getattr(row, "report_acl", None) or {}),
            "active": row.active,
        }
        data = payload.model_dump(exclude_unset=True)
        if (
            "screen_acl" in data
            or "report_acl" in data
            or data.get("denied_modules") is not None
        ):
            acl = _resolve_acl(
                data["screen_acl"] if "screen_acl" in data else (row.screen_acl or {}),
                data["report_acl"] if "report_acl" in data else (row.report_acl or {}),
                set(data["denied_modules"])
                if data.get("denied_modules") is not None
                else set(row.denied_modules or []),
            )
            # When only denied_modules sent (legacy UI), rebuild from denies.
            if (
                "screen_acl" not in data
                and "report_acl" not in data
                and data.get("denied_modules") is not None
            ):
                acl = acl_from_denied_modules(data["denied_modules"])
            row.screen_acl = acl.get("screens") or {}
            row.report_acl = acl.get("reports") or {}
            row.denied_modules = derive_denied_modules(row.screen_acl)
        if data.get("base_roles") is not None:
            row.base_roles = sorted(data["base_roles"])
        if data.get("name") is not None:
            row.name = data["name"].strip()
        if data.get("description") is not None:
            row.description = data["description"].strip()
        if data.get("active") is not None:
            row.active = data["active"]
        row.updated_by = str(claims.subject)
        after = {
            "name": row.name,
            "base_roles": list(row.base_roles or []),
            "denied_modules": list(row.denied_modules or []),
            "screen_acl": dict(row.screen_acl or {}),
            "report_acl": dict(row.report_acl or {}),
            "active": row.active,
        }
        changes = {
            key: {"old": before[key], "new": after[key]}
            for key in before
            if before[key] != after[key]
        }
        if changes:
            _iam_role_audit(
                session,
                actor_id=str(claims.subject),
                action="update",
                code=row.code,
                changes=changes,
            )
        session.flush()
        return serialize(row, _user_counts(session))

    @router.delete("/v1/roles/{code}", status_code=204)
    def delete_role(
        code: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(admin)],
    ) -> Response:
        """Delete an unassigned custom role."""
        row = session.get(RoleDefinitionRow, code.upper())
        if row is None:
            raise DomainError("not_found", "Role not found.")
        holders = _user_counts(session).get(row.code, 0)
        if holders:
            raise DomainError(
                "stale_version",
                f"{holders} user(s) still have this role. Remove it from them first, or deactivate it.",
            )
        _iam_role_audit(
            session,
            actor_id=str(claims.subject),
            action="delete",
            code=row.code,
            changes={
                "name": {"old": row.name, "new": None},
                "base_roles": {"old": list(row.base_roles or []), "new": None},
            },
        )
        session.delete(row)
        session.flush()
        return Response(status_code=204)

    return router
