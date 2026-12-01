"""Unit tests for short 4-digit company ids."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from airfare_management.company_ids import (
    DEFAULT_COMPANY_ID,
    LEGACY_DEFAULT_COMPANY_ID,
    coerce_company_id,
    enforce_company_scope,
    is_company_id,
)
from airfare_management.domain.models import DomainError


def test_default_is_four_digits() -> None:
    assert DEFAULT_COMPANY_ID == "0001"
    assert len(DEFAULT_COMPANY_ID) == 4
    assert DEFAULT_COMPANY_ID.isdigit()


def test_coerce_maps_legacy_uuid() -> None:
    assert coerce_company_id(LEGACY_DEFAULT_COMPANY_ID) == "0001"
    assert coerce_company_id(LEGACY_DEFAULT_COMPANY_ID.upper()) == "0001"


def test_coerce_accepts_short_and_uuid() -> None:
    assert coerce_company_id("0001") == "0001"
    assert coerce_company_id("0042") == "0042"
    other = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    assert coerce_company_id(other) == other


def test_coerce_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        coerce_company_id("ATLAS2")
    with pytest.raises(ValueError):
        coerce_company_id("12")
    with pytest.raises(ValueError):
        coerce_company_id("")


def test_is_company_id() -> None:
    assert is_company_id("0001")
    assert is_company_id(LEGACY_DEFAULT_COMPANY_ID)
    assert not is_company_id("ATLAS")


def test_enforce_admin_may_cross_company() -> None:
    session = MagicMock()
    session.get.return_value = SimpleNamespace(company_id="0001")
    assert (
        enforce_company_scope(
            session, roles={"admin"}, user_id="u1", company_id="0002"
        )
        == "0002"
    )


def test_enforce_scoped_user_blocked_from_other_company() -> None:
    session = MagicMock()
    session.get.return_value = SimpleNamespace(company_id="0001")
    with pytest.raises(DomainError) as ei:
        enforce_company_scope(
            session, roles={"hr"}, user_id="u1", company_id="0002"
        )
    assert ei.value.code == "company_forbidden"


def test_enforce_unscoped_single_company_allows_0001() -> None:
    session = MagicMock()
    session.get.return_value = SimpleNamespace(company_id=None)
    scalars = MagicMock()
    scalars.all.return_value = ["0001"]
    session.scalars.return_value = scalars
    assert (
        enforce_company_scope(
            session, roles={"hr"}, user_id="u1", company_id="0001"
        )
        == "0001"
    )


def test_wa_mutate_roles_exclude_hr() -> None:
    from airfare_management.api.routers.whatsapp import WaMutateRoles, WaReadRoles

    assert "hr" not in WaMutateRoles
    assert "HR_MANAGER" not in WaMutateRoles
    assert "hr" in WaReadRoles
    assert "admin" in WaMutateRoles
