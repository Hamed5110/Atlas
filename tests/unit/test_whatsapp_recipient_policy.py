"""CR: WhatsApp recipient sourcing (Settings vs employee master) + dedupe guard.

Matrix under test:
- Employee (traveller) → Employee Master ``whatsapp_mobile`` only.
- HR / reporting-manager / MD → Settings (canonical ``whatsapp_*_recipients`` keys;
  legacy ``whatsapp_default_recipients`` + TT company HR number as fallbacks).
- Reporting officer employee master → fallback only, when Settings has no manager list.
- Sends are deduped per (purpose, external_id, number, body hash) within a TTL window.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from airfare_management.api import main as api_main
from airfare_management.application.allocation_whatsapp import (
    PREF_HR_RECIPIENTS,
    PREF_LEGACY_DEFAULT_RECIPIENTS,
    PREF_MANAGER_RECIPIENTS,
    PREF_MD_RECIPIENTS,
    load_wa_distribution,
)
from airfare_management.infrastructure.database import AuditRow, Base, EmployeeRow
from airfare_management.infrastructure.schema import CompanyRow, PreferenceRow, TicketRow
from airfare_management.infrastructure.time_tracking_schema import TtCompanyAlertSettingsRow
from airfare_management.api.main import TicketUpdate

COMPANY_ID = "company-1"


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            CompanyRow.__table__,
            EmployeeRow.__table__,
            PreferenceRow.__table__,
            TtCompanyAlertSettingsRow.__table__,
            AuditRow.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        session.add(CompanyRow(id=COMPANY_ID, code="ATLAS", name="Atlas"))
        session.commit()
    yield factory
    engine.dispose()


def _employee(
    session: Session,
    code: str,
    *,
    whatsapp: str = "",
    reporting_to: str | None = None,
) -> EmployeeRow:
    row = EmployeeRow(
        id=uuid4(),
        company_id=COMPANY_ID,
        code=code,
        full_name=f"Traveller {code}",
        join_date=date(2024, 1, 1),
        reporting_officer_id=reporting_to,
        whatsapp_mobile=whatsapp,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    return row


def _pref(session: Session, key: str, value: str) -> None:
    session.add(
        PreferenceRow(
            scope_type="global",
            scope_id="",
            preference_key=key,
            value=value,
            is_locked=False,
        )
    )
    session.flush()


# ── Settings distribution loader ────────────────────────────────────────────


def test_distribution_prefers_canonical_keys(sessions: sessionmaker[Session]) -> None:
    with sessions() as s:
        _pref(s, PREF_MANAGER_RECIPIENTS, "+973 3300 0001")
        _pref(s, PREF_LEGACY_DEFAULT_RECIPIENTS, "97333000099")
        _pref(s, PREF_HR_RECIPIENTS, "97333000002")
        _pref(s, PREF_MD_RECIPIENTS, "97333000003")
        dist = load_wa_distribution(s, company_id=COMPANY_ID)
        assert dist.managers == ("97333000001",)
        assert dist.hr == ("97333000002",)
        assert dist.md == ("97333000003",)
        assert dist.source == {
            "managers": PREF_MANAGER_RECIPIENTS,
            "hr": PREF_HR_RECIPIENTS,
            "md": PREF_MD_RECIPIENTS,
        }


def test_distribution_legacy_and_tt_fallbacks(sessions: sessionmaker[Session]) -> None:
    with sessions() as s:
        _pref(s, PREF_LEGACY_DEFAULT_RECIPIENTS, "97333000099")
        s.add(
            TtCompanyAlertSettingsRow(
                id=uuid4().hex,
                company_id=COMPANY_ID,
                hr_whatsapp="+973 3300 0088",
            )
        )
        s.flush()
        dist = load_wa_distribution(s, company_id=COMPANY_ID)
        assert dist.managers == ("97333000099",)
        assert dist.source["managers"] == PREF_LEGACY_DEFAULT_RECIPIENTS
        assert dist.hr == ("97333000088",)
        assert dist.source["hr"] == "tt_company_alert_settings.hr_whatsapp"
        assert dist.md == ()


def test_distribution_empty_when_nothing_configured(sessions: sessionmaker[Session]) -> None:
    with sessions() as s:
        dist = load_wa_distribution(s, company_id=COMPANY_ID)
        assert dist.managers == () and dist.hr == () and dist.md == ()


# ── Allocation recipient resolution ─────────────────────────────────────────


def test_resolve_uses_officer_master_for_reporting_manager(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as s:
        officer = _employee(s, "MGR1", whatsapp="97333000010")
        traveller = _employee(
            s, "E0001", whatsapp="97333000020", reporting_to=str(officer.id)
        )
        _pref(s, PREF_MANAGER_RECIPIENTS, "97333000001")  # org extras
        _pref(s, PREF_HR_RECIPIENTS, "97333000002")
        _pref(s, PREF_MD_RECIPIENTS, "97333000003")
        plan = api_main._resolve_allocation_wa_recipients(
            manager_sources=["97333000077"],  # typed one-off extra
            employee=traveller,
            session=s,
        )
        # Reporting officer master first, then Settings extras + traveller + typed
        # (typed may be capped by MAX_WHATSAPP_RECIPIENTS).
        assert plan["recipients"][:5] == [
            "97333000010",
            "97333000001",
            "97333000002",
            "97333000003",
            "97333000020",
        ]
        assert plan["managers"] == ["97333000010"]  # Reporting manager role = master
        assert plan["settings_managers"] == ["97333000001"]
        assert plan["hr"] == ["97333000002"]
        assert plan["md"] == ["97333000003"]
        assert plan["employee"] == ["97333000020"]
        assert plan["typed_managers"] == ["97333000077"]
        assert plan["reporting_officer"] == ["97333000010"]
        assert plan["reporting_officer_fallback"] is False
        assert plan["reporting_officer_code"] == "MGR1"


def test_resolve_officer_master_by_code_when_settings_empty(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as s:
        officer = _employee(s, "MGR2", whatsapp="97333000010")
        traveller = _employee(
            s, "E0002", whatsapp="97333000020", reporting_to=officer.code
        )
        plan = api_main._resolve_allocation_wa_recipients(
            manager_sources=[],
            employee=traveller,
            session=s,
        )
        assert plan["reporting_officer"] == ["97333000010"]
        assert plan["managers"] == ["97333000010"]
        assert plan["reporting_officer_fallback"] is False
        assert "97333000010" in plan["recipients"]
        assert "97333000020" in plan["recipients"]


def test_ess_approver_uses_officer_master_then_settings(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as s:
        officer = _employee(s, "MGR3", whatsapp="97333000010")
        traveller = _employee(
            s, "E0004", whatsapp="97333000020", reporting_to=str(officer.id)
        )
        _pref(s, PREF_MANAGER_RECIPIENTS, "97333000001")
        _pref(s, PREF_HR_RECIPIENTS, "97333000002")
        _pref(s, PREF_MD_RECIPIENTS, "97333000003")
        nums = api_main._ess_approver_numbers(s, traveller)
        assert nums == ["97333000010", "97333000001", "97333000002", "97333000003"]


def test_ticket_edit_no_op_detected() -> None:
    item = TicketRow(
        id=str(uuid4()),
        employee_id=str(uuid4()),
        travel_date=date(2026, 7, 1),
        origin_code="BAH",
        destination_code="KHI",
        ticket_cost=Decimal("150"),
        entitlement=Decimal("150"),
        company_paid=Decimal("0"),
        excess_handling="SELF_PAID",
        status="submitted",
        notes="same",
        leave_start_date=date(2026, 7, 1),
        leave_end_date=date(2026, 7, 30),
        tenure_months=12,
        version=1,
    )
    payload = TicketUpdate(
        travel_date=date(2026, 7, 1),
        origin_code="BAH",
        destination_code="KHI",
        ticket_cost=Decimal("150"),
        entitlement=Decimal("150"),
        excess_handling="SELF_PAID",
        notes="same",
        leave_start_date=date(2026, 7, 1),
        leave_end_date=date(2026, 7, 30),
        tenure_months=12,
        notify_whatsapp=True,
    )
    assert api_main._ticket_edit_has_changes(item, payload, drawn=Decimal("150")) is False
    payload.ticket_cost = Decimal("151")
    assert api_main._ticket_edit_has_changes(item, payload, drawn=Decimal("150")) is True


def test_resolve_never_uses_typed_number_as_employee_destination(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as s:
        traveller = _employee(s, "E0003", whatsapp="97333000020")
        plan = api_main._resolve_allocation_wa_recipients(
            manager_sources=["97333000077"],
            employee=traveller,
            session=s,
            include_employee=True,
        )
        assert plan["employee"] == ["97333000020"]  # master only
        assert plan["typed_managers"] == ["97333000077"]
        assert plan["reporting_officer"] == []  # no Reporting-to assigned
        assert plan["reporting_officer_fallback"] is False


def test_resolve_surfaces_recipient_cap_warning(sessions: sessionmaker[Session]) -> None:
    with sessions() as s:
        traveller = _employee(s, "E0004", whatsapp="97333000021")
        many = "\n".join(f"9733300008{i}" for i in range(10))
        plan = api_main._resolve_allocation_wa_recipients(
            manager_sources=[many],
            employee=traveller,
            session=s,
            include_employee=True,
        )
        assert len(plan["recipients"]) == api_main.MAX_WHATSAPP_RECIPIENTS
        assert plan["recipients_capped"] is True
        assert plan["recipients_cap_warning"]


# ── Short ESS copy ──────────────────────────────────────────────────────────


def _ess_item(**overrides: object) -> SimpleNamespace:
    base: dict[str, object] = {
        "id": str(uuid4()),
        "request_type": "ticket",
        "trip_type": "ROUND_TRIP",
        "travel_date": date(2026, 7, 1),
        "return_date": date(2026, 7, 30),
        "leave_start_date": date(2026, 7, 1),
        "leave_end_date": date(2026, 7, 30),
        "origin_code": "BAH",
        "destination_code": "KHI",
        "notes": "",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_ess_copy_is_short_for_every_event() -> None:
    employee = SimpleNamespace(code="0003", full_name="Ali")
    ticket = SimpleNamespace(ticket_code="T000051")
    samples = {
        "submitted": api_main._ess_whatsapp_text(_ess_item(), employee, "submitted"),
        "approved": api_main._ess_whatsapp_text(_ess_item(), employee, "approved"),
        "rejected": api_main._ess_whatsapp_text(
            _ess_item(), employee, "rejected", reason="Peak season"
        ),
        "allocated": api_main._ess_whatsapp_text(
            _ess_item(), employee, "allocated", ticket=ticket
        ),
        "paid": api_main._ess_whatsapp_text(_ess_item(), employee, "paid", ticket=ticket),
    }
    assert samples["submitted"] == (
        "ESS Ticket from 0003 awaiting approval. Leave 01-07-2026→30-07-2026 (30d). BAH→KHI."
    )
    assert samples["approved"].startswith("ESS Ticket approved for 0003.")
    assert samples["rejected"].endswith("Reason: Peak season.")
    assert samples["allocated"] == "Ticket T000051 issued for 0003."
    assert samples["paid"] == "Ticket T000051 paid. ESS closed."
    for text in samples.values():
        assert len(text) < 200, text


# ── Dedupe guard ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clean_dedupe_log() -> Iterator[None]:
    api_main._reset_wa_dedupe_log()
    yield
    api_main._reset_wa_dedupe_log()


def _fanout_settings() -> SimpleNamespace:
    return SimpleNamespace(
        evolution_enabled=True,
        evolution_api_key="test-key",
        evolution_base_url="http://127.0.0.1:8080",
        whatsapp_default_instance="atlas-test",
    )


@contextlib.contextmanager
def _patched_client(client: MagicMock) -> Iterator[None]:
    with (
        patch.object(api_main, "get_settings", return_value=_fanout_settings()),
        patch("airfare_management.whatsapp.client.EvolutionClient", return_value=client),
        patch("airfare_management.whatsapp.events.set_instance_meta"),
        patch("airfare_management.whatsapp.events.push_event"),
        patch("airfare_management.whatsapp.events.drain_outbox", return_value=[]),
    ):
        yield


def _send_once(**overrides: object) -> dict:
    kwargs: dict[str, object] = {
        "recipients": ["97333000001"],
        "text": "Ticket T000051 submitted. Emp 0003. Fare BHD 150.000. Awaiting approval.",
        "caption": "",
        "pdf_bytes": None,
        "filename": "",
        "external_id": "ticket-1",
        "purpose": "allocation_issue",
    }
    kwargs.update(overrides)
    return api_main._fanout_whatsapp_pdf(**kwargs)  # type: ignore[arg-type]


def test_duplicate_send_within_window_is_skipped() -> None:
    client = MagicMock()
    client.resolve_open_instance.return_value = ("atlas-test", "open")
    client.send_text.return_value = {"ok": True}
    with _patched_client(client):
        first = _send_once()
        second = _send_once()
    assert first["sent"] is True
    assert client.send_text.call_count == 1
    assert second["sent"] is False
    assert second["skipped"] == "deduped"
    assert second["deduped"] == ["97333000001"]


def test_different_event_or_number_still_sends() -> None:
    client = MagicMock()
    client.resolve_open_instance.return_value = ("atlas-test", "open")
    client.send_text.return_value = {"ok": True}
    with _patched_client(client):
        assert _send_once()["sent"] is True
        # Same number but a different event (approved) → new fingerprint → sends.
        assert _send_once(purpose="ess_approved", text="ESS Ticket approved for 0003.")[
            "sent"
        ] is True
        # Same event but a different recipient → sends.
        assert _send_once(recipients=["97333000009"])["sent"] is True
    assert client.send_text.call_count == 3


def test_fingerprint_expires_after_ttl() -> None:
    fp = api_main._wa_dedupe_fingerprint(
        purpose="allocation_issue",
        external_id="ticket-1",
        number="97333000001",
        text="hello",
        caption="",
        filename="",
    )
    api_main._wa_dedupe_mark(fp, now=1000.0)
    assert api_main._wa_dedupe_check(fp, now=1000.0 + api_main.WA_DEDUPE_TTL_SEC - 1) is True
    assert api_main._wa_dedupe_check(fp, now=1000.0 + api_main.WA_DEDUPE_TTL_SEC + 1) is False
