"""Local AI brain must rank Settlement / Ticket Cost facts first (IQ200 desk)."""

from __future__ import annotations

from airfare_management.ai_agent.knowledge_brain import DOMAIN_FACTS, recall
from airfare_management.ai_agent.local_llm import SYSTEM_PROMPT
from airfare_management.ai_agent.product_knowledge import KNOWLEDGE_VERSION


def test_knowledge_version_v23() -> None:
    assert KNOWLEDGE_VERSION.endswith("v23")


def test_settlement_and_ticket_standard_facts_present() -> None:
    ids = {f["id"] for f in DOMAIN_FACTS}
    assert "fact_settlement_company_pays_net" in ids
    assert "fact_ticket_standard_report" in ids
    assert "fact_human_desk_voice" in ids
    assert "fact_hr_form_builder" in ids
    assert "fact_printformat_zones" in ids
    assert "fact_printformat_howto" in ids
    assert "fact_letterhead_logo_print" in ids


def test_system_prompt_is_human_desk_voice() -> None:
    assert "office colleague" in SYSTEM_PROMPT
    assert "Company pays" in SYSTEM_PROMPT
    assert "BHD" in SYSTEM_PROMPT
    assert "As an AI" in SYSTEM_PROMPT  # forbidden phrase listed so model avoids it
    assert "/hr-forms" in SYSTEM_PROMPT
    assert "print_include" in SYSTEM_PROMPT


def test_recall_net_amount_ranks_settlement_fact_first() -> None:
    result = recall("what is net amount on ticket cost settlement company pays", limit=5)
    hits = result["hits"]
    assert hits, "expected brain hits"
    top = hits[0]
    title = str(top.get("title") or "")
    assert "Company pays" in title or "Net amount" in title
    assert top.get("score", 0) > 0


def test_recall_form_builder_ranks_print_facts() -> None:
    result = recall("how to build new form with print format print zone", limit=5)
    hits = result["hits"]
    assert hits
    blob = " ".join(f"{h.get('title')} {h.get('text')}" for h in hits).casefold()
    assert "form" in blob and ("print" in blob or "zone" in blob)


def test_settlement_desk_answer_is_deterministic() -> None:
    from airfare_management.ai_agent.smart_agent import _settlement_desk_answer

    reply = _settlement_desk_answer(
        "What is Net amount on Ticket Cost? Link Settlement payment options."
    )
    assert reply is not None
    assert "Net amount" in reply
    assert "67.290" in reply
    assert "0.000" in reply
    assert "300.000" in reply
    assert _settlement_desk_answer("how do I unlock a user") is None


def test_hr_form_print_desk_answer_is_deterministic() -> None:
    from airfare_management.ai_agent.smart_agent import _hr_form_print_desk_answer

    build = _hr_form_print_desk_answer(
        "Teach me how to build a new form with printformat in HR Form Builder"
    )
    assert build is not None
    assert "/hr-forms" in build
    assert "Seed defaults" in build
    assert "print_include" in build or "Print on PDF" in build
    assert "print_zone" in build

    modify = _hr_form_print_desk_answer(
        "User asked to modify the print format — move amount to particulars half align right"
    )
    assert modify is not None
    assert "Save schema" in modify
    assert "particulars" in modify

    assert _hr_form_print_desk_answer("how do I unlock a user") is None
