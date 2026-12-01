"""Mount ATLAS MCP Streamable HTTP into the FastAPI app for remote Cursor clients."""

from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

LOGGER = logging.getLogger("airfare.mcp")

_MCP_STATE: dict[str, Any] = {"server": None, "enabled": False}


class McpBearerAuthMiddleware(BaseHTTPMiddleware):
    """Require Bearer AIRFARE_MCP_API_KEY (or ATLAS access JWT) on /mcp."""

    def __init__(self, app: Any, *, api_key: str, jwt_secret: str, jwt_issuer: str) -> None:
        super().__init__(app)
        self._api_key = api_key
        self._jwt_secret = jwt_secret
        self._jwt_issuer = jwt_issuer

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path.rstrip("/") or "/"
        if path != "/mcp" and not path.startswith("/mcp/"):
            return await call_next(request)
        if request.method == "OPTIONS":
            return await call_next(request)
        auth = request.headers.get("authorization") or request.headers.get("Authorization") or ""
        token = ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        # Cursor may also send custom header from mcp.json
        if not token:
            token = (request.headers.get("x-atlas-mcp-key") or "").strip()
        if not token or not self._api_key:
            return Response(
                content='{"error":"unauthorized","hint":"Set Authorization: Bearer <AIRFARE_MCP_API_KEY>"}',
                status_code=401,
                media_type="application/json",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if secrets.compare_digest(token, self._api_key):
            return await call_next(request)
        # Allow ATLAS admin JWT as alternate (same API login token)
        if self._try_jwt(token):
            return await call_next(request)
        return Response(
            content='{"error":"unauthorized","hint":"Invalid MCP API key or JWT"}',
            status_code=401,
            media_type="application/json",
            headers={"WWW-Authenticate": "Bearer"},
        )

    def _try_jwt(self, token: str) -> bool:
        try:
            import jwt

            payload = jwt.decode(
                token,
                self._jwt_secret,
                algorithms=["HS256"],
                issuer=self._jwt_issuer,
                options={"require": ["exp", "sub"]},
            )
            roles = payload.get("roles") or []
            if isinstance(roles, str):
                roles = [roles]
            return bool({"admin", "system_admin", "hr", "finance"} & {str(r).lower() for r in roles})
        except Exception:  # noqa: BLE001
            return False


def attach_mcp_to_app(app: FastAPI, settings: Any) -> dict[str, Any]:
    """Mount ``/mcp`` Streamable HTTP + auth middleware. Call once during create_app."""
    if not getattr(settings, "mcp_enabled", False):
        _MCP_STATE["enabled"] = False
        LOGGER.info("mcp_disabled")
        return {"enabled": False, "reason": "mcp_disabled"}
    api_key = (getattr(settings, "mcp_api_key", None) or "").strip()
    if not api_key:
        _MCP_STATE["enabled"] = False
        LOGGER.warning("mcp_skipped_no_api_key")
        return {"enabled": False, "reason": "mcp_api_key_missing"}

    try:
        from mcp.server.transport_security import TransportSecuritySettings

        from airfare_management.mcp.server import build_mcp_server
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("mcp_import_failed")
        return {"enabled": False, "reason": f"import_failed:{exc}"[:160]}

    # Other machines send Host: <lan-ip>:3389 — disable DNS-rebinding block for LAN MCP.
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    mcp = build_mcp_server()
    # Merge Streamable HTTP route at /mcp (no Mount) so POST /mcp works without trailing slash.
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",
        transport_security=security,
    )
    app.add_middleware(
        McpBearerAuthMiddleware,
        api_key=api_key,
        jwt_secret=settings.jwt_secret,
        jwt_issuer=settings.jwt_issuer,
    )
    app.router.routes.extend(mcp_app.routes)
    _MCP_STATE["server"] = mcp
    _MCP_STATE["enabled"] = True
    public = (getattr(settings, "mcp_public_base_url", None) or settings.api_base_url or "").rstrip(
        "/"
    )
    LOGGER.info("mcp_mounted", extra={"url": f"{public}/mcp"})
    return {
        "enabled": True,
        "url": f"{public}/mcp",
        "auth": "Bearer AIRFARE_MCP_API_KEY",
        "tools": [
            "atlas_health",
            "atlas_tips",
            "atlas_live_support",
            "atlas_diagnose",
            "atlas_whatsapp_status",
            "atlas_saa_baseline",
        ],
    }


@asynccontextmanager
async def mcp_session_lifespan() -> AsyncIterator[None]:
    """Enter MCP session manager (required when streamable_http_app is mounted)."""
    mcp = _MCP_STATE.get("server")
    if not _MCP_STATE.get("enabled") or mcp is None:
        yield
        return
    try:
        async with mcp.session_manager.run():
            yield
    except Exception:  # noqa: BLE001
        LOGGER.exception("mcp_session_manager_failed")
        yield


def mcp_status() -> dict[str, Any]:
    return {
        "enabled": bool(_MCP_STATE.get("enabled")),
        "mounted": _MCP_STATE.get("server") is not None,
    }
