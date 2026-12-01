#!/usr/bin/env python3
"""AutoGen agent wired to ATLAS API MCP (Streamable HTTP).

Pattern from MCP + AutoGen tutorials (e.g. https://www.youtube.com/watch?v=FMiVxQ7QwRU):
  server params → mcp_server_tools(...) → AssistantAgent(tools=...).

Remote ATLAS uses Streamable HTTP (not stdio/uvx), same as Cursor mcpServers.url.

Env:
  ATLAS_MCP_URL       e.g. http://192.168.1.20:3389/mcp
  ATLAS_MCP_API_KEY   same as server AIRFARE_MCP_API_KEY
  OPENAI_API_KEY      optional — required for full agent chat; --list-tools works without it
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


async def load_atlas_tools():
    from autogen_ext.tools.mcp import StreamableHttpServerParams, mcp_server_tools

    url = _env("ATLAS_MCP_URL")
    key = _env("ATLAS_MCP_API_KEY")
    if not url or not key:
        raise SystemExit(
            "Set ATLAS_MCP_URL (…/mcp) and ATLAS_MCP_API_KEY before running."
        )
    if not url.rstrip("/").endswith("/mcp"):
        url = url.rstrip("/") + "/mcp"

    params = StreamableHttpServerParams(
        url=url,
        headers={"Authorization": f"Bearer {key}"},
        timeout=30.0,
        sse_read_timeout=300.0,
        terminate_on_close=True,
    )
    tools = await mcp_server_tools(params)
    return tools


async def list_tools() -> None:
    tools = await load_atlas_tools()
    print(f"{len(tools)} ATLAS MCP tool(s):")
    for t in tools:
        name = getattr(t, "name", None) or getattr(t, "_name", None) or str(t)
        print(f"  - {name}")


async def run_agent(task: str) -> None:
    from autogen_agentchat.agents import AssistantAgent
    from autogen_agentchat.ui import Console
    from autogen_ext.models.openai import OpenAIChatCompletionClient

    if not _env("OPENAI_API_KEY"):
        raise SystemExit(
            "OPENAI_API_KEY required for agent chat. Use --list-tools to only probe MCP."
        )

    tools = await load_atlas_tools()
    model = _env("OPENAI_MODEL", "gpt-4o-mini")
    model_client = OpenAIChatCompletionClient(model=model)
    agent = AssistantAgent(
        name="atlas_support",
        model_client=model_client,
        tools=tools,
        system_message=(
            "You are an ATLAS Airfare / HCM operator assistant. "
            "Use atlas_health, atlas_tips, atlas_whatsapp_status, atlas_diagnose, "
            "and atlas_live_support to answer with live facts. Prefer tools over guessing."
        ),
    )
    await Console(agent.run_stream(task=task))


def main() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="AutoGen ↔ ATLAS MCP")
    parser.add_argument(
        "task",
        nargs="?",
        default="",
        help="Agent task (omit with --list-tools)",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="Only connect and print MCP tool names",
    )
    args = parser.parse_args()

    if args.list_tools or not args.task:
        if not args.list_tools and not args.task:
            print("Pass a task or --list-tools", file=sys.stderr)
            parser.print_help()
            raise SystemExit(2)
        asyncio.run(list_tools())
        return
    asyncio.run(run_agent(args.task))


if __name__ == "__main__":
    main()
