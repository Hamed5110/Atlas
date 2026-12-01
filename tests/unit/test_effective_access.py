"""Unit tests for grant/deny union math in effective_access."""

from __future__ import annotations

from types import SimpleNamespace

from airfare_management.application.roles import effective_access


class _Session:
    def __init__(self, customs: list[SimpleNamespace]):
        self._customs = customs


def _patch_custom(monkeypatch, customs: list[SimpleNamespace]):
    import airfare_management.application.roles as roles

    monkeypatch.setattr(roles, "custom_roles", lambda _session, active_only=False: customs)


def test_builtin_only_no_deny(monkeypatch):
    _patch_custom(monkeypatch, [])
    roles, deny, acl = effective_access(_Session([]), ["HR_MANAGER"])
    assert "HR_MANAGER" in roles
    assert deny == frozenset()
    assert acl is None


def test_custom_only_deny(monkeypatch):
    customs = [
        SimpleNamespace(
            code="PAYROLL_CLERK",
            base_roles=["HR_MANAGER"],
            denied_modules=["loans", "finance"],
            screen_acl={},
            report_acl={},
            active=True,
        )
    ]
    _patch_custom(monkeypatch, customs)
    roles, deny, acl = effective_access(_Session(customs), ["PAYROLL_CLERK"])
    assert "HR_MANAGER" in roles
    assert "loans" in deny and "finance" in deny
    assert acl is not None
    assert "/employees" in acl["screens"]


def test_custom_plus_builtin_deny_wins(monkeypatch):
    customs = [
        SimpleNamespace(
            code="PAYROLL_CLERK",
            base_roles=["HR_MANAGER"],
            denied_modules=["loans"],
            screen_acl={},
            report_acl={},
            active=True,
        )
    ]
    _patch_custom(monkeypatch, customs)
    roles, deny, acl = effective_access(_Session(customs), ["PAYROLL_CLERK", "HR_MANAGER"])
    assert "HR_MANAGER" in roles
    assert "loans" in deny
    assert acl is not None


def test_two_customs_union_denies(monkeypatch):
    customs = [
        SimpleNamespace(
            code="ROLE_A",
            base_roles=["HR_MANAGER"],
            denied_modules=["loans"],
            screen_acl={},
            report_acl={},
            active=True,
        ),
        SimpleNamespace(
            code="ROLE_B",
            base_roles=["FINANCE_MANAGER"],
            denied_modules=["users", "admin"],
            screen_acl={},
            report_acl={},
            active=True,
        ),
    ]
    _patch_custom(monkeypatch, customs)
    roles, deny, acl = effective_access(_Session(customs), ["ROLE_A", "ROLE_B"])
    assert "HR_MANAGER" in roles and "FINANCE_MANAGER" in roles
    assert {"loans", "users", "admin"} <= set(deny)
    assert acl is not None
