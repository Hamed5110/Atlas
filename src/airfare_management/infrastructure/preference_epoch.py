"""In-process preference cache that cannot store a read from before a write."""

from __future__ import annotations

import time
from typing import Any


class EpochPreferenceCache:
    """Short-lived preference documents, dropped when a save starts during the read.

    ``effective`` reads merge several rows and then store the result. A save that
    lands while that read is in flight used to be overwritten for the whole TTL,
    so a theme click painted, then snapped back. ``begin`` captures the epoch;
    ``store`` keeps the document only when no ``clear`` happened since.
    """

    def __init__(self) -> None:
        """Start empty at epoch 0."""
        self._items: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
        self._epoch = 0

    def clear(self) -> None:
        """Forget every document and invalidate reads already in progress."""
        self._epoch += 1
        self._items.clear()

    def begin(self) -> int:
        """Epoch a read must still match when it finishes."""
        return self._epoch

    def read(self, key: tuple[Any, ...], now: float | None = None) -> dict[str, Any] | None:
        """Return a fresh document, or None when missing or expired."""
        hit = self._items.get(key)
        if hit is None or hit[0] <= (time.monotonic() if now is None else now):
            self._items.pop(key, None)
            return None
        return hit[1]

    def store(
        self,
        key: tuple[Any, ...],
        value: dict[str, Any],
        *,
        ttl: float,
        epoch: int,
        now: float | None = None,
    ) -> bool:
        """Store ``value`` only if ``epoch`` is still current. Returns whether it was stored."""
        if epoch != self._epoch:
            return False
        moment = time.monotonic() if now is None else now
        self._items[key] = (moment + ttl, value)
        return True
