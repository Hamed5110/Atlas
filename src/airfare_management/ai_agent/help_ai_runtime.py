"""Background start-up for the help assistant.

Builds the meaning (embedding) index over the help corpus and keeps the local chat model loaded,
so the first question after a restart does not pay the model-load and indexing cost. Runs in a
daemon thread; the assistant works with keyword search until the index is ready.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from airfare_management.ai_agent.semantic_index import SemanticIndex, configure_index

LOGGER = logging.getLogger(__name__)


def corpus(session: Session) -> list[dict[str, Any]]:
    from airfare_management.ai_agent.knowledge_brain import _STATIC_DOCS, _learning_docs, _with_tokens
    from airfare_management.application.help_knowledge import help_docs

    return list(_STATIC_DOCS) + _with_tokens(help_docs(session)) + _learning_docs(session)


def warm_chat_model(base_url: str, model: str) -> bool:
    """Load the chat model into memory (empty prompt = load only, no generation)."""
    from airfare_management.ai_agent.local_llm import resolve_ollama_model

    body = json.dumps({"model": resolve_ollama_model(model, base_url), "prompt": "", "keep_alive": "30m"})
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/generate",
        data=body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            resp.read()
        return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def start_help_ai(
    sessions: sessionmaker[Session],
    *,
    base_url: str,
    chat_model: str,
    embed_model: str,
    cache_dir: Path,
    initial_delay: float = 30.0,
    refresh_seconds: float = 1800.0,
) -> SemanticIndex:
    index = SemanticIndex(base_url=base_url, model=embed_model, cache_dir=cache_dir)
    configure_index(index)

    def run() -> None:
        time.sleep(initial_delay)
        LOGGER.info("help_ai_chat_model_warm", extra={"loaded": warm_chat_model(base_url, chat_model)})
        while True:
            try:
                with sessions() as session:
                    docs = corpus(session)
                added = index.ensure(docs)
                LOGGER.info("help_ai_index_refreshed", extra={"added": added, **index.stats()})
            except Exception:  # noqa: BLE001
                LOGGER.exception("help_ai_index_failed")
            time.sleep(refresh_seconds)

    threading.Thread(target=run, name="help-ai-runtime", daemon=True).start()
    return index
