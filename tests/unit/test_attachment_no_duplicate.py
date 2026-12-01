"""Edit/WhatsApp must not stack duplicate attachments of the same type."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from airfare_management.api.main import _persist_ticket_pdf_attachment
from airfare_management.infrastructure.schema import AttachmentRow, Base


def test_persist_ticket_pdf_idempotent_and_replaces() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    root = Path(".")
    ticket_id = str(uuid4())
    pdf_a = b"%PDF-1.4 same-bytes-test\n%%EOF\n"
    pdf_b = b"%PDF-1.4 other-bytes-test\n%%EOF\n"

    first = _persist_ticket_pdf_attachment(
        session, root, ticket_id=ticket_id, content=pdf_a, filename="a.pdf"
    )
    again = _persist_ticket_pdf_attachment(
        session, root, ticket_id=ticket_id, content=pdf_a, filename="a-again.pdf"
    )
    assert first.id == again.id

    replaced = _persist_ticket_pdf_attachment(
        session, root, ticket_id=ticket_id, content=pdf_b, filename="b.pdf"
    )
    assert replaced.id != first.id

    active = list(
        session.scalars(
            select(AttachmentRow).where(
                AttachmentRow.entity_id == ticket_id,
                AttachmentRow.deleted_at.is_(None),
                AttachmentRow.entity_type == "ticket",
            )
        )
    )
    assert len(active) == 1
    assert active[0].id == replaced.id
    assert session.scalar(
        select(AttachmentRow).where(AttachmentRow.id == first.id)
    ).deleted_at is not None
