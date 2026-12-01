"""Local AI component: Ollama reachability and model download through its HTTP API."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable

from airfare_management.setup.events import SetupError
from airfare_management.setup.health import http_get, wait_for


def installed_models(base_url: str) -> set[str]:
    status, body = http_get(f"{base_url.rstrip('/')}/api/tags", timeout=10)
    if status != 200:
        raise SetupError("E420", f"Ollama is not answering at {base_url} (HTTP {status})")
    names: set[str] = set()
    for model in json.loads(body).get("models", []):
        name = str(model.get("name") or "")
        names.add(name)
        if name.endswith(":latest"):
            names.add(name[: -len(":latest")])
    return names


def pull_model(base_url: str, model: str, report: Callable[[str], None]) -> None:
    """Stream /api/pull, reporting every 10 % per layer."""
    payload = json.dumps({"model": model, "stream": True}).encode()
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/pull",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    last_bucket: dict[str, int] = {}
    try:
        with urllib.request.urlopen(request, timeout=3600) as response:  # noqa: S310 - local Ollama
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise SetupError("E421", f"Ollama could not pull {model}: {event['error']}")
                total, done = event.get("total") or 0, event.get("completed") or 0
                digest = str(event.get("digest") or "")
                if total and digest:
                    bucket = int(done * 10 / total)
                    if bucket != last_bucket.get(digest):
                        last_bucket[digest] = bucket
                        report(f"{model}: {bucket * 10}% of {total // (1024 * 1024)} MB")
                elif event.get("status"):
                    report(f"{model}: {event['status']}")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise SetupError("E421", f"Download of {model} interrupted: {exc}") from exc


def ensure_models(base_url: str, models: list[str], report: Callable[[str], None]) -> list[str]:
    """Pull only missing models. Returns the models that were downloaded."""
    ok, status, _ = wait_for(f"{base_url.rstrip('/')}/api/version", 60)
    if not ok:
        raise SetupError("E420", f"Ollama did not start at {base_url} (HTTP {status})")
    present = installed_models(base_url)
    pulled: list[str] = []
    for model in models:
        if model in present:
            report(f"{model}: already installed")
            continue
        pull_model(base_url, model, report)
        pulled.append(model)
    return pulled
