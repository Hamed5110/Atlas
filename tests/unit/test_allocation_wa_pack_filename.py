"""WhatsApp pack PDF filename mirrors selected A4 / Ticket / Leave ticks."""

from __future__ import annotations

from airfare_management.api import main as api_main


def test_single_leave_settlement_name() -> None:
    name = api_main._allocation_wa_pack_filename(
        code="T-000062",
        include_slip=False,
        include_ticket_doc=False,
        include_leave_doc=True,
    )
    assert name == "Leave-Settlement-T-000062.pdf"


def test_single_ticket_document_name() -> None:
    name = api_main._allocation_wa_pack_filename(
        code="T-000062",
        include_slip=False,
        include_ticket_doc=True,
        include_leave_doc=False,
    )
    assert name == "Ticket-Document-T-000062.pdf"


def test_single_a4_allocation_name() -> None:
    name = api_main._allocation_wa_pack_filename(
        code="T-000062",
        include_slip=True,
        include_ticket_doc=False,
        include_leave_doc=False,
    )
    assert name == "A4-Allocation-T-000062.pdf"


def test_multiple_parts_all_documents() -> None:
    name = api_main._allocation_wa_pack_filename(
        code="T-000062",
        include_slip=True,
        include_ticket_doc=True,
        include_leave_doc=False,
    )
    assert name == "All-Documents-T-000062.pdf"


def test_all_three_all_documents() -> None:
    name = api_main._allocation_wa_pack_filename(
        code="0173-T-000062",
        include_slip=True,
        include_ticket_doc=True,
        include_leave_doc=True,
    )
    assert name == "All-Documents-0173-T-000062.pdf"


def test_explicit_merged_name() -> None:
    name = api_main._allocation_wa_pack_filename(
        code="T-000067",
        include_slip=True,
        include_ticket_doc=True,
        include_leave_doc=True,
        include_merged=True,
    )
    assert name == "Merged-T-000067.pdf"
