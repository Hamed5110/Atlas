"""Help assistant: live application checks, role scoping, plain offline answers, Arabic questions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from airfare_management.ai_agent import grounded, live_status
from airfare_management.ai_agent.semantic_index import configure_index
from airfare_management.ai_agent.ui_knowledge import _COMPONENT_IMPORT
from airfare_management.ai_agent.understand import understand
from airfare_management.application.help_knowledge import discover_help_files
from airfare_management.config import Settings
from airfare_management.infrastructure.ops_store_schema import AiHelpChunkRow

HELP_DOCS = Path(__file__).resolve().parents[2] / "docs" / "help"


@pytest.fixture(autouse=True)
def _clean() -> None:
    configure_index(None)
    grounded._answer_cache.clear()
    yield
    configure_index(None)
    grounded._answer_cache.clear()


@pytest.mark.parametrize(
    ("question", "intent", "expected"),
    [
        ("Is the system working?", "general", True),
        ("is the app down", "general", True),
        ("how many open loans do we have", "live_data", True),
        ("What needs my attention today?", "general", True),
        ("كم عدد القروض المفتوحة", "live_data", True),
        ("هل النظام يعمل", "general", True),
        ("how do I approve a pending request", "how_to", False),
        ("whatsapp message not working", "troubleshoot", True),
        ("Why is WhatsApp offline?", "troubleshoot", True),
        ("Evolution unreachable on 8080", "troubleshoot", True),
        ("how do I set WhatsApp defaults", "how_to", False),
        ("where is the theme button", "where", False),
        ("شكرا لكم", "general", False),
        ("what is entitlement", "what_is", False),
        ("what does ticket status rejected mean", "what_is", False),
        ("the drop down list is empty", "general", False),
        ("is online research safe for payroll data", "general", False),
        ("the app is slow", "general", True),
        ("system health check", "general", True),
    ],
)
def test_live_check_only_for_status_and_figure_questions(question: str, intent: str, expected: bool) -> None:
    assert live_status.wants_live_check(question, intent) is expected


def test_numbers_come_from_role_scoped_dashboard_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def insights(session: Any, *, roles: set[str], hidden: set[str]) -> dict[str, Any]:
        seen["insights"] = (roles, hidden)
        return {
            "people": {"active": 42, "inactive": 3, "new_joiners": 2,
                       "documents": {"expired": 1, "due": 4, "window_days": 60}},
            "loans": {"open": 5, "outstanding": "1,200.000", "recovered": "800.000"},
        }

    def inbox(session: Any, *, roles: set[str], hidden: set[str], own_employee_id: Any) -> dict[str, Any]:
        seen["inbox"] = (roles, hidden, own_employee_id)
        return {"total": 6, "truncated": False, "counts": {"danger": 2, "warning": 4, "info": 0}}

    monkeypatch.setattr("airfare_management.application.dashboard_insights.compute_insights", insights)
    monkeypatch.setattr("airfare_management.application.work_inbox.work_inbox", inbox)

    class _Nested:
        def __enter__(self) -> None: ...
        def __exit__(self, *exc: object) -> None: ...

    class _Session:
        def begin_nested(self) -> _Nested:
            return _Nested()

    lines = live_status.live_numbers(_Session(), roles={"hr"}, hidden={"/loans"}, own_employee_id="e1")
    text = "\n".join(lines)
    assert seen["insights"] == ({"hr"}, {"/loans"})
    assert seen["inbox"] == ({"hr"}, {"/loans"}, "e1")
    assert "Employees: 42 active" in text
    assert "Open loans: 5, with 1,200.000 (company currency) still to recover" in text
    assert "6 items — 2 overdue, 4 due soon" in text


def test_employee_sees_no_company_figures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "airfare_management.application.dashboard_insights.compute_insights", lambda *a, **k: {"as_of": "x"}
    )
    monkeypatch.setattr(
        "airfare_management.application.work_inbox.work_inbox",
        lambda *a, **k: {"total": 0, "counts": {}},
    )

    class _Session:
        def begin_nested(self) -> Any:
            from contextlib import nullcontext

            return nullcontext()

    lines = live_status.live_numbers(_Session(), roles={"EMPLOYEE"}, hidden=set(), own_employee_id=None)
    assert lines == ["Needs attention on your dashboard: nothing is waiting on you."]


def test_app_status_reports_database_ai_and_library(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_engine("sqlite://")
    AiHelpChunkRow.__table__.create(engine)
    monkeypatch.setattr("airfare_management.ai_agent.local_llm.ollama_available", lambda *a, **k: False)
    monkeypatch.setattr(
        live_status,
        "evolution_status",
        lambda: ["WhatsApp Evolution is answering at 127.0.0.1:8080."],
    )
    with Session(engine) as session:
        text = "\n".join(live_status.app_status(session))
    assert "The database is connected" in text
    assert "local AI model is not reachable" in text
    assert "help library holds 0 documents" in text
    assert "Meaning search is off" in text
    assert "WhatsApp Evolution is answering" in text
    for secret_word in ("password", "mssql+", "token", "apikey", "api_key"):
        assert secret_word not in text.casefold()


def test_evolution_offline_gives_plain_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Settings:
        evolution_enabled = True
        evolution_api_key = "not-a-real-key"
        evolution_base_url = "http://127.0.0.1:8080"

    monkeypatch.setattr("airfare_management.config.get_settings", lambda: _Settings())
    monkeypatch.setattr(
        live_status,
        "_tcp_open",
        lambda host, port, timeout=1.0: port == 5432,
    )
    text = "\n".join(live_status.evolution_status())
    assert "not reachable at 127.0.0.1:8080" in text
    assert "PostgreSQL is up" in text
    assert "start-evolution.ps1" in text
    assert "Settings → WhatsApp" in text
    assert "not-a-real-key" not in text
    assert "WinError" not in text


def test_evolution_offline_when_postgres_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Settings:
        evolution_enabled = True
        evolution_api_key = "not-a-real-key"
        evolution_base_url = "http://127.0.0.1:8080"

    monkeypatch.setattr("airfare_management.config.get_settings", lambda: _Settings())
    monkeypatch.setattr(live_status, "_tcp_open", lambda *a, **k: False)
    text = "\n".join(live_status.evolution_status())
    assert "PostgreSQL for WhatsApp is not listening" in text
    assert "start-evolution.ps1" in text


def test_evolution_key_mismatch_is_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    from airfare_management.whatsapp.client import EvolutionError

    class _Settings:
        evolution_enabled = True
        evolution_api_key = "not-a-real-key"
        evolution_base_url = "http://127.0.0.1:8080"

    class _Client:
        def __init__(self, *a: Any, **k: Any) -> None: ...

        def fetch_instances(self) -> list[Any]:
            raise EvolutionError("Evolution GET failed (401)", status_code=401)

    monkeypatch.setattr("airfare_management.config.get_settings", lambda: _Settings())
    monkeypatch.setattr(live_status, "_tcp_open", lambda *a, **k: True)
    monkeypatch.setattr(live_status, "_evolution_welcome", lambda *a, **k: True)
    monkeypatch.setattr("airfare_management.whatsapp.client.EvolutionClient", _Client)
    text = "\n".join(live_status.evolution_status())
    assert "key does not match" in text
    assert "not-a-real-key" not in text


def test_whatsapp_question_checks_evolution_without_dashboard_numbers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        live_status,
        "evolution_status",
        lambda: [
            "WhatsApp is configured in ATLAS, but Evolution is not reachable at 127.0.0.1:8080 "
            "(the service is not running (connection refused))."
        ],
    )
    monkeypatch.setattr(
        live_status,
        "live_numbers",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("numbers not needed for WhatsApp")),
    )

    class _Session:
        pass

    block = live_status.live_facts(
        _Session(),  # type: ignore[arg-type]
        "Why is WhatsApp offline?",
        roles={"SYSTEM_ADMIN"},
        hidden=set(),
        own_employee_id=None,
        intent="troubleshoot",
    )
    assert "LIVE CHECK" in block
    assert "not reachable at 127.0.0.1:8080" in block
    assert "Open loans" not in block


def test_app_status_survives_a_dead_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("airfare_management.ai_agent.local_llm.ollama_available", lambda *a, **k: True)

    class _Broken:
        def begin_nested(self) -> Any:
            raise RuntimeError("db gone")

        def execute(self, *a: Any) -> Any:
            raise RuntimeError("db gone")

    text = "\n".join(live_status.app_status(_Broken()))  # type: ignore[arg-type]
    assert "database is NOT answering" in text
    assert "is running" in text


@pytest.fixture
def live_answer(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {"web": 0}
    monkeypatch.setattr(grounded, "recall", lambda *a, **k: {"hits": [], "retrieval": "keyword"})
    monkeypatch.setattr(grounded, "record_answer", lambda *a, **k: "ans-1")
    monkeypatch.setattr(grounded, "record_gap", lambda *a, **k: seen.__setitem__("gap", True))

    def no_web(*a: Any, **k: Any) -> None:
        seen["web"] += 1

    monkeypatch.setattr(grounded, "web_fallback", no_web)
    monkeypatch.setattr(
        live_status,
        "live_facts",
        lambda *a, **k: "LIVE CHECK (measured in this application just now, today):\n- Open loans: 5.",
    )
    return seen


def test_live_question_is_answered_from_the_application_not_the_web(
    live_answer: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[dict[str, Any]] = []

    def llm(**kw: Any) -> dict[str, Any]:
        prompts.append(kw)
        return {"ok": True, "reply": "You have 5 open loans right now.", "provider": "ollama"}

    monkeypatch.setattr("airfare_management.ai_agent.local_llm.synthesize", llm)
    ask = lambda: grounded.answer_help_question(  # noqa: E731
        None, "how many open loans do we have", actor="u", actor_id="1", roles={"FINANCE_MANAGER"}
    )
    out = ask()
    assert out["live_check"] is True and "live_check" in out["tools_used"]
    assert out["searched_web"] is False and live_answer["web"] == 0 and "gap" not in live_answer
    assert prompts[0]["tool_context"]["facts"].startswith("LIVE CHECK")
    assert "LIVE CHECK" in prompts[0]["system_prompt"]
    assert "Never write the labels 'LIVE CHECK'" in prompts[0]["system_prompt"]
    assert out["answer"] == "You have 5 open loans right now."
    ask()
    assert len(prompts) == 2, "live figures must never come from the answer cache"


def test_live_answer_when_ai_model_is_offline_is_plain(
    live_answer: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "airfare_management.ai_agent.local_llm.synthesize", lambda **kw: {"ok": False, "reply": ""}
    )
    out = grounded.answer_help_question(
        None, "is the system working?", actor="u", actor_id="1", roles={"EMPLOYEE"}
    )
    assert out["answer"].startswith("Here is what I checked in the application just now:")
    assert "- Open loans: 5." in out["answer"]
    assert "LIVE CHECK" not in out["answer"]


def test_no_live_check_without_a_signed_in_role(live_answer: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "airfare_management.ai_agent.local_llm.synthesize", lambda **kw: {"ok": True, "reply": "x"}
    )
    out = grounded.answer_help_question(None, "how many open loans", actor="u", actor_id="1")
    assert out["live_check"] is False


def test_legacy_role_names_count_as_staff() -> None:
    assert grounded.is_staff({"admin"}) and grounded.is_staff({"finance"}) and grounded.is_staff({"HR_MANAGER"})
    assert not grounded.is_staff({"EMPLOYEE"}) and not grounded.is_staff(set())
    assert grounded.is_staff(None)


def test_offline_help_text_is_readable() -> None:
    hits = [{"title": "ATLAS HCM User Guide › Loans › Paying early",
             "text": "ATLAS HCM User Guide › Loans › Paying early. Open the loan and click Pay early."}]
    reply = grounded.offline_reply("", hits, None)
    assert reply.startswith("The AI writer is offline")
    assert "**Loans › Paying early**\nOpen the loan and click Pay early." in reply
    assert grounded.friendly_title("Screen: Time Tracking › Tab: Shifts") == "Time Tracking › Shifts"


@pytest.mark.parametrize(
    ("question", "intent", "must_find"),
    [
        ("كيف أصدر تذكرة طيران لموظف", "how_to", "airfare ticket"),
        ("كم عدد القروض المفتوحة", "live_data", "loan"),
        ("لماذا لا تصل رسالة الواتساب", "troubleshoot", "whatsapp message"),
        ("أين أغير سمة الألوان", "where", "color theme"),
    ],
)
def test_arabic_questions_are_understood(question: str, intent: str, must_find: str) -> None:
    u = understand(question)
    assert u.arabic and u.intent == intent
    assert must_find in u.search_query


def test_screen_reader_follows_feature_components_but_not_ui_kit() -> None:
    src = (
        'import { WorkInbox } from "@/components/dashboard/work-inbox";\n'
        'import { Button } from "@/components/ui/button";\n'
        'import { ExcelToolbar } from "@/components/excel-toolbar";\n'
    )
    assert _COMPONENT_IMPORT.findall(src) == ["dashboard/work-inbox", "excel-toolbar"]


def test_whats_new_guide_is_part_of_the_help_library() -> None:
    exclude = Settings.model_fields["ai_help_exclude"].default
    files = [label for label, _ in discover_help_files(str(HELP_DOCS), exclude)]
    assert any(label.endswith("help/ATLAS_Whats_New_Guide.md") for label in files)
    guide = (HELP_DOCS / "ATLAS_Whats_New_Guide.md").read_text(encoding="utf-8")
    facts = (
        "Needs attention", "Enterprise Vibrant", "Honey Cream", "Lavender Lime", "Arctic Sky",
        "**More**", "only a System Admin can save", "Import Excel", "Is the system working?",
        "Why is WhatsApp offline?", "Evolution offline",
    )
    for fact in facts:
        assert fact in guide
    evo = HELP_DOCS / "ATLAS_WhatsApp_Evolution_Guide.md"
    assert evo.is_file()
    evo_text = evo.read_text(encoding="utf-8")
    for fact in (
        "Evolution API", "port **8080**", "PostgreSQL", "start-evolution.ps1",
        "Evolution offline", "QR code", "Why is WhatsApp offline?",
    ):
        assert fact in evo_text
