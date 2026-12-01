"""ATLAS MCP tools: tips, live support, diagnostics, WhatsApp — Cursor remote.

Transport: Streamable HTTP at ``/mcp`` (Cursor ``mcpServers.url`` + Bearer header).
Research: https://cursor.com/docs/mcp · MCP Python SDK 2.x MCPServer.streamable_http_app
"""

from __future__ import annotations

import json
import logging
from typing import Any

LOGGER = logging.getLogger("airfare.mcp")


def _session_factory():
    from airfare_management.config import get_settings
    from airfare_management.infrastructure.database import create_session_factory

    return create_session_factory(get_settings())


def _json(data: Any) -> str:
    return json.dumps(data, default=str, ensure_ascii=False, indent=2)[:12000]


def build_mcp_server():
    """Build MCPServer with ATLAS live-support tools (lazy import mcp)."""
    from mcp.server import MCPServer

    mcp = MCPServer(
        "ATLAS HCM",
        instructions=(
            "ATLAS Airfare / HCM live support MCP. Use tools to diagnose the running "
            "application, fetch operator tips, ask the in-app support agent, and check "
            "WhatsApp/Evolution. Prefer atlas_tips then atlas_live_support for how-to; "
            "atlas_diagnose for health findings; atlas_whatsapp_status for WA offline."
        ),
    )

    @mcp.tool()
    def atlas_health() -> str:
        """Live health: API alive, Evolution keepalive, LLM flags (read-only)."""
        from airfare_management.application.wa_keepalive import get_keepalive_status
        from airfare_management.config import get_settings

        settings = get_settings()
        out: dict[str, Any] = {
            "api": "alive",
            "environment": settings.environment,
            "evolution_enabled": settings.evolution_enabled,
            "evolution_base_url": settings.evolution_base_url if settings.evolution_enabled else None,
            "keepalive": get_keepalive_status() if settings.evolution_enabled else None,
            "mcp": {
                "enabled": settings.mcp_enabled,
                "public_base_url": settings.mcp_public_base_url or settings.api_base_url,
            },
        }
        try:
            from airfare_management.ai_agent.local_llm import llm_status

            out["llm"] = llm_status(
                ollama_enabled=settings.ai_ollama_enabled,
                ollama_base_url=settings.ai_ollama_base_url,
                ollama_model=settings.ai_ollama_model,
                deepseek_api_key=settings.ai_deepseek_api_key or None,
                deepseek_base_url=settings.ai_deepseek_base_url,
                deepseek_model=settings.ai_deepseek_model,
                provider=settings.ai_llm_provider,
                openai_compat_enabled=settings.ai_openai_compat_enabled,
                openai_compat_base_url=settings.ai_openai_compat_base_url,
                openai_compat_model=settings.ai_openai_compat_model,
                openai_compat_api_key=settings.ai_openai_compat_api_key,
            )
        except Exception as exc:  # noqa: BLE001
            out["llm_error"] = str(exc)[:200]
        return _json(out)

    @mcp.tool()
    def atlas_tips(topic: str = "overview") -> str:
        """Operator tips and how-to snippets from the ATLAS help/product knowledge.

        Args:
            topic: Subject e.g. whatsapp, allocation, tickets, loans, time-tracking, settings.
        """
        from airfare_management.ai_agent.product_knowledge import PRODUCT_CAPABILITIES
        from airfare_management.application.help_knowledge import help_guide_sections

        topic_l = (topic or "overview").strip().lower()
        tips: list[dict[str, Any]] = []

        for row in PRODUCT_CAPABILITIES or []:
            if not isinstance(row, dict):
                continue
            key = str(row.get("id") or row.get("key") or row.get("area") or "")
            blob = " ".join(
                [
                    key,
                    str(row.get("area") or ""),
                    str(row.get("module") or ""),
                    str(row.get("summary") or ""),
                    " ".join(str(x) for x in (row.get("apis") or [])),
                    " ".join(str(x) for x in (row.get("rules") or [])),
                ]
            ).lower()
            if topic_l in ("overview", "*") or topic_l in blob:
                tips.append(
                    {
                        "id": key,
                        "title": row.get("area") or key,
                        "module": row.get("module"),
                        "summary": (row.get("summary") or "")[:500],
                        "apis": (row.get("apis") or [])[:8],
                        "tips": (row.get("rules") or row.get("tips") or [])[:6],
                    }
                )
            if len(tips) >= 8:
                break

        factory = _session_factory()
        guides: list[dict[str, Any]] = []
        try:
            with factory() as session:
                for section in help_guide_sections(session)[:40]:
                    if not isinstance(section, dict):
                        continue
                    title = str(section.get("title") or section.get("heading") or "")
                    body = str(section.get("body") or section.get("content") or "")
                    if topic_l in ("overview", "*") or topic_l in title.lower() or topic_l in body.lower():
                        guides.append({"title": title, "excerpt": body[:600]})
                    if len(guides) >= 6:
                        break
        except Exception as exc:  # noqa: BLE001
            guides = [{"error": str(exc)[:200]}]

        curated = {
            "whatsapp": [
                "Settings → WhatsApp: scan QR until Connected; only one instance per phone.",
                "Idle offline: ATLAS keepalive soft-reconnects every ~90s (never logout).",
                "Send packs from Airfare Allocation; manager numbers live under Settings WhatsApp desk.",
            ],
            "allocation": [
                "Create/Modify tickets on Airfare Allocation; Issue WhatsApp sends the PDF pack.",
                "Edit attachments replace in place (no duplicate A4 stack).",
                "WhatsApp pack flags: include employee / managers per policy.",
            ],
            "overview": [
                "Ask atlas_live_support with a plain question for guided steps.",
                "Run atlas_diagnose for system findings before changing data.",
                "Use atlas_whatsapp_status when Evolution shows offline.",
            ],
        }
        return _json(
            {
                "topic": topic_l,
                "curated": curated.get(topic_l) or curated["overview"],
                "product_knowledge": tips,
                "help_guides": guides,
            }
        )

    @mcp.tool()
    def atlas_live_support(question: str) -> str:
        """Ask the ATLAS in-app support agent (read-only — does not apply repairs).

        Args:
            question: User question in English or Arabic.
        """
        from airfare_management.ai_agent.smart_agent import run_agent

        q = (question or "").strip()
        if not q:
            return _json({"error": "question_required"})
        factory = _session_factory()
        with factory() as session:
            try:
                result = run_agent(
                    session,
                    message=q,
                    apply_fix=False,
                    auto_repair_mode=False,
                    apply_token=None,
                    confirm=False,
                    actor="mcp-cursor",
                )
                payload = result.model_dump(mode="json")
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                return _json({"error": str(exc)[:400]})
            try:
                session.commit()
            except Exception:  # noqa: BLE001
                session.rollback()
        return _json(
            {
                "reply": payload.get("reply"),
                "intent": payload.get("intent"),
                "outcome": payload.get("outcome"),
                "confidence_score": payload.get("confidence_score"),
                "tools_used": payload.get("tools_used"),
                "findings": (payload.get("findings") or [])[:12],
            }
        )

    @mcp.tool()
    def atlas_diagnose() -> str:
        """Run ATLAS support diagnostics (findings + suggestions, no auto-fix)."""
        from airfare_management.application import support

        factory = _session_factory()
        with factory() as session:
            data = support.run_diagnostics(session, actor="mcp-cursor")
            try:
                session.commit()
            except Exception:  # noqa: BLE001
                session.rollback()
        return _json(data)

    @mcp.tool()
    def atlas_whatsapp_status() -> str:
        """WhatsApp / Evolution reachability, instance states, keepalive."""
        from airfare_management.application.wa_keepalive import get_keepalive_status
        from airfare_management.config import get_settings
        from airfare_management.whatsapp.client import EvolutionClient, EvolutionError

        settings = get_settings()
        out: dict[str, Any] = {
            "enabled": settings.evolution_enabled,
            "base_url": settings.evolution_base_url if settings.evolution_enabled else None,
            "default_instance": settings.whatsapp_default_instance,
            "keepalive": get_keepalive_status(),
        }
        if not settings.evolution_enabled or not settings.evolution_api_key:
            out["reachable"] = False
            out["hint"] = "Set AIRFARE_EVOLUTION_ENABLED and API key"
            return _json(out)
        client = EvolutionClient(settings.evolution_base_url, settings.evolution_api_key)
        try:
            name, state = client.resolve_open_instance(settings.whatsapp_default_instance)
            out["reachable"] = True
            out["instance"] = name
            out["state"] = state
            out["live"] = client.live_state(name) if name else None
        except EvolutionError as exc:
            out["reachable"] = False
            out["error"] = str(exc)[:240]
        return _json(out)

    @mcp.tool()
    def atlas_saa_baseline() -> str:
        """Smart AI Agent (SAA) MSSQL/Focus-style baseline — proposals only, no schema drops."""
        from airfare_management.ai_agent.smart_system_agent import run_baseline

        factory = _session_factory()
        with factory() as session:
            result = run_baseline(session, actor="mcp-cursor")
            try:
                session.commit()
            except Exception:  # noqa: BLE001
                session.rollback()
        return _json(result.model_dump(mode="json"))

    @mcp.prompt()
    def live_support_session() -> str:
        """Start a live ATLAS support session from Cursor."""
        return (
            "You are connected to ATLAS HCM via MCP. "
            "1) Call atlas_health. 2) If WhatsApp issues, atlas_whatsapp_status. "
            "3) For how-to, atlas_tips then atlas_live_support. "
            "4) For system problems, atlas_diagnose. Do not invent policy — use tools."
        )

    @mcp.resource("atlas://tips/whatsapp")
    def resource_wa_tips() -> str:
        """Static WhatsApp operator tips."""
        return atlas_tips("whatsapp")

    @mcp.resource("atlas://tips/allocation")
    def resource_alloc_tips() -> str:
        """Static Airfare Allocation tips."""
        return atlas_tips("allocation")

    return mcp
