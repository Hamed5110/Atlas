"""Red-team: WhatsApp BFF hardening (SSRF, instance names, production secrets)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from airfare_management.api.routers import whatsapp as wa
from airfare_management.config import Settings


def test_evolution_host_is_local() -> None:
    assert wa._evolution_host_is_local("http://127.0.0.1:8080")
    assert wa._evolution_host_is_local("http://localhost:8080/")
    assert not wa._evolution_host_is_local("http://192.168.1.50:8080")
    assert not wa._evolution_host_is_local("https://wa.example.com")


def test_find_start_evolution_script_known_roots(tmp_path, monkeypatch) -> None:
    script = tmp_path / "start-evolution.ps1"
    script.write_text("# test", encoding="utf-8")
    monkeypatch.setattr(wa, "_install_root_candidates", lambda: [tmp_path])
    assert wa._find_start_evolution_script() == script


def test_evolution_deps_report_shape() -> None:
    report = wa._evolution_deps_report()
    assert "missing" in report
    assert "docker_required" not in report or report.get("docker_required") is not True
    assert isinstance(report.get("npm_on_path"), bool)


def test_instance_name_rejects_path_injection() -> None:
    with pytest.raises(HTTPException) as exc:
        wa._require_instance_name("../etc/passwd")
    assert exc.value.status_code == 400
    wa._require_instance_name("atlas")
    wa._require_instance_name("company-wa.01")


def test_media_url_blocks_private_and_non_https() -> None:
    with pytest.raises(HTTPException):
        wa._assert_safe_media_ref("http://127.0.0.1/secret")
    with pytest.raises(HTTPException):
        wa._assert_safe_media_ref("https://169.254.169.254/latest/meta-data/")
    with pytest.raises(HTTPException):
        wa._assert_safe_media_ref("https://localhost/x")
    wa._assert_safe_media_ref("data:application/pdf;base64,AAA")
    wa._assert_safe_media_ref("https://cdn.example.com/doc.pdf")


def test_production_rejects_default_webhook_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            jwt_secret="production-secret-at-least-32-chars-long!!",
            bootstrap_admin_password="NotTheDefaultPassword1!",
            evolution_enabled=True,
            evolution_api_key="real-key",
            evolution_webhook_secret="dev-wa-webhook-secret-change-me",
        )
