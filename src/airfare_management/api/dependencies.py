"""Shared FastAPI dependency helpers."""

from collections.abc import Callable, Generator, Sequence
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from airfare_management.application.roles import (
    ROLE_ALIASES,
    activity_for_method,
    module_allows_activity,
    module_for_path,
)
from airfare_management.config import Settings
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import actor_context, session_context
from airfare_management.infrastructure.security import decode_access_token, require_roles


class Claims(BaseModel):
    """Validated access-token claims."""

    subject: UUID
    roles: set[str]
    username: str | None = None
    deny: frozenset[str] = frozenset()
    acl: dict[str, Any] | None = None


def require_acl(
    claims: Claims,
    *,
    screen: str | None = None,
    report: str | None = None,
    activity: str,
) -> None:
    """SAP-style activity check against JWT ACL (no-op when ACL gate is inactive)."""
    from airfare_management.application.roles import acl_allows

    if not claims.acl:
        return
    if report is not None:
        if not acl_allows(claims.acl, kind="report", key=report, activity=activity):
            raise DomainError(
                "forbidden",
                f"Your role does not allow {activity} on report '{report}'.",
            )
        return
    if screen is not None:
        if not acl_allows(claims.acl, kind="screen", key=screen, activity=activity):
            raise DomainError(
                "forbidden",
                f"Your role does not allow {activity} on this screen.",
            )


def build_database(sessions: object) -> Callable[[], Generator[Session, None, None]]:
    """Return a request-scoped SQLAlchemy session dependency."""

    def database() -> Generator[Session, None, None]:
        with sessions() as session:  # type: ignore[operator]
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    return database


def build_authenticated(config: Settings) -> Callable[..., Claims]:
    """Return a Bearer-token authentication dependency."""

    def authenticated(
        request: Request, authorization: Annotated[str | None, Header()] = None
    ) -> Claims:
        if not authorization or not authorization.startswith("Bearer "):
            raise DomainError("invalid_token", "A Bearer access token is required.")
        payload = decode_access_token(authorization[7:], config)
        try:
            subject = UUID(payload["sub"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DomainError("invalid_token", "Access token subject is invalid.") from exc
        raw_acl = payload.get("acl")
        acl = raw_acl if isinstance(raw_acl, dict) else None
        claims = Claims(
            subject=subject,
            roles=set(payload.get("roles", ())),
            username=payload.get("username"),
            deny=frozenset(payload.get("deny", ())),
            acl=acl,
        )
        module = module_for_path(request.url.path)
        if claims.deny and module in claims.deny:
            raise DomainError("forbidden", "Your role does not include this module.")
        # Module-level ACL gate for API groups (screen RWD aggregated per module).
        # Report detail paths enforce per-report ACL in the reports router.
        if (
            claims.acl
            and module
            and module != "reports"
            and not module_allows_activity(claims.acl, module, activity_for_method(request.method))
        ):
            raise DomainError(
                "forbidden",
                f"Your role does not allow {activity_for_method(request.method)} on this module.",
            )
        actor_context.set(str(claims.subject))
        session_context.set(payload.get("session_id"))
        return claims

    return authenticated


def has_role(claims: Claims, roles: Sequence[str]) -> bool:
    """Same rule as ``authorized(*roles)``, as a yes/no answer."""
    allowed = set(roles) | {ROLE_ALIASES[role] for role in roles if role in ROLE_ALIASES}
    try:
        require_roles(claims.model_dump(), allowed)
    except Exception:  # noqa: BLE001
        return False
    return True


def build_authorized(
    authenticated: Callable[..., Claims],
) -> Callable[..., Callable[[Claims], Claims]]:
    """Return a role-checking dependency factory."""

    def authorized(*roles: str) -> Callable[[Claims], Claims]:
        def dependency(claims: Annotated[Claims, Depends(authenticated)]) -> Claims:
            allowed = set(roles) | {ROLE_ALIASES[role] for role in roles if role in ROLE_ALIASES}
            require_roles(claims.model_dump(), allowed)
            return claims

        return dependency

    return authorized
