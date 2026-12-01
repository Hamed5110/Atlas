"""WhatsApp Docker compose env rendering (no Docker engine required)."""

from __future__ import annotations

from pathlib import Path

from airfare_management.setup.evolution_docker import write_compose_env


def test_write_compose_env_substitutes_placeholders(tmp_path: Path) -> None:
    template = tmp_path / "env.template"
    template.write_text(
        "AUTHENTICATION_API_KEY=__ATLAS_EVOLUTION_API_KEY__\n"
        "POSTGRES_PASSWORD=__ATLAS_PG_PASSWORD__\n"
        "EVOLUTION_HOST_PORT=__ATLAS_HOST_PORT__\n"
        "SERVER_URL=http://127.0.0.1:8080\n"
        "DATABASE_CONNECTION_URI=postgresql://evolution:__ATLAS_PG_PASSWORD__@evolution-postgres:5432/evolution\n",
        encoding="utf-8",
    )
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    out = write_compose_env(tmp_path, api_key="k" * 32, pg_password="p@ss", host_port=92)
    text = out.read_text(encoding="utf-8")
    assert "AUTHENTICATION_API_KEY=" + ("k" * 32) in text
    assert "POSTGRES_PASSWORD=p@ss" in text
    assert "EVOLUTION_HOST_PORT=92" in text
    assert "SERVER_URL=http://127.0.0.1:92" in text
    assert "__ATLAS_" not in text
