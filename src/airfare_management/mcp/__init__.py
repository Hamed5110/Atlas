"""ATLAS remote MCP (Model Context Protocol) for Cursor on other machines."""

from airfare_management.mcp.mount import attach_mcp_to_app, mcp_session_lifespan

__all__ = ["attach_mcp_to_app", "mcp_session_lifespan"]
