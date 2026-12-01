"""WhatsApp nonces and spent CTA tokens persist in the database: restarts cannot replay them."""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from airfare_management.config import Settings
from airfare_management.infrastructure.database import Base
from airfare_management.infrastructure.ops_store_schema import WaNonceRow, WaUsedTokenRow
from airfare_management.whatsapp.cta_jwt import CtaJwtError, consume_cta_token, mint_cta_token
from airfare_management.whatsapp.nonce import NonceStore, build_button_id, parse_button_payload

JID = "97333000000"


@pytest.fixture
def sessions() -> sessionmaker[Session]:
    """In-memory database with the full schema (the audit listener writes audit_log)."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    assert {WaNonceRow.__tablename__, WaUsedTokenRow.__tablename__} <= set(Base.metadata.tables)
    return sessionmaker(engine, expire_on_commit=False)


def _store(sessions: sessionmaker[Session]) -> NonceStore:
    return NonceStore("redis://unused", sessions=sessions)


def test_nonce_survives_a_new_store_instance_and_is_single_use(
    sessions: sessionmaker[Session],
) -> None:
    """Issue and consume happen on different requests (and possibly after a restart)."""
    external_id = str(uuid.uuid4())
    nonce = _store(sessions).issue(external_id=external_id, action="approve", recipient_jid=JID)
    payload = parse_button_payload(build_button_id("APPROVE", external_id, nonce))
    assert _store(sessions).validate_and_consume(payload, JID) == "ok"
    with pytest.raises(ValueError, match="replay"):
        _store(sessions).validate_and_consume(payload, JID)


def test_nonce_rejects_wrong_sender_and_unknown(sessions: sessionmaker[Session]) -> None:
    """Only the recipient may press the button; forged nonces are unknown."""
    external_id = str(uuid.uuid4())
    nonce = _store(sessions).issue(external_id=external_id, action="REJECT", recipient_jid=JID)
    payload = parse_button_payload(build_button_id("REJECT", external_id, nonce))
    with pytest.raises(ValueError, match="jid_mismatch"):
        _store(sessions).validate_and_consume(payload, "97399999999")
    forged = parse_button_payload(build_button_id("REJECT", external_id, "deadbeefdeadbeef"))
    with pytest.raises(ValueError, match="nonce_unknown"):
        _store(sessions).validate_and_consume(forged, JID)


def test_expired_button_is_refused(sessions: sessionmaker[Session]) -> None:
    """Buttons older than the action window are refused before any lookup."""
    external_id = str(uuid.uuid4())
    nonce = _store(sessions).issue(external_id=external_id, action="APPROVE", recipient_jid=JID)
    old = int(time.time()) - 49 * 3600
    payload = parse_button_payload(build_button_id("APPROVE", external_id, nonce, old))
    with pytest.raises(ValueError, match="expired"):
        _store(sessions).validate_and_consume(payload, JID)


def test_cta_token_cannot_be_replayed_after_restart(sessions: sessionmaker[Session]) -> None:
    """The spent jti is in the database, so clearing process memory does not reopen it."""
    from airfare_management.whatsapp import cta_jwt

    settings = Settings(environment="development", jwt_secret="t" * 48)
    token = mint_cta_token(settings, external_id=str(uuid.uuid4()), jid=JID)
    assert consume_cta_token(settings, token, sessions)["jid"] == JID
    cta_jwt._USED_JTI.clear()
    with pytest.raises(CtaJwtError, match="jti_replay"):
        consume_cta_token(settings, token, sessions)
