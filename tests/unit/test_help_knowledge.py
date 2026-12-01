"""Help library: chunking, .docx parsing, SHA-based MSSQL sync, recall, and API gates."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from airfare_management.ai_agent.knowledge_brain import brain_stats, recall
from airfare_management.application.help_knowledge import (
    chunk_markdown,
    discover_help_files,
    file_text,
    help_docs,
    sync_help_library,
)
from airfare_management.infrastructure.ops_store_schema import AiHelpChunkRow
from airfare_management.infrastructure.database import AuditRow
from airfare_management.infrastructure.schema import AiLearningEventRow


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://")
    AiHelpChunkRow.__table__.create(engine)
    AiLearningEventRow.__table__.create(engine)
    AuditRow.__table__.create(engine)
    with Session(engine) as db:
        yield db


def _docx(paragraphs: list[tuple[str | None, str]]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(
        "<w:p>"
        + (f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else "")
        + f"<w:r><w:t>{text}</w:t></w:r></w:p>"
        for style, text in paragraphs
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def test_chunk_markdown_splits_on_headings_with_breadcrumb_titles() -> None:
    text = "# Guide\n\nIntro.\n\n## Loans\n\nPost payment.\n\n### Defer\n\nPause recovery.\n\n```\n# not a heading\n```\n"
    chunks = chunk_markdown(text, "Guide")
    titles = [title for title, _ in chunks]
    assert titles == ["Guide", "Guide › Loans", "Guide › Loans › Defer"]
    assert "not a heading" in chunks[-1][1]


def test_chunk_markdown_caps_long_sections() -> None:
    body = "\n\n".join(f"Paragraph {i} " + "word " * 80 for i in range(20))
    chunks = chunk_markdown(f"# Big\n\n{body}", "Big")
    assert len(chunks) > 1
    assert all(len(text) <= 1800 for _, text in chunks)


def test_docx_headings_become_markdown_headings() -> None:
    data = _docx([("Heading1", "Allocation"), (None, "Calculate entitlement first."), ("Heading2", "Excess")])
    text = file_text(Path("guide.docx"), data)
    assert text.splitlines() == ["# Allocation", "Calculate entitlement first.", "## Excess"]


def test_discover_skips_excluded_and_unsupported(tmp_path: Path) -> None:
    (tmp_path / "help").mkdir()
    (tmp_path / "help" / "guide.md").write_text("# Guide\n\nHello", encoding="utf-8")
    (tmp_path / "PATCH_2_3_88_REPORT.md").write_text("# Patch", encoding="utf-8")
    (tmp_path / "adr").mkdir()
    (tmp_path / "adr" / "001-decision.md").write_text("# ADR", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"\x89PNG")
    files = discover_help_files(str(tmp_path), r"(?i)(patch|^adr/)")
    assert [label.split("/", 2)[2] for label, _ in files] == ["help/guide.md"]


def test_sync_is_incremental_and_removes_deleted_files(tmp_path: Path, session: Session) -> None:
    guide = tmp_path / "guide.md"
    guide.write_text("# Guide\n\n## Loans\n\nRun monthly EMI once per month.", encoding="utf-8")
    (tmp_path / "faq.md").write_text("# FAQ\n\nAccount locked: ask an admin.", encoding="utf-8")

    first = sync_help_library(session, doc_paths=str(tmp_path), exclude="")
    assert (first["added"], first["unchanged"]) == (2, 0)

    second = sync_help_library(session, doc_paths=str(tmp_path), exclude="")
    assert (second["added"], second["updated"], second["unchanged"]) == (0, 0, 2)

    guide.write_text("# Guide\n\n## Loans\n\nRun monthly EMI at month end.", encoding="utf-8")
    (tmp_path / "faq.md").unlink()
    third = sync_help_library(session, doc_paths=str(tmp_path), exclude="")
    assert (third["updated"], third["removed"]) == (1, 1)

    bodies = session.scalars(select(AiHelpChunkRow.body)).all()
    assert bodies == ["Run monthly EMI at month end."]
    assert session.scalar(select(func.count()).select_from(AiHelpChunkRow)) == 1


def test_recall_finds_help_chunks_and_stats_count_them(tmp_path: Path, session: Session) -> None:
    help_dir = tmp_path / "help"
    help_dir.mkdir()
    (help_dir / "guide.md").write_text(
        "# Guide\n\n## Color themes\n\nClick the palette icon to choose Sapphire, Warm Sand or Graphite.",
        encoding="utf-8",
    )
    sync_help_library(session, doc_paths=str(tmp_path), exclude="")
    session.commit()

    docs = help_docs(session)
    assert docs and docs[0]["source"] == "help_guide"
    result = recall("palette graphite theme", session=session)
    assert result["hits"][0]["id"].startswith("help:")
    assert "palette icon" in result["hits"][0]["text"]
    assert brain_stats(session)["help_library"]["chunks"] == 1


def test_recall_collapses_repeated_learning_events(session: Session) -> None:
    for _ in range(3):
        session.add(
            AiLearningEventRow(
                event_type="diagnosis",
                check_code="locked_users",
                summary="Locked users found; unlock on Users & Access.",
                details={},
            )
        )
    session.commit()
    hits = recall("locked users unlock", session=session)["hits"]
    titles = [h["title"] for h in hits if h["source"] == "ai_learning_events"]
    assert titles == ["diagnosis:locked_users"]


def test_help_sync_endpoint_is_admin_only_and_writes_to_db(
    client: TestClient,
    admin_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "guide.md").write_text("# Guide\n\nTrial balance must balance.", encoding="utf-8")
    monkeypatch.setattr(
        "airfare_management.config.get_settings",
        lambda: SimpleNamespace(ai_help_doc_paths=str(tmp_path), ai_help_exclude=""),
    )
    assert client.post("/v1/ai/knowledge/sync").status_code in {401, 403}

    synced = client.post("/v1/ai/knowledge/sync", headers=admin_headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["added"] == 1
    assert synced.json()["chunks"] >= 1

    library = client.get("/v1/ai/knowledge/help", headers=admin_headers).json()
    assert library["documents"] == 1
    assert library["sources"][0]["source"].endswith("/guide.md")
