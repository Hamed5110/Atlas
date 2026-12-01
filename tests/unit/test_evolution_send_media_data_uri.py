"""Unit: EvolutionClient send_media raw base64 + fileName (Evolution isBase64 gate)."""

from __future__ import annotations

import time as time_mod

import pytest

from airfare_management.whatsapp.client import EvolutionClient


def test_normalize_strips_data_uri_to_raw_base64() -> None:
    out = EvolutionClient._normalize_media_base64(
        "data:application/pdf;base64,JVBERi0x", "application/pdf"
    )
    assert out == "JVBERi0x"


def test_normalize_raw_base64_unchanged() -> None:
    assert EvolutionClient._normalize_media_base64("JVBERi0x", "application/pdf") == "JVBERi0x"


def test_normalize_strips_whitespace() -> None:
    assert (
        EvolutionClient._normalize_media_base64("JVBE\nRi0x\r\n", "application/pdf")
        == "JVBERi0x"
    )


def test_normalize_keeps_https_url() -> None:
    url = "https://cdn.example/file.pdf"
    assert EvolutionClient._normalize_media_base64(url, "application/pdf") == url


def test_as_data_uri_alias_strips() -> None:
    # Legacy name retained; behavior is strip-to-raw (not prefix).
    assert EvolutionClient._as_data_uri(
        "data:application/pdf;base64,AAA", "application/pdf"
    ) == "AAA"


def test_send_media_posts_raw_base64_and_filename(monkeypatch) -> None:
    client = EvolutionClient("http://127.0.0.1:8080", "key", timeout=5)
    captured: dict = {}

    def fake_request(method, path, json_body=None, timeout=None):  # noqa: ANN001
        captured["method"] = method
        captured["path"] = path
        captured["body"] = json_body
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    client.send_media(
        "atlas",
        number="97300000000",
        mediatype="document",
        mimetype="application/pdf",
        media="data:application/pdf;base64,JVBERi0x",
        file_name="late.pdf",
        caption="hi",
    )
    assert captured["body"]["media"] == "JVBERi0x"
    assert captured["body"]["fileName"] == "late.pdf"


def test_error_detail_prefers_baileys_connection_closed() -> None:
    from airfare_management.whatsapp.client import (
        _evolution_error_detail,
        is_connection_closed_error,
    )

    detail = _evolution_error_detail(
        {
            "status": 500,
            "error": "Internal Server Error",
            "response": {"message": ["Error: Connection Closed"]},
        }
    )
    assert "Connection Closed" in detail
    assert "Internal Server Error" not in detail
    assert is_connection_closed_error(f"Evolution failed (500): {detail}")


def test_send_media_resilient_refuses_when_not_open(monkeypatch) -> None:
    client = EvolutionClient("http://127.0.0.1:8080", "key", timeout=5)
    monkeypatch.setattr(client, "live_state", lambda *_a, **_k: "connecting")
    monkeypatch.setattr(client, "wait_until_open", lambda *_a, **_k: "connecting")
    monkeypatch.setattr(client, "require_stable_open", lambda *_a, **_k: "connecting")
    from airfare_management.whatsapp.client import EvolutionError

    with pytest.raises(EvolutionError) as ei:
        client.send_media_resilient(
            "atlas",
            number="97300000000",
            mediatype="document",
            mimetype="application/pdf",
            media="JVBERi0x",
            file_name="late.pdf",
            caption="hi",
            retries=0,
        )
    assert ei.value.status_code == 503
    assert "connecting" in str(ei.value).lower()

    client = EvolutionClient("http://127.0.0.1:8080", "key", timeout=5)
    calls = {"n": 0}

    def fake_send_media(*_a, **_k):  # noqa: ANN001
        from airfare_management.whatsapp.client import EvolutionError

        calls["n"] += 1
        if calls["n"] == 1:
            raise EvolutionError(
                "Evolution POST failed (500): Error: Connection Closed",
                status_code=500,
                payload={"response": {"message": ["Error: Connection Closed"]}},
            )
        return {"ok": True}

    monkeypatch.setattr(client, "send_media", fake_send_media)
    monkeypatch.setattr(client, "live_state", lambda *_a, **_k: "open")
    monkeypatch.setattr(client, "wait_until_open", lambda *_a, **_k: "open")
    monkeypatch.setattr(client, "require_stable_open", lambda *_a, **_k: "open")
    monkeypatch.setattr(client, "connect", lambda *_a, **_k: {})
    out = client.send_media_resilient(
        "atlas",
        number="97300000000",
        mediatype="document",
        mimetype="application/pdf",
        media="JVBERi0x",
        file_name="late.pdf",
        caption="hi",
        retries=2,
    )
    assert out["ok"] is True
    assert calls["n"] == 2


def test_send_text_resilient_refuses_when_not_open(monkeypatch) -> None:
    """Red-team: never hit Evolution sendText while connecting (opaque 500)."""
    from airfare_management.whatsapp.client import EvolutionError

    client = EvolutionClient("http://127.0.0.1:8080", "key", timeout=5)
    posts: list[str] = []

    def fake_request(method, path, json_body=None, timeout=None):  # noqa: ANN001
        posts.append(path)
        raise AssertionError("sendText must not be called when not open")

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "live_state", lambda *_a, **_k: "close")
    monkeypatch.setattr(client, "require_stable_open", lambda *_a, **_k: "close")
    monkeypatch.setattr(client, "wait_until_open", lambda *_a, **_k: "close")

    with pytest.raises(EvolutionError) as ei:
        client.send_text_resilient("atlas-smoke-test", "97300000000", "hi", retries=0)
    assert ei.value.status_code == 503
    assert "sendText refused" in str(ei.value)
    assert posts == []


def test_require_stable_open_rejects_flap(monkeypatch) -> None:
    client = EvolutionClient("http://127.0.0.1:8080", "key", timeout=5)
    states = iter(["open", "connecting"])
    monkeypatch.setattr(client, "live_state", lambda *_a, **_k: next(states))
    monkeypatch.setattr(time_mod, "sleep", lambda *_a, **_k: None)
    assert client.require_stable_open("atlas") == "connecting"
