"""HTTP readiness polling for the API, WhatsApp gateway and Ollama."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any


def http_get(url: str, timeout: float = 4.0) -> tuple[int, str]:
    """(status, body); status 0 when nothing answered."""
    request = urllib.request.Request(url, headers={"User-Agent": "ATLAS-HCM-Setup"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - local URLs only
            return response.status, response.read(65536).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4096).decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError):
        return 0, ""


def wait_for(url: str, timeout_seconds: float, *, accept_below: int = 300, interval: float = 2.0) -> tuple[bool, int, str]:
    """Poll until status in [200, accept_below) or timeout."""
    deadline = time.monotonic() + timeout_seconds
    status, body = 0, ""
    while True:
        status, body = http_get(url)
        if 200 <= status < accept_below:
            return True, status, body
        if time.monotonic() >= deadline:
            return False, status, body
        time.sleep(interval)


def api_health(port: int, timeout_seconds: float = 90) -> dict[str, Any]:
    """Live first (process up), then full health (database reachable)."""
    base = f"http://127.0.0.1:{port}"
    live, live_status, _ = wait_for(f"{base}/health/live", timeout_seconds)
    result: dict[str, Any] = {"live": live, "live_status": live_status}
    if not live:
        return result
    ready, status, body = wait_for(f"{base}/health", 30)
    result.update({"ready": ready, "status": status})
    try:
        result["detail"] = json.loads(body) if body else None
    except json.JSONDecodeError:
        result["detail"] = body[:500]
    return result
