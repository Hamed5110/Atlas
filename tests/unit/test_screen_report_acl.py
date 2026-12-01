"""SAP-style screen/report ACL (Read / Write / Delete)."""

from __future__ import annotations

from types import SimpleNamespace

from airfare_management.application.roles import (
    acl_from_denied_modules,
    derive_denied_modules,
    effective_access,
    merge_acl_union,
    normalize_acl,
)


def test_normalize_write_implies_read():
    acl = normalize_acl({"/employees": ["write"]}, {"ticket-cost": ["read"]})
    assert "read" in acl["screens"]["/employees"]
    assert "write" in acl["screens"]["/employees"]
    assert acl["reports"]["ticket-cost"] == ["read"]
    assert "read" in acl["screens"]["/reports"]


def test_derive_denied_modules_when_no_screen_read():
    screens = {"/employees": ["read", "write"], "/loans": ["read"]}
    denied = derive_denied_modules(screens)
    assert "employees" not in denied
    assert "loans" not in denied
    assert "finance" in denied
    assert "users" in denied


def test_acl_from_denied_modules_legacy():
    acl = acl_from_denied_modules(["finance", "users"])
    assert "/employees" in acl["screens"]
    assert "/finance" not in acl["screens"]
    assert "ticket-cost" in acl["reports"]


def test_merge_acl_union():
    a = {"screens": {"/employees": ["read"]}, "reports": {}}
    b = {"screens": {"/employees": ["write"], "/loans": ["read"]}, "reports": {"ticket-cost": ["read"]}}
    merged = merge_acl_union(a, b)
    assert set(merged["screens"]["/employees"]) == {"read", "write"}
    assert merged["screens"]["/loans"] == ["read"]
    assert merged["reports"]["ticket-cost"] == ["read"]


def test_effective_access_custom_acl(monkeypatch):
    import airfare_management.application.roles as roles

    customs = [
        SimpleNamespace(
            code="READ_ONLY_HR",
            base_roles=["HR_MANAGER"],
            denied_modules=[],
            screen_acl={"/employees": ["read"], "/allocation": ["read"]},
            report_acl={},
            active=True,
        )
    ]
    monkeypatch.setattr(roles, "custom_roles", lambda _s, active_only=False: customs)
    token_roles, deny, acl = effective_access(SimpleNamespace(), ["READ_ONLY_HR"])
    assert "HR_MANAGER" in token_roles
    assert acl is not None
    assert acl["screens"]["/employees"] == ["read"]
    assert "finance" in deny
