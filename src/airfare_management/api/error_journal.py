"""Durable journal of failed API requests, reviewable through the admin API.

Only metadata is kept (route, status, error code, message, correlation id) — never request
bodies or submitted values — so the journal is safe to show to administrators.
"""

from __future__ import annotations

import json
import threading
from collections import Counter, deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

IGNORED_STATUSES = frozenset({401})
_MAX_MESSAGE = 500


class ErrorJournal:
    """Thread-safe ring buffer mirrored to a size-rotated JSON-lines file."""

    def __init__(
        self,
        path: Path | None,
        *,
        memory: int = 1000,
        max_bytes: int = 5 * 1024 * 1024,
        backups: int = 3,
    ) -> None:
        self._path = path
        self._max_bytes = max_bytes
        self._backups = backups
        self._lock = threading.Lock()
        self._entries: deque[dict[str, Any]] = deque(maxlen=memory)
        self._load_tail()

    def _load_tail(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            lines = self._path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for line in lines[-(self._entries.maxlen or 0) :]:
            try:
                self._entries.append(json.loads(line))
            except ValueError:
                continue

    def _rotate(self) -> None:
        assert self._path is not None
        for index in range(self._backups - 1, 0, -1):
            older = self._path.with_suffix(f"{self._path.suffix}.{index}")
            if older.exists():
                older.replace(self._path.with_suffix(f"{self._path.suffix}.{index + 1}"))
        self._path.replace(self._path.with_suffix(f"{self._path.suffix}.1"))

    def record(
        self,
        *,
        method: str,
        path: str,
        route: str | None,
        status: int,
        duration_ms: float,
        correlation_id: str,
        code: str | None = None,
        message: str | None = None,
        fields: list[str] | None = None,
    ) -> None:
        """Store one failed request; 401s are expected traffic and skipped."""
        if status < 400 or status in IGNORED_STATUSES:
            return
        entry = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "method": method,
            "path": path,
            "route": route or path,
            "status": status,
            "duration_ms": duration_ms,
            "correlation_id": correlation_id,
            "code": code or ("server_error" if status >= 500 else "request_rejected"),
            "message": (message or "")[:_MAX_MESSAGE],
            "fields": (fields or [])[:20],
        }
        with self._lock:
            self._entries.append(entry)
            if self._path is None:
                return
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                if self._path.exists() and self._path.stat().st_size >= self._max_bytes:
                    self._rotate()
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def recent(
        self,
        *,
        limit: int = 100,
        min_status: int = 400,
        route_contains: str = "",
        since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Newest-first entries matching the filters."""
        needle = route_contains.lower()
        cutoff = since.isoformat(timespec="seconds") if since else ""
        with self._lock:
            entries = list(self._entries)
        matched = [
            e
            for e in reversed(entries)
            if e["status"] >= min_status
            and (not needle or needle in e["route"].lower() or needle in e["path"].lower())
            and (not cutoff or e["at"] >= cutoff)
        ]
        return matched[:limit]

    def summary(self, *, since: datetime | None = None) -> dict[str, Any]:
        """Failures grouped by route, status and error code, most frequent first."""
        entries = self.recent(limit=10_000, since=since)
        groups: Counter[tuple[str, str, int, str]] = Counter(
            (e["method"], e["route"], e["status"], e["code"]) for e in entries
        )
        latest: dict[tuple[str, str, int, str], dict[str, Any]] = {}
        for e in entries:
            latest.setdefault((e["method"], e["route"], e["status"], e["code"]), e)
        return {
            "total": len(entries),
            "server_errors": sum(1 for e in entries if e["status"] >= 500),
            "groups": [
                {
                    "method": key[0],
                    "route": key[1],
                    "status": key[2],
                    "code": key[3],
                    "count": count,
                    "last_at": latest[key]["at"],
                    "last_message": latest[key]["message"],
                    "last_fields": latest[key]["fields"],
                }
                for key, count in groups.most_common()
            ],
        }
