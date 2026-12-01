"""Meaning-based search over the help corpus with local Ollama embeddings (nomic-embed-text).

Keyword search misses "my team did not get the late message" vs. "WhatsApp alerts to reporting
managers". Embeddings match on meaning. Vectors are cached on disk by text hash, so only new or
changed chunks are embedded; the index builds in a background thread and search simply falls
back to keywords until it is ready or when Ollama is offline.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
import urllib.error
import urllib.request
from array import array
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)

EMBED_MODEL = "nomic-embed-text"
MAX_EMBED_CHARS = 1500
BATCH = 16
# Engineering detail (table columns, endpoint lists) only adds noise to meaning search.
SKIP_SOURCES = frozenset({"schema", "api"})
_DOC_PREFIX = "search_document: "
_QUERY_PREFIX = "search_query: "


def _unit(values: Iterable[float]) -> array:
    vec = array("f", values)
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return array("f", (v / norm for v in vec))


def _dot(a: array, b: array) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def doc_text(doc: dict[str, Any]) -> str:
    title = str(doc.get("title") or "")
    body = str(doc.get("text") or "")
    if body.startswith(title):
        body = body[len(title) :].lstrip(". ")
    return f"{title}\n{body}"[:MAX_EMBED_CHARS]


class SemanticIndex:
    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = EMBED_MODEL,
        cache_dir: Path | None = None,
        embedder: Callable[[list[str]], list[list[float]] | None] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.cache_path = cache_dir / f"{model.replace(':', '_').replace('/', '_')}.jsonl" if cache_dir else None
        self._embedder = embedder
        self._vectors: dict[str, array] = {}
        self._lock = threading.Lock()
        self._building = False
        self._loaded = False
        self.last_error = ""
        self.offline_until = 0.0

    # -- embedding -------------------------------------------------------------------------
    def embed(self, texts: list[str], *, timeout: float = 120.0) -> list[list[float]] | None:
        if self._embedder is not None:
            return self._embedder(texts)
        if time.monotonic() < self.offline_until:
            return None
        body = json.dumps({"model": self.model, "input": texts, "keep_alive": "30m"}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/embed", data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            self.last_error = str(exc)
            self.offline_until = time.monotonic() + 60
            return None
        vectors = data.get("embeddings")
        return vectors if isinstance(vectors, list) and len(vectors) == len(texts) else None

    def _key(self, text: str) -> str:
        return hashlib.sha1(f"{self.model}\n{text}".encode()).hexdigest()  # noqa: S324

    def _doc_key(self, doc: dict[str, Any]) -> str:
        key = doc.get("_sem_key")
        if not key:
            key = doc["_sem_key"] = self._key(doc_text(doc))
        return key

    # -- cache -----------------------------------------------------------------------------
    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self.cache_path is None or not self.cache_path.is_file():
            return
        try:
            with self.cache_path.open(encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                        self._vectors[row["h"]] = _unit(row["v"])
                    except (ValueError, KeyError, TypeError):
                        continue
        except OSError as exc:
            LOGGER.warning("semantic_cache_unreadable", extra={"error": str(exc)})

    def _append(self, rows: list[tuple[str, list[float]]]) -> None:
        if self.cache_path is None:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_path.open("a", encoding="utf-8") as handle:
                for key, vec in rows:
                    handle.write(json.dumps({"h": key, "v": [round(v, 5) for v in vec]}) + "\n")
        except OSError as exc:
            LOGGER.warning("semantic_cache_write_failed", extra={"error": str(exc)})

    # -- build / search ----------------------------------------------------------------------
    def missing(self, docs: list[dict[str, Any]]) -> list[tuple[str, str]]:
        with self._lock:
            self._load()
            out: dict[str, str] = {}
            for doc in docs:
                if doc.get("source") in SKIP_SOURCES:
                    continue
                key = self._doc_key(doc)
                if key not in self._vectors:
                    out.setdefault(key, doc_text(doc))
            return list(out.items())

    def ensure(self, docs: list[dict[str, Any]], *, max_seconds: float | None = None) -> int:
        """Embed docs not yet in the index; returns how many were added."""
        todo = self.missing(docs)
        added = 0
        started = time.monotonic()
        for i in range(0, len(todo), BATCH):
            if max_seconds is not None and time.monotonic() - started > max_seconds:
                break
            batch = todo[i : i + BATCH]
            vectors = self.embed([_DOC_PREFIX + text for _, text in batch])
            if vectors is None:
                break
            rows = [(key, vec) for (key, _), vec in zip(batch, vectors, strict=True)]
            with self._lock:
                for key, vec in rows:
                    self._vectors[key] = _unit(vec)
            self._append(rows)
            added += len(rows)
        return added

    def build_background(self, docs_provider: Callable[[], list[dict[str, Any]]]) -> bool:
        """Start a background build unless one is running."""
        with self._lock:
            if self._building:
                return False
            self._building = True

        def run() -> None:
            try:
                docs = docs_provider()
                added = self.ensure(docs)
                LOGGER.info("semantic_index_built", extra={"added": added, "size": len(self._vectors)})
            except Exception:  # noqa: BLE001
                LOGGER.exception("semantic_index_build_failed")
            finally:
                with self._lock:
                    self._building = False

        threading.Thread(target=run, name="semantic-index", daemon=True).start()
        return True

    def search(
        self, query: str, docs: list[dict[str, Any]], *, top: int = 30, min_score: float = 0.45
    ) -> list[tuple[dict[str, Any], float]]:
        """(doc, cosine) for indexed docs most similar to the query; empty when unavailable."""
        with self._lock:
            self._load()
            if not self._vectors:
                return []
        vectors = self.embed([_QUERY_PREFIX + query], timeout=10.0)
        if not vectors:
            return []
        q = _unit(vectors[0])
        scored: list[tuple[dict[str, Any], float]] = []
        with self._lock:
            for doc in docs:
                if doc.get("source") in SKIP_SOURCES:
                    continue
                vec = self._vectors.get(self._doc_key(doc))
                if vec is None:
                    continue
                score = _dot(q, vec)
                if score >= min_score:
                    scored.append((doc, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            self._load()
            return {
                "model": self.model,
                "vectors": len(self._vectors),
                "building": self._building,
                "last_error": self.last_error,
            }


_index: SemanticIndex | None = None
_index_lock = threading.Lock()


def configure_index(index: SemanticIndex | None) -> None:
    global _index
    with _index_lock:
        _index = index


def get_index() -> SemanticIndex | None:
    return _index
