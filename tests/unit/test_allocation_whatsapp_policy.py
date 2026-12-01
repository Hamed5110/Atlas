"""Allocation WhatsApp policy: one PDF pack + full (pre-short) message body."""

from __future__ import annotations

from airfare_management.application.allocation_whatsapp import (
    AllocationWaPolicy,
    build_allocation_wa_caption,
    build_allocation_wa_text,
)


def test_default_policy_is_single_pack() -> None:
    p = AllocationWaPolicy()
    assert p.attachment_mode == "single_pack"
    assert p.send_text is True
    assert p.caption_style == "detailed"


def test_caption_pack_vs_slip() -> None:
    pack = build_allocation_wa_caption(ticket_code="T-1", style="detailed", pack=True)
    slip = build_allocation_wa_caption(ticket_code="T-1", style="detailed", pack=False)
    assert pack == "ATLAS allocation T-1 — one PDF: slip + ticket + leave"
    assert slip == "ATLAS allocation T-1 — A4 print slip"


def test_short_style_coerced_to_full_message() -> None:
    """Short Meta-utility line removed — style=short still yields the full body."""
    text = build_allocation_wa_text(
        purpose="issue",
        ticket_code="T-000029",
        employee_label="0032 — RAVINDRA GUPTA",
        travel_date="2026-11-15",
        leave_start="2026-11-15",
        leave_end="2027-01-16",
        origin="BAH",
        destination="LKO",
        trip_label="Round trip",
        ticket_amount="227.47",
        entitlement="150",
        excess="77.47",
        settlement="CONVERT_TO_LOAN",
        approval_ref="SAYED",
        pack_attached=True,
        style="short",
    )
    assert text.startswith("ATLAS Airfare Allocation — approval request")
    assert "Ticket: T-000029" in text
    assert "Employee: 0032 — RAVINDRA GUPTA" in text
    assert "Travel date: 2026-11-15" in text
    assert "Leave: 2026-11-15 → 2027-01-16" in text
    assert "Route: BAH → LKO" in text
    assert "Trip: Round trip" in text
    assert "Ticket amount: 227.47" in text
    assert "Entitlement: 150" in text
    assert "Excess: 77.47" in text
    assert "Settlement: CONVERT_TO_LOAN" in text
    assert "Approval authority: SAYED" in text
    assert "Please review and approve this airfare allocation." in text
    assert "A4 allocation slip PDF is attached when WhatsApp delivery succeeds." in text
    assert "Ticket document and Leave settlement are attached when uploaded on the ticket." in text
    assert "Awaiting approval." not in text
    assert "Fare BHD" not in text


def test_update_headline() -> None:
    text = build_allocation_wa_text(
        purpose="update",
        ticket_code="T000051",
        employee_label="0003",
        travel_date="2026-11-15",
        leave_start=None,
        leave_end=None,
        origin="BAH",
        destination="LKO",
        trip_label="",
        ticket_amount="150",
        entitlement="150",
        excess="0",
        settlement="SELF_PAID",
        approval_ref="",
        pack_attached=True,
        style="detailed",
    )
    assert text.startswith("ATLAS Airfare Allocation — ticket updated")
    assert "Please review the updated airfare allocation." in text
    assert "Leave:" not in text
