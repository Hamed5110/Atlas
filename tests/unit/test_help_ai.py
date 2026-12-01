"""Help assistant intelligence: understanding, screen knowledge, meaning search and answer styles."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import pytest

from airfare_management.ai_agent import grounded, knowledge_brain
from airfare_management.ai_agent.semantic_index import SemanticIndex, configure_index
from airfare_management.ai_agent.ui_knowledge import extract_screen
from airfare_management.ai_agent.understand import clean_text, understand


def test_clean_text_fixes_typos_and_phrases() -> None:
    assert clean_text("whats app perport to managar") == "whatsapp report to manager"
    assert clean_text("Attendence over time for (R) shift") == "Attendance overtime for route shift shift"


@pytest.mark.parametrize(
    ("question", "intent", "style"),
    [
        ("how do I add manager whatsapp number", "how_to", "steps"),
        ("manager did not get the late message", "troubleshoot", "simple"),
        ("what is a route shift", "what_is", "simple"),
        ("how many employees do we have", "live_data", "simple"),
        ("when are late alerts sent", "when", "simple"),
        ("what is overtime, give an example", "what_is", "example"),
    ],
)
def test_intent_and_default_style(question: str, intent: str, style: str) -> None:
    u = understand(question)
    assert (u.intent, u.style) == (intent, style)


def test_glossary_expands_shorthand_for_search_only() -> None:
    u = understand("OT for RM")
    assert "overtime" in u.search_query and "reporting manager" in u.search_query
    assert u.cleaned == "OT for RM"


def test_follow_up_merges_previous_question() -> None:
    history = [{"question": "how do I assign a shift", "answer": "Open Time Tracking..."}]
    u = understand("and for route shift?", history=history)
    assert u.follow_up and "assign a shift" in u.search_query and "route shift" in u.search_query

    simpler = understand("explain simpler", history=history)
    assert simpler.follow_up and simpler.style == "simple"
    assert simpler.topic == "how do I assign a shift" and simpler.intent == "how_to"


def test_explicit_style_wins() -> None:
    assert understand("how do I add a shift", style="detailed").style == "detailed"


SCREEN = """
export default function Page() {
  return (
    <>
      <PageHeader title={t("page.demo.title")} subtitle="Demo screen" />
      {tab === "shifts" && (
        <Card>
          <CardTitle>Shift Master</CardTitle>
          <Button onClick={() => open()}>New shift</Button>
          <TH>{t("col.code")}</TH>
          <Dialog open={o} title={editing ? t("dlg.edit") : t("dlg.new")}>
            <Field label="Start" hint="Shift start time"><input /></Field>
            <Button>Save</Button>
          </Dialog>
          <Field label="Search"><input /></Field>
        </Card>
      )}
    </>
  );
}
const tabs = [{ id: "shifts", label: t("tab.shifts") }];
"""
MSGS = {"page.demo.title": "Demo", "col.code": "Code", "dlg.edit": "Edit shift", "dlg.new": "New shift",
        "tab.shifts": "Shifts"}


def test_extract_screen_tabs_dialogs_and_ternary_titles() -> None:
    md = extract_screen(SCREEN, route="/demo", msgs=MSGS, menu="Demo menu").markdown()
    assert md.startswith("# Screen: Demo")
    assert "Menu: Demo menu. Address /demo. Demo screen" in md
    tab, popups = md.split("## Pop-up windows (dialogs)")
    assert "## Tab: Shifts" in tab and "### Shift Master" in tab
    assert "Buttons: New shift" in tab and "Table columns: Code" in tab
    assert "- Search" in tab and "Start" not in tab
    assert "### Edit shift / New shift" in popups and "- Start: Shift start time" in popups
    assert "Buttons: Save" in popups


def _fake_embed(texts: list[str]) -> list[list[float]]:
    """Bag-of-words hashing embedder: shared words -> similar vectors."""
    out = []
    for text in texts:
        vec = [0.0] * 64
        for word in text.lower().replace(":", " ").split():
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % 64] += 1.0  # noqa: S324
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        out.append([v / norm for v in vec])
    return out


DOCS: list[dict[str, Any]] = [
    {"id": "a", "source": "help_guide", "title": "Manager WhatsApp numbers", "text": "manager whatsapp number team message"},
    {"id": "b", "source": "help_guide", "title": "Airfare tickets", "text": "airfare ticket allocation entitlement"},
    {"id": "c", "source": "api", "title": "API", "text": "manager whatsapp number endpoint"},
]


def test_semantic_index_ranks_by_meaning_and_caches(tmp_path) -> None:
    calls: list[int] = []

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return _fake_embed(texts)

    index = SemanticIndex(cache_dir=tmp_path, embedder=embed)
    assert index.ensure(DOCS) == 2  # api docs are never embedded
    found = index.search("manager whatsapp number", DOCS, min_score=0.1)
    assert found[0][0]["id"] == "a"
    assert all(doc["source"] != "api" for doc, _ in found)

    reloaded = SemanticIndex(cache_dir=tmp_path, embedder=embed)
    assert reloaded.ensure([dict(d) for d in DOCS]) == 0
    assert reloaded.stats()["vectors"] == 2


def test_recall_fuses_keyword_and_meaning(tmp_path, monkeypatch) -> None:
    index = SemanticIndex(cache_dir=tmp_path, embedder=_fake_embed)
    docs = [dict(d) for d in DOCS]
    index.ensure(docs)
    monkeypatch.setattr(knowledge_brain, "_STATIC_DOCS", knowledge_brain._with_tokens(docs))
    configure_index(index)
    try:
        result = knowledge_brain.recall("manager whatsapp", limit=3)
    finally:
        configure_index(None)
    assert result["retrieval"] == "hybrid"
    assert result["hits"][0]["id"] == "a"
    assert knowledge_brain.recall("manager whatsapp", limit=3)["retrieval"] == "keyword"


def _hit(title: str, text: str, *, source: str = "screen", route: str = "/time-tracking", hid: str = "x") -> dict:
    return {"id": hid, "source": source, "title": title, "text": f"{title}. {text}", "route": route, "score": 1.0}


@pytest.fixture
def fake_llm(monkeypatch):
    seen: dict[str, Any] = {}

    def synthesize(**kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"ok": True, "reply": "Open Time Tracking.", "provider": "ollama"}

    hits = [
        _hit("Screen: Time Tracking › Tab: WhatsApp alerts › Reporting managers",
             "reporting managers manager whatsapp number save", hid="h1"),
        _hit("Screen: Time Tracking › Tab: Shifts › Shift Master", "shift master new shift", hid="h2"),
        _hit("Current company settings", "late is currently set to 15", source="system", route="",
             hid="help:system/settings#0"),
    ]
    monkeypatch.setattr(grounded, "recall", lambda *a, **k: {"hits": hits, "retrieval": "hybrid"})
    monkeypatch.setattr(grounded, "record_answer", lambda *a, **k: "ans-1")
    monkeypatch.setattr(grounded, "record_gap", lambda *a, **k: None)
    monkeypatch.setattr(grounded, "web_fallback", lambda *a, **k: None)
    monkeypatch.setattr("airfare_management.ai_agent.local_llm.synthesize", synthesize)
    grounded._answer_cache.clear()
    return seen


def test_answer_follows_style_and_returns_screen_links(fake_llm) -> None:
    out = grounded.answer_help_question(
        None, "how to add managar whats app number", actor="u", actor_id="1", roles={"HR_MANAGER"}
    )
    assert out["intent"] == "how_to" and out["style"] == "steps"
    assert out["understood_as"] == "how to add manager whatsapp number"
    assert out["screens"] == [{"route": "/time-tracking", "title": "Time Tracking"}]
    assert "numbered steps" in fake_llm["system_prompt"]
    assert fake_llm["ollama_options"]["num_predict"] == grounded._NUM_PREDICT["steps"]
    assert "Current company settings" in fake_llm["tool_context"]["facts"]


def test_employees_do_not_get_live_company_figures(fake_llm) -> None:
    out = grounded.answer_help_question(
        None, "how to add manager whatsapp number", actor="u", actor_id="1", roles={"EMPLOYEE"}, style="simple"
    )
    assert out["style"] == "simple"
    assert "Current company settings" not in fake_llm["tool_context"]["facts"]


def test_follow_up_sends_previous_turn_to_model(fake_llm) -> None:
    history = [{"question": "how to add manager whatsapp number", "answer": "Open Time Tracking, then..."}]
    out = grounded.answer_help_question(None, "explain simpler", actor="u", actor_id="1", history=history)
    assert out["follow_up"] and out["style"] == "simple"
    assert "Earlier answer: Open Time Tracking" in fake_llm["user_message"]


def test_repeated_question_uses_answer_cache(fake_llm) -> None:
    grounded.answer_help_question(None, "how to add a shift", actor="u", actor_id="1")
    fake_llm.clear()
    out = grounded.answer_help_question(None, "how to add a shift", actor="u", actor_id="1")
    assert "answer_cache" in out["tools_used"] and not fake_llm
