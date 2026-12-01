"""Grounded answers: coverage gate, web fallback + learning, help endpoints, system knowledge."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from airfare_management.ai_agent import grounded, web_research
from airfare_management.ai_agent.semantic_index import configure_index
from airfare_management.application.help_knowledge import (
    configure_system_sources,
    help_docs,
    sync_help_library,
)
from airfare_management.application.system_knowledge import build_system_sources
from airfare_management.infrastructure.database import AuditRow
from airfare_management.infrastructure.ops_store_schema import AiHelpChunkRow
from airfare_management.infrastructure.schema import (
    AiLearningEventRow,
    CompanyRow,
    LookupRow,
    PreferenceRow,
)

WEB_HIT = {
    "ok": True,
    "query": "",
    "summary": "Online research (cited):\n• Manama is the capital of Bahrain.",
    "citations": [{"title": "Manama", "url": "https://en.wikipedia.org/wiki/Manama"}],
}


@pytest.fixture(autouse=True)
def _no_app_system_sources() -> None:
    """create_app() registers live sources and a semantic index globally; earlier tests leave them."""
    configure_system_sources(None)
    configure_index(None)
    grounded._answer_cache.clear()
    yield
    configure_system_sources(None)
    configure_index(None)
    grounded._answer_cache.clear()


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://")
    for model in (AiHelpChunkRow, AiLearningEventRow, AuditRow, CompanyRow, LookupRow, PreferenceRow):
        model.__table__.create(engine)
    with Session(engine) as db:
        yield db


@pytest.fixture
def guide(tmp_path: Path, session: Session) -> Path:
    help_dir = tmp_path / "help"
    help_dir.mkdir()
    (help_dir / "guide.md").write_text(
        "# Guide\n\n## Account locked\n\nAn administrator can unlock the account on Users & Access.",
        encoding="utf-8",
    )
    sync_help_library(session, doc_paths=str(tmp_path), exclude="")
    session.commit()
    return tmp_path


def test_coverage_counts_topical_words_in_top_hits() -> None:
    hits = [{"title": "Account locked", "text": "Unlock it on Users & Access."}]
    assert grounded.coverage("How do I unlock a locked account?", hits) == 1.0
    assert grounded.coverage("How do I unlock a locked printer?", hits) == pytest.approx(2 / 3)
    assert grounded.coverage("What is the capital of Bahrain?", hits) == 0.0
    assert grounded.coverage("how do I", hits) == 1.0


def test_answer_only_keeps_answer_and_next() -> None:
    reply = "### Think\nhmm\n### Logic\nsteps\n### Answer\nOpen Users & Access.\n### Next\n- Click Unlock"
    assert grounded.answer_only(reply) == "Open Users & Access.\n\n**Next**\n- Click Unlock"
    assert grounded.answer_only("Plain reply") == "Plain reply"
    inline = "### Think → why ### Logic → steps ### Answer → Click Theme. ### Next → Refresh."
    assert grounded.answer_only(inline) == "Click Theme.\n\n**Next**\nRefresh."


def test_local_answer_does_not_search_the_web(
    guide: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(web_research, "research_online", lambda q, **_: calls.append(q) or WEB_HIT)
    monkeypatch.setattr(
        "airfare_management.ai_agent.local_llm.synthesize",
        lambda **kw: {"ok": True, "reply": "### Answer\nAsk an administrator to unlock it.", "provider": "ollama"},
    )
    result = grounded.answer_help_question(session, "my account is locked, how to unlock?", actor="u1")
    assert calls == []
    assert result["searched_web"] is False
    assert result["answer"] == "Ask an administrator to unlock it."
    assert result["sources"][0]["source"] == "help_guide"


def test_unknown_question_searches_web_and_learns(
    guide: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(web_research, "research_online", lambda q, **_: {**WEB_HIT, "query": q})
    seen_facts: list[str] = []

    def fake_synthesize(**kw: object) -> dict[str, object]:
        seen_facts.append(str(kw["tool_context"]))
        return {"ok": True, "reply": "From a web search: Manama.", "provider": "ollama"}

    monkeypatch.setattr("airfare_management.ai_agent.local_llm.synthesize", fake_synthesize)
    result = grounded.answer_help_question(session, "What is the capital of Bahrain?", actor="u1")
    session.commit()

    assert result["searched_web"] is True
    assert result["citations"][0]["url"].startswith("https://en.wikipedia.org/")
    assert "WEB SEARCH" in seen_facts[0]
    learned = session.scalars(select(AiLearningEventRow.event_type)).all()
    assert "research" in " ".join(learned)


def test_web_answer_leaves_out_unrelated_local_sections(
    guide: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(web_research, "research_online", lambda q, **_: {**WEB_HIT, "query": q})
    seen: list[str] = []
    monkeypatch.setattr(
        "airfare_management.ai_agent.local_llm.synthesize",
        lambda **kw: seen.append(str(kw["tool_context"]["facts"])) or {"ok": True, "reply": "Manama."},
    )
    result = grounded.answer_help_question(session, "Which account locks the capital of Bahrain?", actor="u1")
    assert result["searched_web"] is True
    assert result["sources"] == []
    assert "Users & Access" not in seen[0]


def test_live_value_question_ranks_current_settings_first(session: Session) -> None:
    from airfare_management.ai_agent.knowledge_brain import recall

    configure_system_sources(
        lambda db: [("system/settings", "# Current company settings\n\n- accrual frequency (accrual_frequency) is currently set to: daily")]
    )
    try:
        sync_help_library(session, doc_paths=str(Path(__file__).parent / "_none"), exclude="")
        session.commit()
    finally:
        configure_system_sources(None)
    hits = recall("What is our accrual frequency?", session=session, limit=3)["hits"]
    assert hits[0]["source"] == "system"
    assert "currently set to: daily" in hits[0]["text"]


def test_unanswerable_question_is_saved_as_gap(guide: Path, session: Session) -> None:
    result = grounded.answer_help_question(session, "zebra quantum warpdrive calibration", actor="u1")
    session.commit()
    assert "could not find" in result["answer"]
    gaps = session.scalars(
        select(AiLearningEventRow).where(AiLearningEventRow.event_type == "knowledge_gap")
    ).all()
    assert len(gaps) == 1 and "warpdrive" in gaps[0].summary


def test_system_sources_capture_settings_lookups_companies_without_secrets(
    tmp_path: Path, session: Session
) -> None:
    session.add_all(
        [
            PreferenceRow(scope_type="global", scope_id="", preference_key="accrual_frequency", value="daily"),
            PreferenceRow(scope_type="global", scope_id="", preference_key="whatsapp_api_key", value="s3cr3t"),
            LookupRow(lookup_type="department", code="FIN", name="Finance", active=True),
            CompanyRow(code="ATLAS", name="Atlas Aluminum", currency="BHD"),
        ]
    )
    session.commit()
    messages = tmp_path / "messages.ts"
    messages.write_text(
        'const en: Dict = {\n  "nav.users": "Users & Access",\n  "page.users.title": "Users & Access",\n'
        '  "page.users.subtitle": "Accounts and roles",\n};\nconst ar: Dict = {\n  "nav.users": "x",\n};\n',
        encoding="utf-8",
    )
    routes = [("GET", "/v1/employees", "List employees"), ("POST", "/v1/help/ask", "Ask help")]
    sources = dict(build_system_sources(session, routes=routes, messages_path=messages))

    assert "accrual frequency (accrual_frequency) is currently set to: daily" in sources["system/settings"]
    assert "s3cr3t" not in sources["system/settings"]
    assert "Finance" in sources["system/lookups"]
    assert "Atlas Aluminum" in sources["system/companies"]
    assert "**Users & Access**: Accounts and roles" in sources["system/screens"]
    assert "GET /v1/employees — List employees" in sources["system/api/employees"]


def test_system_sources_sync_into_help_library(tmp_path: Path, session: Session) -> None:
    configure_system_sources(lambda db: [("system/settings", "# Current company settings\n\n- rate = 150")])
    try:
        first = sync_help_library(session, doc_paths=str(tmp_path), exclude="")
        again = sync_help_library(session, doc_paths=str(tmp_path), exclude="")
        session.commit()
    finally:
        configure_system_sources(None)
    assert (first["system_sources"], first["added"]) == (1, 1)
    assert again["unchanged"] == 1
    assert [d["source"] for d in help_docs(session)] == ["system"]


def test_help_endpoints_need_sign_in_and_serve_any_user(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    assert client.get("/v1/help/guide").status_code in {401, 403}
    assert client.post("/v1/help/ask", json={"question": "how to unlock"}).status_code in {401, 403}

    guide = client.get("/v1/help/guide", headers=admin_headers)
    assert guide.status_code == 200
    assert set(guide.json()) == {"sections", "library"}

    assert client.post("/v1/help/ask", headers=admin_headers, json={"question": "x"}).status_code == 422
    first = client.post("/v1/help/ask", headers=admin_headers, json={"question": "zebra warpdrive"})
    assert first.status_code == 200, first.text
    assert client.post("/v1/help/ask", headers=admin_headers, json={"question": "again now"}).status_code == 429


def test_helpful_vote_turns_the_answer_into_recallable_knowledge(
    guide: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from airfare_management.ai_agent.knowledge_brain import recall

    monkeypatch.setattr(
        "airfare_management.ai_agent.local_llm.synthesize",
        lambda **kw: {"ok": True, "reply": "Users & Access, then Unlock.", "provider": "ollama"},
    )
    result = grounded.answer_help_question(session, "how to unlock a locked account", actor="amy", actor_id="u1")
    assert result["answer_id"]
    before = recall("unlock a locked account", session=session, limit=10)["hits"]
    assert not any(h["title"].startswith("Confirmed answer") for h in before)

    assert grounded.rate_answer(session, result["answer_id"], helpful=True, note="", actor_id="u2", actor="x") == {
        "recorded": False
    }
    assert grounded.rate_answer(session, result["answer_id"], helpful=True, note="", actor_id="u1", actor="amy")[
        "recorded"
    ]
    session.commit()
    after = recall("unlock a locked account", session=session, limit=10)["hits"]
    confirmed = [h for h in after if h["title"].startswith("Confirmed answer")]
    assert len(confirmed) == 1 and "Users & Access, then Unlock." in confirmed[0]["text"]


def test_unhelpful_vote_becomes_a_gap_and_is_never_recalled(
    guide: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from airfare_management.ai_agent.knowledge_brain import _learning_docs

    monkeypatch.setattr(
        "airfare_management.ai_agent.local_llm.synthesize",
        lambda **kw: {"ok": True, "reply": "Wrong steps.", "provider": "ollama"},
    )
    result = grounded.answer_help_question(session, "how to unlock a locked account", actor="amy", actor_id="u1")
    grounded.rate_answer(session, result["answer_id"], helpful=False, note="did not work", actor_id="u1", actor="amy")
    grounded.record_gap(session, "zebra warpdrive", actor="amy")
    session.commit()

    docs = _learning_docs(session)
    assert not any("Wrong steps" in d["text"] or "Unanswered question" in d["text"] for d in docs)
    gaps = session.scalars(select(AiLearningEventRow).where(AiLearningEventRow.event_type == "knowledge_gap")).all()
    assert {g.details["question"] for g in gaps} == {"how to unlock a locked account", "zebra warpdrive"}


def test_learning_docs_skip_repeated_diagnoses(session: Session) -> None:
    from airfare_management.ai_agent.knowledge_brain import _learning_docs

    for _ in range(5):
        session.add(AiLearningEventRow(event_type="diagnosis", check_code="stale_ticket", summary="3 stale tickets"))
    session.commit()
    assert len(_learning_docs(session)) == 1


def test_help_feedback_endpoint_rejects_unknown_answers(client: TestClient, admin_headers: dict[str, str]) -> None:
    body = {"answer_id": "no-such-answer", "helpful": True}
    assert client.post("/v1/help/feedback", json=body).status_code in {401, 403}
    assert client.post("/v1/help/feedback", headers=admin_headers, json=body).status_code == 404
    assert client.post("/v1/help/feedback", headers=admin_headers, json={"helpful": True}).status_code == 422
