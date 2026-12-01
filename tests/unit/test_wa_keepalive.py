"""Evolution idle keepalive — soft reconnect, never logout/delete."""

from __future__ import annotations

from types import SimpleNamespace

import airfare_management.application.wa_keepalive as ka
from airfare_management.whatsapp.client import EvolutionClient


class _FakeClient:
    def __init__(self, *, live: str = "close", open_after_connect: bool = True) -> None:
        self._live = live
        self._open_after = open_after_connect
        self.connect_calls = 0
        self.logout_calls = 0
        self.delete_calls = 0
        self.settings_calls = 0

    def resolve_open_instance(self, preferred: str | None = None):
        return preferred or "atlas", self._live

    def live_state(self, name: str) -> str:
        return self._live

    def soft_reconnect(self, name: str) -> dict:
        self.connect_calls += 1
        if self._open_after:
            self._live = "open"
        return {"instance": name, "before": "close", "after": self._live, "action": "connect"}

    def ensure_always_online(self, name: str) -> dict:
        self.settings_calls += 1
        return {"ok": True, "already": False, "alwaysOnline": True}

    def logout(self, name: str) -> dict:
        self.logout_calls += 1
        return {}

    def delete_instance(self, name: str) -> dict:
        self.delete_calls += 1
        return {}


def test_soft_reconnect_connects_when_closed(monkeypatch):
    sleeps: list[float] = []

    def _sleep(_s: float) -> None:
        sleeps.append(_s)

    client = EvolutionClient(base_url="http://127.0.0.1:9", api_key="k" * 32)
    states = iter(["close", "connecting", "open", "open"])

    monkeypatch.setattr(client, "live_state", lambda _n: next(states, "open"))
    monkeypatch.setattr(client, "connect", lambda _n: {"ok": True})
    monkeypatch.setattr(client, "require_stable_open", lambda _n, settle_seconds=0.4: "open")
    monkeypatch.setattr("time.sleep", _sleep)

    out = client.soft_reconnect("atlas")
    assert out["action"] == "connect"
    assert out["after"] == "open"
    assert out["before"] == "close"


def test_soft_reconnect_skips_when_open(monkeypatch):
    client = EvolutionClient(base_url="http://127.0.0.1:9", api_key="k" * 32)
    monkeypatch.setattr(client, "live_state", lambda _n: "open")
    called = {"n": 0}
    monkeypatch.setattr(client, "connect", lambda _n: called.__setitem__("n", called["n"] + 1))
    out = client.soft_reconnect("atlas")
    assert out["action"] == "none"
    assert called["n"] == 0


def test_keepalive_tick_soft_reconnect_no_logout(monkeypatch):
    fake = _FakeClient(live="close", open_after_connect=True)

    monkeypatch.setattr(
        ka,
        "get_settings",
        lambda: SimpleNamespace(
            evolution_enabled=True,
            evolution_api_key="k" * 32,
            evolution_base_url="http://127.0.0.1:8080",
            whatsapp_default_instance="atlas",
        ),
        raising=False,
    )
    # Patch where run_keepalive_once imports from
    import airfare_management.config as cfg

    monkeypatch.setattr(
        cfg,
        "get_settings",
        lambda: SimpleNamespace(
            evolution_enabled=True,
            evolution_api_key="k" * 32,
            evolution_base_url="http://127.0.0.1:8080",
            whatsapp_default_instance="atlas",
        ),
    )
    monkeypatch.setattr(
        "airfare_management.whatsapp.client.EvolutionClient",
        lambda **_kw: fake,
    )
    # Reset module state flags
    with ka._lock:
        ka._state.always_online_applied = False

    result = ka.run_keepalive_once()
    assert result["ok"] is True
    assert result["action"] == "connect"
    assert fake.connect_calls == 1
    assert fake.settings_calls == 1
    assert fake.logout_calls == 0
    assert fake.delete_calls == 0
