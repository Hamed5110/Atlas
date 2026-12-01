#!/usr/bin/env python3
"""Fail CI when Clean Architecture layer rules are violated.

Rules (see STRUCTURE.md):
  - domain must not import application / infrastructure / api / whatsapp / ai_agent
  - application must not import api / desktop / whatsapp routers

Usage:
  py -3 scripts/check_layer_imports.py
  (from C:\\HCM Airfare with PYTHONPATH=src)
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "airfare_management"

DOMAIN_FORBIDDEN = (
    "airfare_management.application",
    "airfare_management.infrastructure",
    "airfare_management.api",
    "airfare_management.whatsapp",
    "airfare_management.ai_agent",
    "airfare_management.desktop",
)
APPLICATION_FORBIDDEN = (
    "airfare_management.api.main",
    "airfare_management.api.routers",
    "airfare_management.desktop",
)
# The WhatsApp client/gates are outbound adapters (like infrastructure): reported, not failed.
APPLICATION_ADAPTERS = ("airfare_management.infrastructure", "airfare_management.whatsapp")


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return found


def _check(subdir: str, forbidden: tuple[str, ...]) -> list[str]:
    errors: list[str] = []
    base = SRC / subdir
    if not base.is_dir():
        return [f"missing package: {base}"]
    for path in base.rglob("*.py"):
        for mod in _imports(path):
            for bad in forbidden:
                if mod == bad or mod.startswith(bad + "."):
                    errors.append(f"{path.relative_to(ROOT)}: imports {mod}")
    return errors


def main() -> int:
    errors = _check("domain", DOMAIN_FORBIDDEN)
    # Soft gate for application -> infrastructure: report as WARN only (legacy debt).
    hard = _check("application", APPLICATION_FORBIDDEN)
    errors.extend(hard)
    soft: list[str] = []
    for path in (SRC / "application").rglob("*.py"):
        for mod in _imports(path):
            if mod.startswith(APPLICATION_ADAPTERS):
                soft.append(f"{path.relative_to(ROOT)}: imports {mod}")
            if mod.startswith("airfare_management.api.schemas"):
                soft.append(f"{path.relative_to(ROOT)}: imports {mod} (DTO debt)")

    if soft:
        print(f"WARN application -> infrastructure ({len(soft)} hits) - migrate to ports")
        for line in soft[:12]:
            print(f"  {line}")
        if len(soft) > 12:
            print(f"  ... +{len(soft) - 12} more")

    if errors:
        print("FAIL layer import gate:")
        for line in errors:
            print(f"  {line}")
        return 1
    print("PASS domain/application adapter import gate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
