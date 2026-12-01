"""WhatsApp outbox/events and the Time Tracking failure KB persist in the database."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import airfare_management.application.time_tracking_ops as ops
from airfare_management.infrastructure.database import AuditRow, Base
from airfare_management.infrastructure.ops_store_schema import (
    TtFailureKbRow,
    WaEventLogRow,
    WaOutboxRow,
)
from airfare_management.whatsapp import events


@pytest.fixture
def sessions() -> Iterator[sessionmaker]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[t.__table__ for t in (WaOutboxRow, WaEventLogRow, TtFailureKbRow, AuditRow)],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory
    events.configure_store(None)
    ops.configure_kb_store(None)
    engine.dispose()


def test_outbox_and_events_survive_restart(sessions: sessionmaker) -> None:
    events.configure_store(sessions)
    queued = events.enqueue_outbox(instance="hr", kind="text", payload={"to": "973"})
    events.drain_outbox("hr")
    events.mark_outbox(queued["id"], "sent")

    events._OUTBOX.clear()
    events._EVENTS.clear()
    events.configure_store(sessions)

    outbox = events.list_outbox()
    assert [(r["id"], r["status"], r["payload"]) for r in outbox] == [
        (queued["id"], "sent", {"to": "973"})
    ]
    assert {e["event_type"] for e in events.list_events()} >= {"OUTBOX_QUEUED", "OUTBOX_DRAIN"}
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(AuditRow)) == 0


def test_failure_kb_persists_in_database(
    sessions: sessionmaker, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = tmp_path / "kb.json"
    legacy.write_text('{"legacy_fix": {"symptoms": ["boom"], "fix": "legacy_fix"}}', encoding="utf-8")
    monkeypatch.setattr(ops, "_KB_PATH", legacy)

    ops.configure_kb_store(sessions)
    ops.learn_failure("ConnectError x", fix_key="unreachable", resolution="retry", worked=True)
    legacy.unlink()

    kb = ops.load_failure_kb()
    assert kb["legacy_fix"]["fix"] == "legacy_fix"
    assert kb["unreachable"]["last_successful_fix"] == "retry"
    with sessions() as s:
        assert s.get(TtFailureKbRow, "unreachable") is not None
