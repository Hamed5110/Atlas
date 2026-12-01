"""Segregation of duties helpers (SAP-style maker/checker lite)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.schema import UserRow

_ADMIN_TOKENS = frozenset({"SYSTEM_ADMIN", "admin"})


def actor_employee_id(session: Session, user_id: str | UUID) -> UUID | None:
    """Linked employee for the signed-in user, if any."""
    user = session.get(UserRow, str(user_id))
    if user is None or user.deleted_at is not None:
        return None
    return user.employee_id


def forbid_self_approval(
    session: Session,
    *,
    actor_user_id: str | UUID,
    subject_employee_id: UUID | str | None,
    action: str = "approve",
) -> None:
    """Block approving/acting on your own employee record (SOD)."""
    if subject_employee_id is None:
        return
    mine = actor_employee_id(session, actor_user_id)
    if mine is None:
        return
    if str(mine) == str(subject_employee_id):
        raise DomainError(
            "sod_self_action",
            f"You cannot {action} your own record (segregation of duties).",
        )


def assert_not_last_admin(
    session: Session,
    *,
    target_user_id: str,
    new_roles: list[str] | None = None,
    deactivating: bool = False,
    deleting: bool = False,
) -> None:
    """Keep at least one active System Admin / admin user."""
    target = session.get(UserRow, target_user_id)
    if target is None or target.deleted_at is not None:
        return

    def is_admin_roles(roles: Any) -> bool:
        return bool(set(roles or []) & _ADMIN_TOKENS)

    if not is_admin_roles(target.roles):
        # Target is not currently an admin — removing them cannot drop the last admin.
        if new_roles is None:
            return

    admins = [
        row
        for row in session.scalars(
            select(UserRow).where(
                UserRow.deleted_at.is_(None),
                UserRow.active == True,  # noqa: E712
            )
        ).all()
        if is_admin_roles(row.roles)
    ]
    if len(admins) > 1:
        return

    sole = admins[0] if admins else None
    if sole is None or sole.id != target.id:
        return

    losing_admin = False
    if deleting or deactivating:
        losing_admin = True
    elif new_roles is not None and not is_admin_roles(new_roles):
        losing_admin = True
    if losing_admin:
        raise DomainError(
            "last_admin",
            "Cannot remove or demote the last System Admin. Assign another admin first.",
        )
