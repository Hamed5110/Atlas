"""Application-layer ports for hottest ticket / WhatsApp notify paths.

Target: use-cases call these protocols instead of importing ORM rows directly.
Infrastructure adapters implement the ports (wired in api composition root).

See docs/APPLICATION_ARCHITECTURE_BLUEPRINT.md §2 and phase P4.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID


class TicketLookupPort(Protocol):
    """Read a non-deleted ticket by id."""

    def get_active(self, ticket_id: UUID) -> object | None: ...


class AttachmentStorePort(Protocol):
    """Persist ticket-related PDFs with unique storage keys."""

    def store_pdf(
        self,
        *,
        entity_type: str,
        entity_id: str,
        filename: str,
        content: bytes,
        created_by: str | None = None,
    ) -> object: ...


class WhatsAppNotifyPort(Protocol):
    """Fan-out allocation WhatsApp text + media (one file per message)."""

    def notify_allocation(
        self,
        *,
        recipients: list[str],
        caption: str,
        media_items: list[tuple[str, bytes, str]],
    ) -> dict: ...
