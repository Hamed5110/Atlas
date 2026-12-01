"""Evolution WhatsApp port check / apply (wrong-port desk) — never recommend 5432."""

from __future__ import annotations

import pytest

from airfare_management.whatsapp.port_ops import (
    build_local_base_url,
    check_evolution_ports,
    is_infra_port,
    parse_base_url_port,
    port_role,
    replace_url_port,
)


def test_parse_and_replace_port() -> None:
    assert parse_base_url_port("http://127.0.0.1:8080") == 8080
    assert parse_base_url_port("http://127.0.0.1:8091/") == 8091
    assert replace_url_port("http://127.0.0.1:8080", 8091) == "http://127.0.0.1:8091"
    assert build_local_base_url(8082) == "http://127.0.0.1:8082"


def test_5432_is_infra_not_evolution() -> None:
    assert is_infra_port(5432)
    assert "PostgreSQL" in port_role(5432)
    with pytest.raises(ValueError, match="PostgreSQL|5432|not valid"):
        replace_url_port("http://127.0.0.1:8080", 5432)


def test_check_never_recommends_postgres_when_configured_5432(monkeypatch: pytest.MonkeyPatch) -> None:
    from airfare_management.whatsapp import port_ops as ops

    class _S:
        evolution_enabled = True
        evolution_base_url = "http://127.0.0.1:5432"
        evolution_api_key = "test-key"

    monkeypatch.setattr(ops, "get_settings", lambda: _S())
    monkeypatch.setattr(ops, "tcp_open", lambda host, port, timeout=0.6: port == 5432)
    monkeypatch.setattr(
        ops,
        "probe_evolution",
        lambda *a, **k: {"ok": False, "url": "", "http_status": None, "error": "refused"},
    )
    monkeypatch.setattr(ops, "read_used_evolution_ports", lambda: [])
    report = check_evolution_ports()
    assert report["wrong_infra_port"] is True
    assert report["recommended_port"] == 8080
    assert report["recommended_port"] != 5432
    assert "5432" in report["diagnosis"] or "PostgreSQL" in report["diagnosis"]
    assert all(c["port"] != 5432 for c in report["candidates"])


def test_upgrade_preserves_evolution_url() -> None:
    from airfare_management.setup.config_writer import build_env

    existing = {
        "AIRFARE_JWT_SECRET": "x" * 40,
        "AIRFARE_EVOLUTION_BASE_URL": "http://127.0.0.1:8091",
        "AIRFARE_EVOLUTION_ENABLED": "true",
    }
    answers = {
        "data_dir": r"C:\ProgramData\ATLAS HCM",
        "api_port": 3389,
        "components": {"whatsapp": True, "ai": False},
        "whatsapp": {},  # no explicit port on upgrade
        "sql": {"host": "127.0.0.1", "port": 1433, "auth": "windows", "database": "HCM"},
    }
    out = build_env(answers, existing)
    assert out["AIRFARE_EVOLUTION_BASE_URL"] == "http://127.0.0.1:8091"


def test_upgrade_wizard_default_8080_does_not_clobber_live_8485() -> None:
    """3.0.20 regression: Inno always sent whatsapp.port=8080 and reset Evolution URL."""
    from airfare_management.setup.config_writer import build_env

    existing = {
        "AIRFARE_JWT_SECRET": "x" * 40,
        "AIRFARE_EVOLUTION_API_KEY": "y" * 40,
        "AIRFARE_EVOLUTION_WEBHOOK_SECRET": "z" * 40,
        "AIRFARE_EVOLUTION_BASE_URL": "http://127.0.0.1:8485",
        "AIRFARE_EVOLUTION_ENABLED": "true",
    }
    answers = {
        "data_dir": r"C:\ProgramData\ATLAS HCM",
        "api_port": 8443,
        "components": {"whatsapp": True, "ai": False},
        # Wizard default without port_changed — must keep 8485.
        "whatsapp": {"port": 8080, "port_changed": False},
        "sql": {"host": "127.0.0.1", "port": 1433, "auth": "windows", "database": "HCM"},
    }
    out = build_env(answers, existing)
    assert out["AIRFARE_EVOLUTION_BASE_URL"] == "http://127.0.0.1:8485"


def test_upgrade_port_changed_rewrites_evolution_url() -> None:
    from airfare_management.setup.config_writer import build_env

    existing = {
        "AIRFARE_JWT_SECRET": "x" * 40,
        "AIRFARE_EVOLUTION_API_KEY": "y" * 40,
        "AIRFARE_EVOLUTION_WEBHOOK_SECRET": "z" * 40,
        "AIRFARE_EVOLUTION_BASE_URL": "http://127.0.0.1:8485",
        "AIRFARE_EVOLUTION_ENABLED": "true",
    }
    answers = {
        "data_dir": r"C:\ProgramData\ATLAS HCM",
        "api_port": 8443,
        "components": {"whatsapp": True, "ai": False},
        "whatsapp": {"port": 8091, "port_changed": True},
        "sql": {"host": "127.0.0.1", "port": 1433, "auth": "windows", "database": "HCM"},
    }
    out = build_env(answers, existing)
    assert out["AIRFARE_EVOLUTION_BASE_URL"] == "http://127.0.0.1:8091"
