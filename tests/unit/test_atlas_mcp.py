"""ATLAS remote MCP — tools + bearer gate."""

from __future__ import annotations

import asyncio

from airfare_management.mcp.mount import McpBearerAuthMiddleware
from airfare_management.mcp.server import build_mcp_server
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient


def test_build_mcp_lists_support_tools():
    server = build_mcp_server()

    async def _list():
        return await server.list_tools()

    tools = asyncio.run(_list())
    names = {t.name for t in tools}
    assert "atlas_tips" in names
    assert "atlas_live_support" in names
    assert "atlas_diagnose" in names
    assert "atlas_whatsapp_status" in names


def test_mcp_bearer_rejects_missing_key():
    async def ok(_request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/mcp", endpoint=ok, methods=["POST"])])
    app.add_middleware(
        McpBearerAuthMiddleware,
        api_key="secret-mcp-key-32chars-minimum!!",
        jwt_secret="development-only-secret-change-me-32",
        jwt_issuer="airfare-management",
    )
    client = TestClient(app)
    denied = client.post("/mcp", json={})
    assert denied.status_code == 401
    allowed = client.post(
        "/mcp",
        json={},
        headers={"Authorization": "Bearer secret-mcp-key-32chars-minimum!!"},
    )
    assert allowed.status_code == 200
    assert allowed.text == "ok"
