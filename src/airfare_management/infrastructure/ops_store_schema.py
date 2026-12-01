"""MSSQL-backed operational state: WhatsApp outbox/event log, Time Tracking failure KB, AI help library."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Unicode, UnicodeText
from sqlalchemy.orm import Mapped, mapped_column

from airfare_management.infrastructure.database import Base
from airfare_management.infrastructure.schema import new_id, utc_now


class WaOutboxRow(Base):
    """Outbound WhatsApp payload queued while the Evolution session was closed."""

    __tablename__ = "wa_outbox"
    __audit__ = False

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    instance: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reason: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    error: Mapped[str | None] = mapped_column(String(500))


class WaEventLogRow(Base):
    """WhatsApp webhook / connection monitor event."""

    __tablename__ = "wa_event_log"
    __audit__ = False

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    instance: Mapped[str] = mapped_column(String(100), nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class WaNonceRow(Base):
    """Single-use WhatsApp button nonce; consumed with one conditional UPDATE."""

    __tablename__ = "wa_nonces"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    jid: Mapped[str] = mapped_column(String(32), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WaUsedTokenRow(Base):
    """Spent single-use WhatsApp CTA token ids (jti); the primary key rejects replays."""

    __tablename__ = "wa_used_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class TtFailureKbRow(Base):
    """Learned Evolution/biometric failure → fix entry (one row per fix key)."""

    __tablename__ = "tt_failure_kb"
    __audit__ = False

    fix_key: Mapped[str] = mapped_column(String(100), primary_key=True)
    entry: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class RoleDefinitionRow(Base):
    """Custom role: built-in bases plus screen/report ACL (Read/Write/Delete)."""

    __tablename__ = "role_definitions"

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(Unicode(120), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(400), default="", nullable=False)
    base_roles: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    denied_modules: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # SAP ACTVT-style: { "/employees": ["read","write"], ... }
    screen_acl: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # { "ticket-cost": ["read"], ... }
    report_acl: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(36))
    updated_by: Mapped[str | None] = mapped_column(String(36))


class AiHelpChunkRow(Base):
    """One heading-sized section of a help document, retrievable by the local AI."""

    __tablename__ = "ai_help_chunks"
    __audit__ = False

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_path: Mapped[str] = mapped_column(Unicode(400), nullable=False, index=True)
    source_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Unicode(300), nullable=False)
    body: Mapped[str] = mapped_column(UnicodeText, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
