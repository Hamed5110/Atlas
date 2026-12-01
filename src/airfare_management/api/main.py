"""FastAPI composition root for the complete Airfare Management service."""

import base64
import hashlib
import threading
import json
import logging
import mimetypes
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from sqlalchemy import case, delete, func, inspect, or_, select, text, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

import airfare_management.infrastructure.time_tracking_schema  # noqa: F401
from airfare_management.api.dependencies import (
    Claims,
    build_authenticated,
    build_authorized,
    build_database,
)
from airfare_management.api.error_journal import ErrorJournal
from airfare_management.api.error_taxonomy import classify_error_class, with_outbound_status
from airfare_management.api.health import register_health_routes, update_operational_gauges
from airfare_management.api.routers.reports import create_reports_router
from airfare_management.api.schemas.report import ReportName
from airfare_management.application.allocation_query import build_allocation_query
from airfare_management.application.contracts import (
    AllocationPreview,
    AllocationQueryHandler,
    PreviewAllocation,
)
from airfare_management.application.document_merge import (
    MergePart,
    merge_documents,
    sniff_content_type,
)
from airfare_management.application.documents import (
    create_document,
    document_detail,
    document_pdf_path,
    employee_defaults,
    get_document,
    list_documents,
    preview_document,
    render_allocation_print_pdf,
    update_document,
)
from airfare_management.application.documents import (
    list_templates as list_document_templates,
)
from airfare_management.application.help_knowledge import (
    configure_system_sources,
    sync_help_library_background,
)
from airfare_management.application.hr_lifecycle import (
    HR_FORM_KINDS,
    KIND_TITLES,
    LIFECYCLE_KINDS,
    convert_mistake_fine_to_loan,
    create_form_definition,
    create_lifecycle_document,
    get_form_definition,
    lifecycle_employee_defaults,
    list_form_definitions,
    list_lifecycle_templates,
    plan_mistake_fine_recovery,
    preview_lifecycle_document,
    print_options_catalog,
    seed_default_form_definitions,
    soft_delete_form_definition,
    soft_delete_form_field,
    update_form_definition,
    update_lifecycle_document,
    update_signature_status,
    upsert_db_template,
)
from airfare_management.application.loan_terms import (
    fallback_plan,
    loan_basis,
    plan_summary,
    rebuild_loan_plan,
)
from airfare_management.application.roles import (
    effective_access,
    hidden_screens,
    hidden_screens_from_acl,
    validate_role_codes,
)
from airfare_management.application.system_knowledge import build_system_sources, route_catalog
from airfare_management.application.time_tracking_ops import configure_kb_store
from airfare_management.config import Settings, get_settings
from airfare_management.domain.models import (
    DomainError,
    ValidationError,  # noqa: F401 — tickets router reads it from M.__dict__
)
from airfare_management.domain.services import (
    REPAYMENT_BASIS_EMI,
    REPAYMENT_BASIS_TENURE,
    EntitlementScenario,
    ExcessSettlementOption,
    ExcessSettlementResult,
    LoanInstallment,
    atlas_round,
    build_amortization_schedule,
    calculate_entitlement_scenario,
    conditional_format,
    fn_atlas_airfare_amount,
    is_loan_settlement,
    quantize_money,
    resolve_loan_terms,
    resolve_preferences,
    rolling_day_serial,
    settle_excess_ticket,
    ticket_drawn_amount,
)
from airfare_management.infrastructure.database import (
    AuditRow,
    Base,
    EmployeeRow,
    actor_context,
    correlation_context,
    create_session_factory,
    ip_context,
    session_context,
)
from airfare_management.infrastructure.documents import (
    EMPLOYEE_COLUMNS,  # noqa: F401 — read by routers via `M.EMPLOYEE_COLUMNS`
    WorkbookError,
    build_import_template,
    build_pdf_report,
    export_workbook,
    list_import_templates,
    parse_opening_balance_workbook,
)
from airfare_management.infrastructure.ops_store_schema import (
    AiHelpChunkRow,
    RoleDefinitionRow,
    TtFailureKbRow,
    WaEventLogRow,
    WaNonceRow,
    WaOutboxRow,
    WaUsedTokenRow,
)
from airfare_management.infrastructure.policy import (
    SETTING_MIRRORS,
    catalog_with_values,
    global_max_payout,
    load_policy,
    policy_default_rows,
    validate_setting,
)
from airfare_management.infrastructure.preference_epoch import EpochPreferenceCache
from airfare_management.infrastructure.repositories import LoanRepository
from airfare_management.infrastructure.schema import (
    AiAgentAuditRow,
    AiRepairLogRow,
    AttachmentRow,
    CommissionLineRow,
    CommissionVoucherRow,
    CompanyRow,
    DocumentRow,
    EntitlementRateRow,
    EssRequestRow,
    HrDocTemplateRow,
    HrFormDefinitionRow,
    LeaveReturnRow,
    LoanInstallmentRow,
    LoanPaymentRow,
    LoanRow,
    LookupRow,
    OpeningBalanceRow,
    PasswordHistoryRow,
    PreferenceRow,
    RefreshTokenRow,
    ReportTemplateRow,
    TicketRow,
    UserRow,
    new_id,
)
from airfare_management.infrastructure.security import (
    create_refresh_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    issue_access_token,
    verify_password,
)
from airfare_management.infrastructure.telemetry import (
    PrometheusMiddleware,
    configure_logging,
    metrics_response,
)
from airfare_management.shared import correlation_id
from airfare_management.whatsapp import events as wa_events

LOGGER = logging.getLogger("airfare.api")
from airfare_management.company_ids import (  # noqa: E402
    DEFAULT_COMPANY_ID,
    CompanyId,
    allocate_next_company_id,
    coerce_company_id,
    enforce_company_scope,
    is_company_id,
    remap_legacy_default_company_id,
    scoped_company_id,
)
from airfare_management.application.sod import (  # noqa: E402
    assert_not_last_admin,
    forbid_self_approval,
)
from airfare_management.application.nationality_catalog import (  # noqa: E402
    all_nationality_seed_rows,
)

DEFAULT_LOOKUPS: tuple[tuple[str, str, str], ...] = (
    ("departments", "FIN", "Finance"),
    ("departments", "OPS", "Operations"),
    ("departments", "HR", "Human Resources"),
    ("pay_groups", "PG1", "Pay Group 1"),
    ("pay_groups", "PG2", "Pay Group 2"),
    ("repair_centers", "HQ", "Head Office"),
    ("designations", "OFF", "Officer"),
    ("sub_sections", "GEN", "General"),
    *all_nationality_seed_rows(),
)
DEFAULT_PREFERENCES: tuple[tuple[str, str], ...] = (
    ("global_company_preference_rate", "150"),
    ("global_company_preference_days", "60"),
    ("airfare_rate", "150"),
    ("airfare_rate_days", "60"),
    ("max_entitlement_cap_rate", "150"),
)
EMPLOYEE_API_FIELDS = (
    "id",
    "code",
    "full_name",
    "company_id",
    "join_date",
    "department",
    "emp_department",
    "branch",
    "email",
    "pay_group",
    "repair_center",
    "designation",
    "nationality",
    "passport_no",
    "arabic_name",
    "cpr_no",
    "date_of_birth",
    "gender",
    "passport_expiry",
    "visa_no",
    "visa_expiry",
    "airline_sector",
    "travel_class",
    "last_airticket_date",
    "sub_section",
    "reporting_officer_id",
    "whatsapp_mobile",
    "custom_airfare_rate",
    "max_entitlement_cap_rate",
    "grade",
    "contract_type",
    "origin_country",
    "employment_status",
    "basic_salary",
    "hra",
    "special_duty_allowance",
    "monthly_salary",
    "probation_end_date",
    "active",
    "version",
)


class ApiModel(BaseModel):
    """Base request model with strict unknown-field handling."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginRequest(ApiModel):
    """Username/password login payload."""

    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class RefreshRequest(ApiModel):
    """Refresh-token rotation payload."""

    refresh_token: str = Field(min_length=40, max_length=200)


class PasswordChange(ApiModel):
    """Authenticated password-change payload."""

    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=12, max_length=200)


class UserCreate(ApiModel):
    """Administrative user creation payload."""

    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    roles: set[Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,39}$")]] = Field(
        min_length=1, max_length=10
    )
    employee_id: UUID | None = None
    company_id: str | None = Field(default=None, max_length=36)
    must_change_password: bool = False


class UserUpdate(ApiModel):
    """Administrative user update payload."""

    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    roles: set[Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,39}$")]] | None = Field(
        default=None, min_length=1, max_length=10
    )
    employee_id: UUID | None = None
    company_id: str | None = Field(default=None, max_length=36)
    active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=200)
    must_change_password: bool | None = None


class CompanyCreate(ApiModel):
    """Company creation payload."""

    code: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=200)
    arabic_name: str | None = Field(default=None, max_length=200)
    currency: str = Field(default="BHD", min_length=3, max_length=3)
    cr_no: str | None = Field(default=None, max_length=60)
    address: str | None = Field(default=None, max_length=500)
    po_box: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=60)
    email: str | None = Field(default=None, max_length=120)


class CompanyUpdate(ApiModel):
    """Mutable company branding fields."""

    name: str | None = Field(default=None, min_length=2, max_length=200)
    arabic_name: str | None = Field(default=None, max_length=200)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    cr_no: str | None = Field(default=None, max_length=60)
    address: str | None = Field(default=None, max_length=500)
    po_box: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=60)
    email: str | None = Field(default=None, max_length=120)
    active: bool | None = None


class EmployeeCreate(ApiModel):
    """Employee creation payload."""

    code: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    full_name: str = Field(min_length=2, max_length=200)
    company_id: CompanyId
    join_date: date
    department: str = Field(default="", max_length=100)
    emp_department: str = Field(default="", max_length=100)
    branch: str = Field(default="", max_length=100)
    pay_group: str = Field(default="", max_length=100)
    designation: str = Field(default="", max_length=100)
    nationality: str = Field(default="", max_length=100)
    passport_no: str = Field(default="", max_length=40)
    arabic_name: str = Field(default="", max_length=200)
    cpr_no: str = Field(default="", max_length=40)
    date_of_birth: date | None = None
    gender: str = Field(default="", max_length=20)
    passport_expiry: date | None = None
    visa_no: str = Field(default="", max_length=40)
    visa_expiry: date | None = None
    airline_sector: str = Field(default="", max_length=100)
    travel_class: str = Field(default="", max_length=40)
    last_airticket_date: date | None = None
    sub_section: str = Field(default="", max_length=100)
    reporting_officer_id: str | None = Field(default=None, max_length=200)
    whatsapp_mobile: str = Field(default="", max_length=32)
    email: EmailStr | None = None
    custom_airfare_rate: Decimal | None = Field(default=None, ge=0)
    max_entitlement_cap_rate: Decimal | None = Field(default=None, ge=0)
    repair_center: str = Field(default="", max_length=100)
    grade: str = Field(default="", max_length=20)
    contract_type: str = Field(default="", max_length=40)
    origin_country: str = Field(default="", max_length=100)
    employment_status: str = Field(default="active", max_length=40)
    basic_salary: Decimal | None = Field(default=None, ge=0)
    hra: Decimal | None = Field(default=None, ge=0)
    special_duty_allowance: Decimal | None = Field(default=None, ge=0)
    monthly_salary: Decimal | None = Field(default=None, ge=0)
    probation_end_date: date | None = None
    active: bool = True


class EmployeeUpdate(ApiModel):
    """Mutable employee profile fields."""

    full_name: str = Field(min_length=2, max_length=200)
    join_date: date
    company_id: CompanyId | None = None
    department: str = Field(default="", max_length=100)
    emp_department: str = Field(default="", max_length=100)
    branch: str = Field(default="", max_length=100)
    pay_group: str | None = Field(default=None, max_length=100)
    designation: str = Field(default="", max_length=100)
    nationality: str = Field(default="", max_length=100)
    passport_no: str = Field(default="", max_length=40)
    arabic_name: str = Field(default="", max_length=200)
    cpr_no: str = Field(default="", max_length=40)
    date_of_birth: date | None = None
    gender: str = Field(default="", max_length=20)
    passport_expiry: date | None = None
    visa_no: str = Field(default="", max_length=40)
    visa_expiry: date | None = None
    airline_sector: str = Field(default="", max_length=100)
    travel_class: str = Field(default="", max_length=40)
    last_airticket_date: date | None = None
    sub_section: str = Field(default="", max_length=100)
    reporting_officer_id: str | None = Field(default=None, max_length=200)
    whatsapp_mobile: str = Field(default="", max_length=32)
    email: EmailStr | None = None
    custom_airfare_rate: Decimal | None = Field(default=None, ge=0)
    max_entitlement_cap_rate: Decimal | None = Field(default=None, ge=0)
    repair_center: str = Field(default="", max_length=100)
    grade: str = Field(default="", max_length=20)
    contract_type: str = Field(default="", max_length=40)
    origin_country: str = Field(default="", max_length=100)
    employment_status: str = Field(default="active", max_length=40)
    basic_salary: Decimal | None = Field(default=None, ge=0)
    hra: Decimal | None = Field(default=None, ge=0)
    special_duty_allowance: Decimal | None = Field(default=None, ge=0)
    monthly_salary: Decimal | None = Field(default=None, ge=0)
    probation_end_date: date | None = None
    active: bool = True


class BalanceCreate(ApiModel):
    """Opening balance creation payload."""

    employee_id: UUID
    balance_year: int = Field(ge=2000, le=2200)
    opening_days: Decimal = Field(ge=0, le=365)
    paid_days: Decimal = Field(default=Decimal("0"), ge=0, le=365)
    opening_amount: Decimal = Field(ge=0)
    maximum_payout: Decimal = Field(ge=0)


class BalanceUpdate(ApiModel):
    """Mutable opening-balance values."""

    opening_days: Decimal = Field(ge=0, le=365)
    paid_days: Decimal = Field(ge=0, le=365)
    opening_amount: Decimal = Field(ge=0)
    maximum_payout: Decimal = Field(ge=0)


class EntitlementRequest(ApiModel):
    """Scenario-aware entitlement preview."""

    scenario: EntitlementScenario = EntitlementScenario.EXISTING
    target_date: date = Field(default_factory=date.today)
    allocation_year: int = Field(default_factory=lambda: date.today().year, ge=2000, le=2200)
    opening_days: Decimal = Field(ge=0)
    paid_days: Decimal = Field(ge=0)
    maximum_payout: Decimal = Field(ge=0)
    join_date: date | None = None
    previous_allocation_date: date | None = None
    carry_forward_cap: Decimal = Field(default=Decimal("30"), ge=0)
    current_working_days: int | None = Field(default=None, ge=0, le=360)


class AllocationPreviewRequest(ApiModel):
    """Airfare allocation engine preview payload."""

    employee_id: UUID | None = None
    as_of_date: date
    date_of_joining: date | None = None
    last_ticket_date: date | None = None
    opening_balance_days: Decimal | None = Field(default=None, ge=0)
    opening_balance_amount: Decimal | None = Field(default=None, ge=0)
    employee_custom_rate: Decimal | None = Field(default=None, ge=0)
    pay_group_rate: Decimal | None = Field(default=None, ge=0)
    global_company_preference_rate: Decimal | None = Field(default=None, ge=0)
    global_company_preference_days: Decimal | None = Field(default=None, gt=0)
    max_entitlement_cap_rate: Decimal | None = Field(default=None, ge=0)
    requested_ticket_amount: Decimal | None = Field(default=None, ge=0)
    excess_option: ExcessSettlementOption | None = None
    tenure_months: int | None = Field(default=None, ge=1, le=600)
    # Fixed monthly instalment for a loan; when set it wins over tenure_months.
    emi_amount: Decimal | None = Field(default=None, gt=0)

    @field_validator(
        "employee_id",
        "date_of_joining",
        "last_ticket_date",
        "opening_balance_days",
        "opening_balance_amount",
        "employee_custom_rate",
        "pay_group_rate",
        "global_company_preference_rate",
        "global_company_preference_days",
        "max_entitlement_cap_rate",
        "requested_ticket_amount",
        "excess_option",
        "tenure_months",
        "emi_amount",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value


class AllocationIssueRequest(ApiModel):
    """Issue a ticket using the allocation engine and persist excess handling."""

    employee_id: UUID
    as_of_date: date
    requested_ticket_amount: Decimal = Field(ge=0)
    excess_option: ExcessSettlementOption | None = None
    tenure_months: int | None = Field(default=None, ge=1, le=600)
    emi_amount: Decimal | None = Field(default=None, gt=0)
    origin_code: str = Field(default="ORG", min_length=3, max_length=3)
    destination_code: str = Field(default="DST", min_length=3, max_length=3)
    notes: str = Field(default="", max_length=4000)
    manager_approval: str = Field(default="", max_length=200)
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)
    trip_type: Literal["ROUND_TRIP", "ONE_WAY"] = "ROUND_TRIP"
    leave_start_date: date | None = None
    leave_end_date: date | None = None
    # Required when the fare check is red under the "enforce" mode.
    fare_reason: str = Field(default="", max_length=500)
    defer_whatsapp: bool = False
    # Opt-in notify (PeopleSoft/greytHR pattern: Save without submit/notify).
    notify_whatsapp: bool = False
    # Pack composition for Issue & WhatsApp (one merged PDF).
    wa_include_slip: bool = True
    wa_include_ticket_doc: bool = True
    wa_include_leave_doc: bool = True
    # Explicit "All documents (merged)" pack → filename Merged-{code}.pdf
    wa_include_merged: bool = False
    # Approved ESS leave + ticket request this allocation fulfils.
    ess_request_id: UUID | None = None

    @field_validator(
        "excess_option", "tenure_months", "emi_amount", "ess_request_id", mode="before"
    )
    @classmethod
    def _blank_issue_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @field_validator("leave_start_date", "leave_end_date", mode="before")
    @classmethod
    def _blank_leave_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @model_validator(mode="after")
    def _leave_window_consistent(self) -> "AllocationIssueRequest":
        start = self.leave_start_date
        end = self.leave_end_date
        if (start is None) != (end is None):
            raise ValueError(
                "leave_start_date and leave_end_date must be provided together."
            )
        if start is not None and end is not None and end < start:
            raise ValueError("leave_end_date cannot be before leave_start_date.")
        return self

    @field_validator("manager_approval", "manager_whatsapp", "notes", mode="before")
    @classmethod
    def _blank_str(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_numbers(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value

    @field_validator("trip_type", mode="before")
    @classmethod
    def _trip_type_upper(cls, value: object) -> object:
        if value is None or value == "":
            return "ROUND_TRIP"
        return str(value).strip().upper()



class TicketWhatsAppNotifyRequest(ApiModel):
    """Notify managers on an existing ticket with A4 + Ticket + Leave settlement docs."""

    manager_approval: str = Field(default="", max_length=200)
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)
    trip_type: Literal["ROUND_TRIP", "ONE_WAY"] | None = None
    purpose: Literal["issue", "update"] = "issue"
    include_employee: bool | None = None
    wa_include_slip: bool = True
    wa_include_ticket_doc: bool = True
    wa_include_leave_doc: bool = True
    wa_include_merged: bool = False


class AllocationPrintRequest(AllocationPreviewRequest):
    """Print-format payload for an Atlas-style airfare allocation slip.

    When ``ticket_id`` is set, MSSQL ticket row is the source of truth and
    ``as_of_date`` / employee fields may be omitted (filled from the ticket).
    """

    as_of_date: date | None = None  # type: ignore[assignment]
    origin_code: str = Field(default="ORG", min_length=3, max_length=3)
    destination_code: str = Field(default="DST", min_length=3, max_length=3)
    notes: str = Field(default="", max_length=4000)
    ticket_code: str | None = Field(default=None, max_length=40)
    status: str = Field(default="APPROVED", max_length=40)
    ticket_id: UUID | None = None

    @model_validator(mode="after")
    def _require_ticket_or_preview_keys(self) -> "AllocationPrintRequest":
        if self.ticket_id is None and self.as_of_date is None:
            raise ValueError("as_of_date is required when ticket_id is omitted")
        if self.ticket_id is None and self.employee_id is None:
            raise ValueError("employee_id is required when ticket_id is omitted")
        return self


class LoanPreviewRequest(ApiModel):
    """Loan calculation payload: either a tenure (installments) or a fixed EMI amount."""

    principal: Decimal = Field(gt=0)
    annual_rate: Decimal = Field(ge=0, le=100)
    installments: int | None = Field(default=None, gt=0, le=600)
    emi_amount: Decimal | None = Field(default=None, gt=0)

    @field_validator("installments", "emi_amount", mode="before")
    @classmethod
    def _blank_terms_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @model_validator(mode="after")
    def _terms_given(self) -> "LoanPreviewRequest":
        if self.installments is None and self.emi_amount is None:
            raise ValueError("Enter the number of months or the EMI amount.")
        return self


class RunEmiRequest(ApiModel):
    """Generate reducing-balance EMI schedules for an employee's active loans."""

    employee_id: UUID


class TicketCreate(ApiModel):
    """Ticket workflow creation payload."""

    employee_id: UUID
    travel_date: date
    origin_code: str = Field(min_length=3, max_length=3)
    destination_code: str = Field(min_length=3, max_length=3)
    ticket_cost: Decimal = Field(ge=0)
    entitlement: Decimal = Field(ge=0)
    company_paid: Decimal = Field(ge=0)
    excess_handling: Literal[
        "CONVERT_TO_LOAN", "COMPANY_PAID", "SELF_PAID", "SELF_PAID_FULL", "ENTITLEMENT_AMOUNT"
    ] = "SELF_PAID"
    notes: str = Field(default="", max_length=4000)
    leave_start_date: date | None = None
    leave_end_date: date | None = None

    @field_validator("leave_start_date", "leave_end_date", mode="before")
    @classmethod
    def _blank_create_leave(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @model_validator(mode="after")
    def _create_leave_window_consistent(self) -> "TicketCreate":
        start = self.leave_start_date
        end = self.leave_end_date
        if (start is None) != (end is None):
            raise ValueError(
                "leave_start_date and leave_end_date must be provided together."
            )
        if start is not None and end is not None and end < start:
            raise ValueError("leave_end_date cannot be before leave_start_date.")
        return self


class LeaveReturnRequest(ApiModel):
    """Close leave: returned to work, or employee-cancelled (will not return)."""

    actual_return_date: date
    note: str = Field(default="", max_length=500)
    outcome: Literal["returned", "cancelled"] = "returned"


class TicketUpdate(ApiModel):
    """Editable ticket fields (including paid corrections with loan revise)."""

    travel_date: date
    origin_code: str = Field(min_length=3, max_length=3)
    destination_code: str = Field(min_length=3, max_length=3)
    ticket_cost: Decimal = Field(ge=0)
    entitlement: Decimal = Field(ge=0)
    # Ignored on update — the settlement engine recomputes company_paid/company_payout.
    # Optional so clients stop having to echo a misleading value.
    company_paid: Decimal = Field(default=Decimal("0"), ge=0)
    excess_handling: Literal[
        "CONVERT_TO_LOAN",
        "COMPANY_PAID",
        "SELF_PAID",
        "SELF_PAID_FULL",
        "ENTITLEMENT_AMOUNT",
        "LOAN",
    ] = "SELF_PAID"
    notes: str = Field(default="", max_length=4000)
    tenure_months: int | None = Field(default=None, ge=1, le=600)
    emi_amount: Decimal | None = Field(default=None, gt=0)
    leave_start_date: date | None = None
    leave_end_date: date | None = None
    manager_approval: str = Field(default="", max_length=200)
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)
    notify_whatsapp: bool = False
    # WhatsApp pack parts (SAP-style user control — only checked docs are merged).
    wa_include_slip: bool = True
    wa_include_ticket_doc: bool = True
    wa_include_leave_doc: bool = True
    wa_include_merged: bool = False

    @field_validator("leave_start_date", "leave_end_date", "emi_amount", mode="before")
    @classmethod
    def _blank_ticket_leave(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @model_validator(mode="after")
    def _ticket_leave_window_consistent(self) -> "TicketUpdate":
        start = self.leave_start_date
        end = self.leave_end_date
        if (start is None) != (end is None):
            raise ValueError(
                "leave_start_date and leave_end_date must be provided together."
            )
        if start is not None and end is not None and end < start:
            raise ValueError("leave_end_date cannot be before leave_start_date.")
        return self

    @field_validator("manager_approval", "manager_whatsapp", "notes", mode="before")
    @classmethod
    def _blank_ticket_str(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_ticket_numbers(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value


class StatusChange(ApiModel):
    """Ticket workflow transition.

    Stages (display): Draft → Waiting for approval → Waiting for payment → Paid.
    Reject requires a reason (approval-management best practice).
    """

    status: Literal["draft", "submitted", "approved", "rejected", "paid"]
    reason: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _reason_for_rejection(self) -> "StatusChange":
        if self.status == "rejected" and not self.reason.strip():
            raise ValueError("Give a reason when rejecting a ticket.")
        return self


class EssStatusChange(ApiModel):
    """ESS decision: a rejection must say why; the employee is told on WhatsApp."""

    status: Literal["approved", "rejected", "paid"]
    reason: str = Field(default="", max_length=500)
    notify_whatsapp: bool = True

    @model_validator(mode="after")
    def _reason_for_rejection(self) -> "EssStatusChange":
        if self.status == "rejected" and not self.reason.strip():
            raise ValueError("Give a reason when rejecting a request.")
        return self


class LoanCreate(LoanPreviewRequest):
    """Loan creation payload."""

    employee_id: UUID
    source_ticket_id: str | None = None
    first_due_date: date


class OpeningLoanCreate(LoanPreviewRequest):
    """A loan that already exists: original amount, and how much has been recovered."""

    employee_id: UUID
    already_paid: Decimal = Field(default=Decimal("0"), ge=0)
    first_due_date: date
    as_of: date | None = None


class PaymentCreate(ApiModel):
    """Loan recovery posting payload."""

    amount: Decimal = Field(gt=0)
    paid_on: date
    reference: str = Field(default="", max_length=100)


class LoanPaymentEdit(ApiModel):
    """Correction of a paid EMI; the reason is kept in the audit log."""

    amount: Decimal = Field(gt=0)
    paid_on: date
    reference: str = Field(default="", max_length=100)
    reason: str = Field(min_length=3, max_length=300)
    version: int = Field(ge=1)


class LoanPaymentDelete(ApiModel):
    """Removal of a paid EMI; the reason is kept in the audit log."""

    reason: str = Field(min_length=3, max_length=300)
    version: int = Field(ge=1)


class LoanDeferRequest(ApiModel):
    """Loan deferment request."""

    deferred_until: date


class LoanRestructureRequest(ApiModel):
    """Replacement terms for a current loan balance (tenure or fixed EMI)."""

    annual_rate: Decimal = Field(ge=0, le=100)
    installments: int | None = Field(default=None, gt=0, le=600)
    emi_amount: Decimal | None = Field(default=None, gt=0)
    first_due_date: date

    @field_validator("installments", "emi_amount", mode="before")
    @classmethod
    def _blank_terms_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @model_validator(mode="after")
    def _terms_given(self) -> "LoanRestructureRequest":
        if self.installments is None and self.emi_amount is None:
            raise ValueError("Enter the number of months or the EMI amount.")
        return self


class BulkSettlementItem(ApiModel):
    """One item in an atomic settlement batch."""

    loan_id: UUID
    amount: Decimal = Field(gt=0)
    paid_on: date
    reference: str = Field(default="", max_length=100)


class BulkSettlementRequest(ApiModel):
    """Atomic group of loan settlements."""

    items: list[BulkSettlementItem] = Field(min_length=1, max_length=500)


class PreferenceUpsert(ApiModel):
    """Preference layer update."""

    scope_type: Literal[
        "global",
        "pay_group",
        "repair_center",
        "user",
        "default",
        "company",
        "branch",
        "department",
    ]
    scope_id: str = Field(default="", max_length=100)
    preference_key: str = Field(min_length=1, max_length=200)
    value: Any
    is_locked: bool = False


class AllocationWhatsAppPolicyRequest(ApiModel):
    """Operator rules for allocation WhatsApp recipients + silent single-PDF pack."""

    attachment_mode: Literal["single_pack", "slip_only"] = "single_pack"
    send_text: bool = True
    caption_style: Literal["short", "detailed"] = "detailed"
    include_employee: bool = True


HELP_ASK_COOLDOWN_SECONDS = 3.0


class HelpTurn(ApiModel):
    """One earlier question/answer of the same help conversation (for follow-ups)."""

    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(default="", max_length=2000)


class HelpQuestion(ApiModel):
    """Help-assistant question from any signed-in user."""

    question: str = Field(min_length=2, max_length=500)
    style: Literal["simple", "steps", "detailed", "example"] | None = None
    history: list[HelpTurn] = Field(default_factory=list, max_length=3)


class HelpFeedback(ApiModel):
    """Was the assistant's answer helpful? References the stored answer, never client text."""

    answer_id: str = Field(min_length=1, max_length=36)
    helpful: bool
    note: str = Field(default="", max_length=500)


class MyPreferenceUpsert(ApiModel):
    """Self-service preference; only appearance keys are user-writable.

    ``ui.theme`` holds a theme id; ``ui.locale`` is ``en`` or ``ar``; ``report.view.<report>`` holds a saved report
    layout as ``<standard|grouped|summary|share|ranked|calendar>:<group column index>:<hide zero 0|1>``;
    ``report.range.<report>`` holds the last-used period: a relative preset name,
    ``fiscal_year:<yyyy>`` or ``custom:<from>:<to>`` (ISO dates, either may be empty).
    """

    preference_key: str = Field(
        max_length=80, pattern=r"^(ui\.(theme|locale)|report\.(view|range)\.[a-z0-9-]{1,60})$"
    )
    value: str | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _value_matches_key(self) -> "MyPreferenceUpsert":
        if self.value is None:
            return self
        if self.preference_key == "ui.theme":
            pattern = r"^[a-z0-9-]+$"
        elif self.preference_key == "ui.locale":
            pattern = r"^(en|ar)$"
        elif self.preference_key.startswith("report.range."):
            pattern = (
                r"^(all|today|yesterday|this_week|last_week|this_month|last_month|this_quarter"
                r"|last_quarter|this_year|ytd|last_year|fiscal_year:\d{4}"
                r"|custom:(\d{4}-\d{2}-\d{2})?:(\d{4}-\d{2}-\d{2})?)$"
            )
        else:
            pattern = r"^(standard|grouped|summary|share|ranked|calendar):\d{1,2}:[01]$"
        if not re.fullmatch(pattern, self.value):
            raise ValueError("Invalid value for this preference.")
        return self


class LookupUpsert(ApiModel):
    """Reference lookup creation payload."""

    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=200)
    active: bool = True


class RateCreate(ApiModel):
    """Effective-dated entitlement rate."""

    scope_type: Literal["global", "company", "pay_group", "employee"]
    scope_id: str = Field(default="", max_length=100)
    amount: Decimal = Field(ge=0)
    effective_from: date
    effective_to: date | None = None
    cap_amount: Decimal | None = Field(default=None, ge=0)


class RateUpdate(ApiModel):
    """Mutable fields for an existing entitlement rate."""

    amount: Decimal = Field(ge=0)
    effective_from: date
    effective_to: date | None = None
    cap_amount: Decimal | None = Field(default=None, ge=0)


class EssRequestCreate(ApiModel):
    """Employee self-service leave + air ticket request.

    Leave from/to are both inclusive (leave days = to - from + 1). A return trip may
    carry the return flight date; a one-way trip never does.
    """

    employee_id: UUID
    request_type: Literal["airfare", "ticket", "loan"]
    travel_date: date
    origin_code: str = Field(min_length=3, max_length=3)
    destination_code: str = Field(min_length=3, max_length=3)
    notes: str = Field(default="", max_length=4000)
    trip_type: Literal["ROUND_TRIP", "ONE_WAY"] = "ROUND_TRIP"
    return_date: date | None = None
    leave_start_date: date | None = None
    leave_end_date: date | None = None
    # Tell the approver (reporting officer, else HR WhatsApp) a request is waiting.
    notify_whatsapp: bool = True

    @field_validator("trip_type", mode="before")
    @classmethod
    def _ess_trip_type_upper(cls, value: object) -> object:
        if value is None or value == "":
            return "ROUND_TRIP"
        return str(value).strip().upper()

    @field_validator("return_date", "leave_start_date", "leave_end_date", mode="before")
    @classmethod
    def _ess_blank_dates(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @model_validator(mode="after")
    def _ess_dates_consistent(self) -> "EssRequestCreate":
        start = self.leave_start_date
        end = self.leave_end_date
        if (start is None) != (end is None):
            raise ValueError("Leave from and Leave to must be provided together.")
        if start is not None and end is not None and end < start:
            raise ValueError("Leave to cannot be before Leave from.")
        if (
            self.trip_type == "ROUND_TRIP"
            and self.return_date is not None
            and self.return_date < self.travel_date
        ):
            raise ValueError("Return date cannot be before the departure date.")
        return self


class EssRequestUpdate(EssRequestCreate):
    """Edit a submitted or approved (not yet ticketed) request; the employee cannot change."""

    # CR: default edit Save must NOT notify — "Save & WhatsApp" is the explicit opt-in.
    # (Create keeps notify_whatsapp=True: submitting a new request is a material event.)
    notify_whatsapp: bool = False


class ExpenseAnomalyRequest(ApiModel):
    """Pay-group expense anomaly check."""

    claim_amount: Decimal = Field(gt=0)
    pay_group: str = Field(default="", max_length=100)


class EmiRiskRequest(ApiModel):
    """EMI default-risk scoring before loan approval."""

    principal: Decimal = Field(gt=0)
    tenure_months: int = Field(gt=0, le=600)
    employee_id: UUID | None = None
    entitlement: Decimal | None = Field(default=None, ge=0)


class AgentChatRequest(ApiModel):
    """Schema-gated AI Data Agent chat turn."""

    message: str = Field(min_length=1, max_length=2000)
    apply_fix: str | None = Field(default=None, max_length=80)
    auto_repair_mode: bool = False
    apply_token: str | None = Field(default=None, max_length=64)
    confirm: str | None = Field(default=None, max_length=20)


class AgentRepairApplyRequest(ApiModel):
    """Confirm a previously previewed whitelisted repair."""

    apply_token: str = Field(min_length=8, max_length=64)
    confirm: Literal["APPLY"]
    auto_repair_mode: bool = True


class SaaSilentFixRequest(ApiModel):
    """Zero-risk SAA silent fixes (whitelist only)."""

    codes: list[str] = Field(default_factory=lambda: ["update_statistics"])
    confirm: Literal["SILENT_APPLY"] = "SILENT_APPLY"


class ReportTemplateCreate(ApiModel):
    """Create a Crystal-style report template."""

    code: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=200)
    dataset: ReportName
    definition: dict[str, Any] = Field(default_factory=dict)


class ReportTemplateUpdate(ApiModel):
    """Update a saved report template."""

    title: str = Field(min_length=1, max_length=200)
    definition: dict[str, Any] = Field(default_factory=dict)


class CrystalExportRequest(ApiModel):
    """Export a Crystal .rpt via BIP when configured."""

    report_id: str = Field(min_length=1, max_length=120)


class EmployeeImportCommitRow(ApiModel):
    """One employee row selected for import (Focus-style master fields)."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    row: int = Field(ge=1)
    code: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    full_name: str = Field(min_length=2, max_length=200)
    # Accept Focus Soft company names; commit resolves/creates the company master.
    company_id: str = Field(min_length=1, max_length=200)
    join_date: date
    department: str = Field(default="", max_length=100)
    emp_department: str = Field(default="", max_length=100)
    branch: str = Field(default="", max_length=100)
    pay_group: str = Field(default="", max_length=100)
    designation: str = Field(default="", max_length=100)
    nationality: str = Field(default="", max_length=100)
    passport_no: str = Field(default="", max_length=40)
    arabic_name: str = Field(default="", max_length=200)
    cpr_no: str = Field(default="", max_length=40)
    date_of_birth: date | None = None
    gender: str = Field(default="", max_length=20)
    passport_expiry: date | None = None
    visa_no: str = Field(default="", max_length=40)
    visa_expiry: date | None = None
    airline_sector: str = Field(default="", max_length=100)
    travel_class: str = Field(default="", max_length=40)
    last_airticket_date: date | None = None
    sub_section: str = Field(default="", max_length=100)
    reporting_officer_id: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    custom_airfare_rate: Decimal | None = Field(default=None, ge=0)
    max_entitlement_cap_rate: Decimal | None = Field(default=None, ge=0)
    repair_center: str = Field(default="", max_length=100)
    grade: str = Field(default="", max_length=20)
    contract_type: str = Field(default="", max_length=40)
    origin_country: str = Field(default="", max_length=100)
    employment_status: str = Field(default="active", max_length=40)
    basic_salary: Decimal | None = Field(default=None, ge=0)
    hra: Decimal | None = Field(default=None, ge=0)
    special_duty_allowance: Decimal | None = Field(default=None, ge=0)
    monthly_salary: Decimal | None = Field(default=None, ge=0)
    probation_end_date: date | None = None
    selected: bool = True


class EmployeeImportCommit(ApiModel):
    """Commit a verified employee import selection."""

    rows: list[EmployeeImportCommitRow] = Field(min_length=1, max_length=10_000)


class OpeningBalanceImportCommitRow(ApiModel):
    """One opening-balance row selected for import."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    row: int = Field(ge=1)
    employee_code: str = Field(min_length=1, max_length=30)
    employee_id: UUID
    balance_year: int = Field(ge=2000, le=2200)
    # Upper bound is Settings max_balance_days, enforced by the import preview.
    opening_days: Decimal = Field(ge=0)
    paid_days: Decimal = Field(default=Decimal("0"), ge=0)
    opening_amount: Decimal = Field(ge=0)
    maximum_payout: Decimal = Field(ge=0)
    selected: bool = True


class OpeningBalanceImportCommit(ApiModel):
    """Commit a verified opening-balance import selection."""

    rows: list[OpeningBalanceImportCommitRow] = Field(min_length=1, max_length=10_000)


class EraseDataRequest(ApiModel):
    """Destructive operational reset confirmation."""

    confirm: Literal["ERASE_ALL_DATA"]


class SettingsBatchUpdate(ApiModel):
    """Batch update for the global rule-engine settings console."""

    settings: dict[str, Any] = Field(min_length=1)


class DocumentRequest(ApiModel):
    """Document preview/generation payload.

    employee_id is optional — Focus Soft issues offer/contract vouchers from
    recruitment before Employee Master exists. Party details live in params.
    """

    kind: Literal["offer_letter", "contract"]
    template_key: str = Field(min_length=1, max_length=40)
    employee_id: UUID | None = None
    company_id: CompanyId | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    notify_whatsapp: bool = False
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)

    @model_validator(mode="before")
    @classmethod
    def _coerce_json_string_body(cls, data: Any) -> Any:
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, dict):
            return data
        params = data.get("params")
        if isinstance(params, str):
            try:
                data["params"] = json.loads(params)
            except json.JSONDecodeError:
                data["params"] = {}
        elif params is None:
            data["params"] = {}
        return data

    @field_validator("manager_whatsapp", mode="before")
    @classmethod
    def _blank_doc_wa(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_doc_wa_list(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value


class DocumentUpdateRequest(ApiModel):
    """Edit an issued voucher and regenerate PDF (keeps voucher_no)."""

    template_key: str | None = Field(default=None, min_length=1, max_length=40)
    employee_id: UUID | None = None
    company_id: CompanyId | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    notify_whatsapp: bool = False
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("manager_whatsapp", mode="before")
    @classmethod
    def _blank_doc_upd_wa(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_doc_upd_wa_list(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value


class DocumentWhatsAppRequest(ApiModel):
    """Send an already-issued document PDF via Evolution WhatsApp."""

    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("manager_whatsapp", mode="before")
    @classmethod
    def _blank_send_wa(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_send_wa_list(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value


LifecycleKind = Literal[
    "warning_letter",
    "salary_increment",
    "experience_certificate",
    "relieving_certificate",
    "disciplinary_notice",
    "promotion_notice",
    "mistake_with_fine",
]

HrFormKind = Literal[
    "warning_letter",
    "salary_increment",
    "experience_certificate",
    "relieving_certificate",
    "disciplinary_notice",
    "promotion_notice",
    "mistake_with_fine",
    "offer_letter",
    "contract",
]


class LifecycleDocumentRequest(ApiModel):
    """Preview / issue an HR lifecycle letter (warning, increment, certificates, …)."""

    kind: LifecycleKind
    template_key: str = Field(min_length=1, max_length=40)
    employee_id: UUID | None = None
    company_id: CompanyId | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    status: Literal["draft", "pending_signature", "signed", "issued"] = "issued"
    notify_whatsapp: bool = False
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)

    @model_validator(mode="before")
    @classmethod
    def _coerce_json_string_body(cls, data: Any) -> Any:
        """Tolerate accidental double-JSON (body or params sent as a string)."""
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, dict):
            return data
        params = data.get("params")
        if isinstance(params, str):
            try:
                data["params"] = json.loads(params)
            except json.JSONDecodeError:
                data["params"] = {}
        elif params is None:
            data["params"] = {}
        return data

    @field_validator("manager_whatsapp", mode="before")
    @classmethod
    def _blank_lc_wa(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_lc_wa_list(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value


class LifecycleDocumentUpdateRequest(ApiModel):
    """Edit an issued lifecycle letter and regenerate PDF (keeps voucher_no)."""

    template_key: str | None = Field(default=None, min_length=1, max_length=40)
    employee_id: UUID | None = None
    company_id: CompanyId | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    status: Literal["draft", "pending_signature", "signed", "issued"] | None = None
    notify_whatsapp: bool = False
    manager_whatsapp: str = Field(default="", max_length=256)
    manager_whatsapp_numbers: list[str] = Field(default_factory=list, max_length=5)

    @model_validator(mode="before")
    @classmethod
    def _coerce_json_string_body(cls, data: Any) -> Any:
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, dict):
            return data
        params = data.get("params")
        if isinstance(params, str):
            try:
                data["params"] = json.loads(params)
            except json.JSONDecodeError:
                data["params"] = {}
        elif params is None:
            data["params"] = {}
        return data

    @field_validator("manager_whatsapp", mode="before")
    @classmethod
    def _blank_lc_upd_wa(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("manager_whatsapp_numbers", mode="before")
    @classmethod
    def _blank_lc_upd_wa_list(cls, value: object) -> object:
        if value is None or value == "":
            return []
        return value


class HrFormFieldPayload(ApiModel):
    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    type: Literal["text", "textarea", "number", "date", "dropdown", "file", "signature"] = "text"
    required: bool = False
    active: bool = True
    sort_order: int = 0
    options: list[str] = Field(default_factory=list)
    deleted_at: str | None = None
    # Print format builder (Frappe / PDF-designer inspired)
    print_zone: Literal[
        "header", "particulars", "middle", "footer", "signatures", "hidden"
    ] = "particulars"
    print_after: str | None = Field(default=None, max_length=64)
    print_align: Literal["left", "center", "right", "justify"] = "left"
    print_width: Literal["full", "half", "third", "quarter"] = "full"
    print_label_pos: Literal["beside", "above", "value_only", "label_only"] = "beside"
    print_bold: bool = False
    print_show_label: bool = True
    print_format: Literal[
        "plain",
        "currency",
        "percent",
        "date_long",
        "date_short",
        "uppercase",
        "lowercase",
        "title",
        "yes_no",
        "multiline",
    ] = "plain"
    print_prefix: str = Field(default="", max_length=40)
    print_suffix: str = Field(default="", max_length=40)
    print_size: Literal["small", "normal", "large", "xlarge"] = "normal"
    print_vspace: Literal["tight", "normal", "loose", "section"] = "normal"
    print_border: Literal["none", "underline", "box", "top", "bottom"] = "none"
    print_italic: bool = False
    print_show_empty: bool = False
    print_indent: Literal["none", "indent", "double"] = "none"
    print_label_width: Literal["narrow", "normal", "wide"] = "normal"
    print_hline: bool = False
    print_role: Literal["field", "section", "spacer", "static"] = "field"
    print_color: Literal["default", "muted", "emphasis", "danger"] = "default"
    print_line_height: Literal["compact", "normal", "relaxed"] = "normal"
    print_bg: Literal["none", "tint", "shade"] = "none"
    print_page_break: bool = False
    print_static_text: str = Field(default="", max_length=500)
    print_include: bool = False
    print_label_bold: bool = False
    print_keep_together: bool = True
    print_empty_as: Literal["dash", "blank", "na", "pending"] = "dash"


class HrFormCreateRequest(ApiModel):
    kind: HrFormKind
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    fields: list[HrFormFieldPayload] = Field(default_factory=list)


class HrFormUpdateRequest(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    fields: list[HrFormFieldPayload] | None = None


class HrTemplateUpsertRequest(ApiModel):
    key: str = Field(min_length=1, max_length=40)
    kind: LifecycleKind
    label: str = Field(min_length=1, max_length=200)
    body_html: str = Field(min_length=1)
    description: str = Field(default="", max_length=1000)
    required_params: list[str] = Field(default_factory=list)
    optional_params: list[str] = Field(default_factory=list)
    request_signature: bool = False


class SignatureStatusRequest(ApiModel):
    status: Literal["draft", "pending_signature", "signed", "issued"]
    signature_data: str | None = Field(default=None, max_length=200_000)


class ConvertFineToLoanRequest(ApiModel):
    """Convert an issued Mistake with Fine document into an interest-free recovery loan."""

    tenure_months: int | None = Field(default=None, ge=1, le=60)
    annual_rate: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    consent_acknowledged: bool = True

class BackupCreateRequest(ApiModel):
    """Create a catalogued database backup."""

    kind: Literal["logical", "mssql"] = "logical"


class BackupRestoreRequest(ApiModel):
    """Restore from a catalogued backup file."""

    file_name: str = Field(min_length=1, max_length=260)
    confirm: Literal["RESTORE_CONFIRM"]


class BackupRootRequest(ApiModel):
    """Set the on-disk backup catalog folder (AIRFARE_BACKUP_ROOT)."""

    path: str = Field(min_length=1, max_length=500)


class BackupBrowseFolderRequest(ApiModel):
    """Create a subfolder while browsing the backup path picker."""

    parent: str = Field(min_length=1, max_length=500)
    name: str = Field(min_length=1, max_length=80)


class BackupRevealRequest(ApiModel):
    """Open a folder in the OS file manager."""

    path: str = Field(min_length=1, max_length=500)


TemplateName = Literal[
    "employees",
    "commissions",
    "opening-balances",
    "tickets",
    "loans",
    "ess-requests",
    "lookups",
    "entitlement-rates",
    "entitlement-preview",
    "allocation-preview",
    "report-employee-master",
    "report-opening-balances",
    "report-entitlements",
    "report-ticket-register",
    "report-loan-outstanding",
    "report-excess-recovery",
    "report-loan-statement",
]


def _row(row: object, *fields: str) -> dict[str, Any]:
    return {field: getattr(row, field) for field in fields}


USER_API_FIELDS = (
    "id",
    "username",
    "display_name",
    "roles",
    "active",
    "employee_id",
    "company_id",
    "last_login_at",
    "failed_login_count",
    "locked_until",
    "must_change_password",
)


def _user_row(item: UserRow) -> dict[str, Any]:
    return _row(item, *USER_API_FIELDS)


def _iam_user_audit(
    session: Session,
    *,
    actor_id: str,
    action: str,
    user_id: str,
    changes: dict[str, Any],
) -> None:
    session.add(
        AuditRow(
            occurred_at=datetime.now(UTC),
            actor_id=actor_id,
            action=action,
            entity_type="user",
            entity_id=user_id,
            changes=changes,
        )
    )


def _validate_user_company_id(session: Session, company_id: str | None) -> str | None:
    if company_id is None or not str(company_id).strip():
        return None
    cid = coerce_company_id(company_id)
    company = session.get(CompanyRow, cid)
    if company is None or company.deleted_at is not None:
        raise DomainError("validation_error", f"Unknown company: {cid}.")
    return cid


def _with_employee_fields(body: dict[str, Any], employee: EmployeeRow | None) -> dict[str, Any]:
    """Attach human-readable employee fields used by HCM list + allocation print preview."""
    if employee is None:
        body["employee_code"] = None
        body["employee_name"] = None
        body["employee_label"] = str(body.get("employee_id") or "—")
        body.setdefault("arabic_name", None)
        body.setdefault("nationality", None)
        body.setdefault("department", None)
        body.setdefault("designation", None)
        body.setdefault("pay_group", None)
        body.setdefault("sub_section", None)
        body.setdefault("join_date", None)
        return body
    body["employee_code"] = employee.code
    body["employee_name"] = employee.full_name
    body["employee_label"] = f"{employee.code} — {employee.full_name}"
    body["arabic_name"] = getattr(employee, "arabic_name", None) or ""
    body["nationality"] = employee.nationality
    body["department"] = employee.department
    body["designation"] = employee.designation
    body["pay_group"] = employee.pay_group
    body["sub_section"] = getattr(employee, "sub_section", None) or ""
    body["join_date"] = employee.join_date.isoformat() if employee.join_date else None
    return body


def _attach_employees(session: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve UUID employee_id values to ERPNext-style employee numbers for display."""
    identifiers = [row.get("employee_id") for row in rows if row.get("employee_id")]
    if not identifiers:
        return rows
    people = {
        str(employee.id): employee
        for employee in session.scalars(
            select(EmployeeRow).where(EmployeeRow.id.in_(identifiers))
        )
    }
    return [
        _with_employee_fields(row, people.get(str(row.get("employee_id"))))
        for row in rows
    ]


def _decimal_text(value: Decimal | None, places: int | None = None) -> str | None:
    """Serialize a Decimal without scientific notation."""
    if value is None:
        return None
    if places is not None:
        value = atlas_round(value, places)
    return format(value, "f")


def _ticket_display(ticket: TicketRow) -> dict[str, Any]:
    """Public sequential ticket identifiers shown in the UI."""
    return {
        "ticket_number": ticket.ticket_number,
        "ticket_code": ticket.ticket_code,
    }


LIVE_TICKET_STATUSES = ("draft", "submitted", "approved", "paid")


def _assert_no_same_date_ticket(
    session: Session,
    employee_id: UUID | str,
    travel_date: date,
    exclude_ticket_id: str | None = None,
) -> None:
    """One live ticket per employee per travel date (rejected tickets do not count)."""
    query = select(TicketRow).where(
        TicketRow.employee_id == UUID(str(employee_id)),
        TicketRow.travel_date == travel_date,
        TicketRow.deleted_at.is_(None),
        TicketRow.status.in_(LIVE_TICKET_STATUSES),
    )
    if exclude_ticket_id is not None:
        query = query.where(TicketRow.id != str(exclude_ticket_id))
    existing = session.scalars(query.limit(1)).first()
    if existing is not None:
        label = existing.ticket_code or "another ticket"
        raise DomainError(
            "duplicate_travel_date",
            f"This employee already has {label} ({existing.status}) on "
            f"{travel_date:%d %b %Y}. Only one ticket per employee per travel date is "
            "allowed; edit that ticket or choose a different date.",
        )


def _assert_ticket_date_order(
    session: Session,
    employee_id: UUID | str,
    travel_date: date,
    *,
    exclude_ticket_id: str | None = None,
    previous_date: date | None = None,
) -> None:
    """Keep each employee's live tickets in travel-date order (rejected tickets do not count).

    A new ticket must be dated after the latest live ticket; an earlier date is only
    possible once the later ticket is deleted. An edit (``previous_date`` given) may
    move a ticket's date but not past another live ticket.
    """
    query = select(TicketRow).where(
        TicketRow.employee_id == UUID(str(employee_id)),
        TicketRow.deleted_at.is_(None),
        TicketRow.status.in_(LIVE_TICKET_STATUSES),
    )
    if exclude_ticket_id is not None:
        query = query.where(TicketRow.id != str(exclude_ticket_id))
    if previous_date is None:
        query = query.where(TicketRow.travel_date >= travel_date)
    else:
        low, high = sorted((previous_date, travel_date))
        query = query.where(TicketRow.travel_date >= low, TicketRow.travel_date <= high)
    blocking = session.scalars(
        query.order_by(TicketRow.travel_date.desc(), TicketRow.created_at.desc()).limit(1)
    ).first()
    if blocking is None:
        return
    label = blocking.ticket_code or "another ticket"
    if previous_date is None:
        raise DomainError(
            "ticket_date_before_latest",
            f"This employee already has {label} ({blocking.status}) on "
            f"{blocking.travel_date:%d %b %Y}. A new ticket must be dated after the latest "
            "ticket; to enter an earlier date, delete the later ticket first.",
        )
    raise DomainError(
        "ticket_date_crosses_ticket",
        f"Moving this ticket to {travel_date:%d %b %Y} would pass {label} "
        f"({blocking.status}) on {blocking.travel_date:%d %b %Y}. Tickets must stay in "
        "travel-date order; delete the other ticket first.",
    )


def _loan_display(loan: LoanRow | None) -> dict[str, Any]:
    """Public sequential loan identifiers shown in the UI."""
    if loan is None:
        return {
            "loan_id": None,
            "loan_number": None,
            "loan_code": None,
            "loan_status": None,
            "loan_version": None,
            "loan_outstanding": None,
            "loan_repayment_basis": None,
            "loan_emi": None,
        }
    return {
        "loan_id": loan.id,
        "loan_number": loan.loan_number,
        "loan_code": loan.loan_code,
        "loan_status": loan.status,
        "loan_version": loan.version,
        "loan_outstanding": loan.outstanding,
        "loan_repayment_basis": loan_basis(loan),
        "loan_emi": loan.monthly_installment,
    }


def _active_source_loan(session: Session, ticket_id: str) -> LoanRow | None:
    """Return the non-deleted loan linked to a ticket, if any."""
    return session.scalar(
        select(LoanRow).where(
            LoanRow.source_ticket_id == ticket_id,
            LoanRow.deleted_at.is_(None),
        )
    )


def _loan_has_payments(session: Session, loan_id: str) -> bool:
    """True when any non-reversed recovery payment was posted against the loan."""
    count = session.scalar(
        select(func.count())
        .select_from(LoanPaymentRow)
        .where(
            LoanPaymentRow.loan_id == loan_id,
            LoanPaymentRow.deleted_at.is_(None),
        )
    )
    return bool(count)


def _reverse_loan_payments(session: Session, loan_id: str) -> int:
    """Soft-delete active payments (ERPNext-style repayment cancel) and return count."""
    payments = list(
        session.scalars(
            select(LoanPaymentRow).where(
                LoanPaymentRow.loan_id == loan_id,
                LoanPaymentRow.deleted_at.is_(None),
            )
        )
    )
    now = datetime.now(UTC)
    for payment in payments:
        payment.deleted_at = now
        payment.version += 1
    return len(payments)


def _soft_delete_loan(session: Session, loan: LoanRow) -> None:
    """Void a loan without posted payments (revise / cascade delete)."""
    loan.deleted_at = datetime.now(UTC)
    loan.status = "voided"
    loan.version += 1


def _create_loan_from_settlement(
    session: Session,
    *,
    ticket: TicketRow,
    settlement: ExcessSettlementResult,
    policy: Any,
) -> LoanRow | None:
    """Create a recovery loan from an excess settlement (issue / edit / approve)."""
    if (
        not is_loan_settlement(settlement.option)
        or settlement.loan_principal is None
        or settlement.emi is None
        or settlement.tenure_months is None
    ):
        return None
    principal = quantize_money(settlement.loan_principal)
    if principal <= 0:
        return None
    rate = getattr(policy, "loan_interest_rate", Decimal("0")) or Decimal("0")
    return _new_settlement_loan(
        session,
        employee_id=ticket.employee_id,
        ticket_id=ticket.id,
        principal=principal,
        rate=rate,
        settlement=settlement,
        first_due=_first_of_next_month(ticket.travel_date),
    )


def _new_settlement_loan(
    session: Session,
    *,
    employee_id: UUID,
    ticket_id: str,
    principal: Decimal,
    rate: Decimal,
    settlement: ExcessSettlementResult,
    first_due: date,
) -> LoanRow:
    """Persist a ticket recovery loan and its plan, honouring a fixed EMI choice."""
    fixed = settlement.emi if settlement.repayment_basis == REPAYMENT_BASIS_EMI else None
    terms = resolve_loan_terms(
        principal, rate, installments=settlement.tenure_months, fixed_payment=fixed
    )
    loan = LoanRow(
        employee_id=employee_id,
        source_ticket_id=ticket_id,
        principal=principal,
        annual_rate=rate,
        installments=terms.installments,
        monthly_installment=terms.payment,
        repayment_basis=terms.basis,
        outstanding=principal,
        status="active",
        first_due_date=first_due,
    )
    session.add(loan)
    session.flush()
    LoanRepository(session).replace_schedule(
        loan.id,
        build_amortization_schedule(
            principal, rate, terms.installments, first_due, payment=terms.payment
        ),
    )
    return loan


def _ticket_recovery_changed(
    *,
    linked_loan: LoanRow | None,
    settlement: ExcessSettlementResult,
    money_changed: bool,
    handling_same: bool,
) -> bool:
    """Whether an existing linked loan must be voided/revised for this edit."""
    if linked_loan is None:
        return False
    if money_changed or not handling_same:
        return True
    if not is_loan_settlement(settlement.option):
        return True
    if settlement.loan_principal is None or settlement.tenure_months is None:
        return True
    if quantize_money(settlement.loan_principal) != quantize_money(linked_loan.principal):
        return True
    wanted_basis = settlement.repayment_basis or REPAYMENT_BASIS_TENURE
    if wanted_basis != loan_basis(linked_loan):
        return True
    if wanted_basis == REPAYMENT_BASIS_EMI:
        return quantize_money(settlement.emi or Decimal("0")) != quantize_money(
            linked_loan.monthly_installment
        )
    return settlement.tenure_months != linked_loan.installments


def _allocation_saved_message(ticket: TicketRow, loan: LoanRow | None) -> str:
    """Build the Issue success banner text."""
    ticket_label = ticket.ticket_code or "ticket"
    parts = [
        f"Allocation saved. Ticket {ticket_label} created — Waiting for approval.",
    ]
    if loan is not None:
        loan_label = loan.loan_code or "loan"
        parts.append(f"Loan {loan_label} staged (activates with approval).")
    if ticket.excess_handling:
        parts.append(f"Excess option: {ticket.excess_handling}.")
    return " ".join(parts)


def _strip_wa_emoji(text: str) -> str:
    import re

    return re.sub(
        "["
        "\U0001F300-\U0001F9FF"
        "\U00002700-\U000027BF"
        "\U0001F600-\U0001F64F"
        "]+",
        "",
        text or "",
        flags=re.UNICODE,
    ).strip()


# Managers + employee master number (deduped). Cap keeps Evolution fan-out sane.
MAX_WHATSAPP_RECIPIENTS = 5
WA_MULTI_SEND_DELAY_SEC = 1.2

# Dedupe guard (CR: no-duplicate notify) — in-memory TTL fingerprint log so edit
# storms, double-clicks and retry loops never blast the same WhatsApp twice.
# Fingerprint = purpose + external_id + normalized number + body/caption hash.
WA_DEDUPE_TTL_SEC = 600.0
_WA_DEDUPE_LOCK = threading.Lock()
_WA_SEND_LOG: dict[str, float] = {}


def _wa_dedupe_fingerprint(
    *, purpose: str, external_id: str, number: str, text: str, caption: str, filename: str
) -> str:
    body_hash = hashlib.sha256(f"{text}\n{caption}\n{filename}".encode("utf-8")).hexdigest()[:16]
    raw = f"{purpose}|{external_id}|{number}|{body_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _wa_dedupe_check(fingerprint: str, *, now: float | None = None) -> bool:
    """True when this fingerprint was already sent within the TTL window."""
    ts = time.time() if now is None else now
    with _WA_DEDUPE_LOCK:
        # Opportunistic sweep so the map stays small.
        for key, stamp in list(_WA_SEND_LOG.items()):
            if ts - stamp > WA_DEDUPE_TTL_SEC:
                _WA_SEND_LOG.pop(key, None)
        seen = _WA_SEND_LOG.get(fingerprint)
        return seen is not None and ts - seen <= WA_DEDUPE_TTL_SEC


def _wa_dedupe_mark(fingerprint: str, *, now: float | None = None) -> None:
    with _WA_DEDUPE_LOCK:
        _WA_SEND_LOG[fingerprint] = time.time() if now is None else now


def _reset_wa_dedupe_log() -> None:
    """Test hook: clear the dedupe window."""
    with _WA_DEDUPE_LOCK:
        _WA_SEND_LOG.clear()


def _normalize_wa_digits(value: object) -> str:
    """Return E.164-ish digits (8–15) or empty when invalid."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) < 8 or len(digits) > 15:
        return ""
    return digits


def _parse_whatsapp_recipients(
    *sources: str | Sequence[str] | None,
    max_recipients: int = MAX_WHATSAPP_RECIPIENTS,
) -> list[str]:
    """Parse, validate, and dedupe WhatsApp numbers from strings and/or lists."""
    import re

    found: list[str] = []
    seen: set[str] = set()
    for source in sources:
        if source is None:
            continue
        if isinstance(source, str):
            candidates: list[object] = re.split(r"[,;\n\r\t|/]+", source)
        else:
            candidates = list(source)
        for raw in candidates:
            digits = _normalize_wa_digits(raw)
            if not digits or digits in seen:
                continue
            seen.add(digits)
            found.append(digits)
            if len(found) >= max_recipients:
                return found
    return found


def _resolve_reporting_officer_row(
    session: Session | None, employee: EmployeeRow | None
) -> EmployeeRow | None:
    """Resolve the Reporting-to employee master row (UUID or code)."""
    if session is None or employee is None or not getattr(employee, "reporting_officer_id", None):
        return None
    officer_key = str(employee.reporting_officer_id).strip()
    if not officer_key:
        return None
    officer = None
    try:
        officer = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == UUID(officer_key),
                EmployeeRow.deleted_at.is_(None),
            )
        )
    except (ValueError, TypeError):
        officer = None
    if officer is None:
        officer = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.code == officer_key,
                EmployeeRow.deleted_at.is_(None),
            )
        )
    return officer


def _resolve_allocation_wa_recipients(
    *,
    manager_sources: Sequence[str | Sequence[str] | None],
    employee: EmployeeRow | None,
    session: Session | None = None,
    include_employee: bool | None = None,
) -> dict[str, Any]:
    """Resolve WhatsApp fan-out from Employee Master + Settings lists.

    Source-of-truth matrix (IQ200 / true mode):
    - **Reporting manager** → Employee Master ``Reporting to`` row + that
      manager's ``whatsapp_mobile`` (always; never Settings).
    - **Traveller** → employee master ``whatsapp_mobile`` only (policy gate).
    - **HR / MD** → Settings ``whatsapp_hr_recipients`` / ``whatsapp_md_recipients``
      (legacy TT HR + ``whatsapp_default_recipients`` remain fallbacks via
      ``load_wa_distribution``).
    - **Settings manager list** → optional org-wide extras (not the Reporting
      manager role).
    - Free-typed ``manager_whatsapp`` → one-off extras only.

    Fan-out order: reporting officer (master) → Settings managers → HR → MD →
    employee master → typed one-offs.
    """
    from airfare_management.application.allocation_whatsapp import (
        load_allocation_wa_policy,
        load_wa_distribution,
    )

    policy = load_allocation_wa_policy(session)
    include = policy.include_employee if include_employee is None else bool(include_employee)
    typed = _parse_whatsapp_recipients(*manager_sources)
    distribution = load_wa_distribution(
        session, company_id=getattr(employee, "company_id", None) if employee else None
    )
    settings_managers = list(distribution.managers)
    hr_nums = list(distribution.hr)
    md_nums = list(distribution.md)
    officer = _resolve_reporting_officer_row(session, employee)
    officer_nums = _parse_whatsapp_recipients(
        getattr(officer, "whatsapp_mobile", "") or "" if officer is not None else ""
    )
    employee_nums: list[str] = []
    if include and employee is not None:
        employee_nums = _parse_whatsapp_recipients(getattr(employee, "whatsapp_mobile", "") or "")
    uncapped = _parse_whatsapp_recipients(
        officer_nums,
        settings_managers,
        hr_nums,
        md_nums,
        employee_nums,
        typed,
        max_recipients=64,
    )
    recipients = uncapped[:MAX_WHATSAPP_RECIPIENTS]
    capped = len(uncapped) > MAX_WHATSAPP_RECIPIENTS
    return {
        "recipients": recipients,
        "recipients_total": len(uncapped),
        "recipients_capped": capped,
        "recipients_cap_warning": (
            f"Only the first {MAX_WHATSAPP_RECIPIENTS} WhatsApp numbers will be messaged "
            f"({len(uncapped)} resolved)."
            if capped
            else None
        ),
        "managers": officer_nums,  # Reporting manager role = master officer WA
        "settings_managers": settings_managers,
        "typed_managers": typed,
        "hr": hr_nums,
        "md": md_nums,
        "distribution_source": dict(distribution.source or {}),
        "reporting_officer": officer_nums,
        "reporting_officer_fallback": False,
        "reporting_officer_code": getattr(officer, "code", None) if officer else None,
        "reporting_officer_name": getattr(officer, "full_name", None) if officer else None,
        "employee": employee_nums,
        "include_employee": include,
        "employee_on_file": bool(employee_nums),
        "max_recipients": MAX_WHATSAPP_RECIPIENTS,
    }


def _trip_type_label(trip_type: str | None, notes: str | None = None) -> str:
    key = (trip_type or "ROUND_TRIP").strip().upper()
    if key == "ONE_WAY":
        blob = (notes or "").lower()
        if "return back ticket" in blob:
            return "One way — return back ticket"
        if "return booked later" in blob:
            return "One way — return booked later"
        if "final" in blob and "no return" in blob:
            return "One way only — final / no return"
        return "One way"
    return "Round trip (going and return)"


def _reporting_officer_name(session: Session, employee: EmployeeRow | None) -> str:
    """Resolve reporting officer display name from employee FK or code."""
    if employee is None or not employee.reporting_officer_id:
        return ""
    officer_key = str(employee.reporting_officer_id)
    officer = None
    try:
        officer = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == UUID(officer_key),
                EmployeeRow.deleted_at.is_(None),
            )
        )
    except (ValueError, TypeError):
        officer = None
    if officer is None:
        officer = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.code == officer_key,
                EmployeeRow.deleted_at.is_(None),
            )
        )
    if officer is not None:
        return officer.full_name
    return officer_key


def _company_for_allocation_print(
    session: Session, employee: EmployeeRow | None
) -> CompanyRow | None:
    """Company for print letterhead: employee company, else first active company."""
    company: CompanyRow | None = None
    if employee is not None:
        company = session.scalar(select(CompanyRow).where(CompanyRow.id == employee.company_id))
    if company is None:
        company = session.scalar(
            select(CompanyRow)
            .where(CompanyRow.deleted_at.is_(None), CompanyRow.active == true())
            .order_by(CompanyRow.code)
        )
    return company


def _build_ticket_allocation_print_data(
    session: Session,
    ticket: TicketRow,
    employee: EmployeeRow | None,
    linked_loan: LoanRow | None,
    *,
    prepared_by: str = "",
) -> tuple[str | None, dict[str, Any]]:
    """Build (company_id, data) for render_allocation_print_pdf from a saved ticket.

    Shared by Download A4 PDF (ticket_id) and Issue → WhatsApp PDF attach.
    """
    company = _company_for_allocation_print(session, employee)
    company_id = company.id if company is not None else None
    as_of = ticket.as_of_date or ticket.travel_date
    data: dict[str, Any] = {
        "as_of_date": as_of.isoformat() if as_of else None,
        "origin_code": (ticket.origin_code or "").upper(),
        "destination_code": (ticket.destination_code or "").upper(),
        "notes": ticket.notes or "",
        "ticket_code": ticket.ticket_code,
        "status": (ticket.status or "APPROVED").upper(),
        "reporting_officer": _reporting_officer_name(session, employee),
        "prepared_by": prepared_by,
        "ticket_id": ticket.id,
        **_ticket_display(ticket),
        **_loan_display(linked_loan),
        "travel_date": ticket.travel_date.isoformat(),
        "leave_start_date": (
            ticket.leave_start_date.isoformat() if ticket.leave_start_date else None
        ),
        "leave_end_date": (
            ticket.leave_end_date.isoformat() if ticket.leave_end_date else None
        ),
        "ticket_cost": _decimal_text(ticket.ticket_cost),
        "requested_ticket_amount": _decimal_text(ticket.ticket_cost),
        "entitlement_amount": _decimal_text(ticket.entitlement),
        "final_entitlement_amount": _decimal_text(ticket.entitlement),
        "airfare_entitlement_amount": _decimal_text(ticket.entitlement),
        "company_paid": _decimal_text(ticket.company_paid),
        "company_payout": _decimal_text(ticket.company_payout or ticket.company_paid),
        "employee_payable": _decimal_text(ticket.employee_payable),
        "excess_cost": _decimal_text(ticket.excess_cost),
        "excess_option": ticket.excess_handling,
        "excess_handling": ticket.excess_handling,
        "rate_source": ticket.rate_source,
        "daily_rate": _decimal_text(ticket.daily_rate) if ticket.daily_rate is not None else None,
        "per_day_rate": _decimal_text(ticket.daily_rate) if ticket.daily_rate is not None else None,
        "airfare_rate": _decimal_text(ticket.airfare_rate) if ticket.airfare_rate is not None else None,
        "maximum_payout": _decimal_text(ticket.airfare_rate) if ticket.airfare_rate is not None else None,
        "tenure_months": ticket.tenure_months,
        "scenario": ticket.scenario,
    }
    if employee is not None:
        data.update(
            {
                "employee_code": employee.code,
                "employee_name": employee.full_name,
                "arabic_name": getattr(employee, "arabic_name", None) or "",
                "nationality": employee.nationality,
                "department": employee.department,
                "designation": employee.designation,
                "pay_group": employee.pay_group,
                "branch": employee.branch,
                "join_date": employee.join_date.isoformat() if employee.join_date else None,
            }
        )
    return company_id, data



def _content_addressed_blob_rel(digest: str) -> str:
    """Shared on-disk blob path (sha256) ? may be reused by many attachment rows."""
    return f"{digest[:2]}/{digest}"


def _unique_attachment_storage_key(digest: str) -> str:
    """DB storage_key must be UNIQUE even when two uploads share identical bytes."""
    return f"{digest[:2]}/{digest}-{new_id()}"


def _write_attachment_blob(attachment_root: Path, digest: str, content: bytes) -> str:
    """Write shared sha256 blob + unique key path; return unique DB storage_key.

    Unique keys satisfy the attachments.storage_key UNIQUE constraint when two
    uploads share identical bytes. Both paths must exist so resolve never misses
    a row that only stores the unique key.
    """
    unique_rel = _unique_attachment_storage_key(digest)
    shared_rel = _content_addressed_blob_rel(digest)
    for rel in (shared_rel, unique_rel):
        destination = attachment_root / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            destination.write_bytes(content)
    return unique_rel


def _resolve_attachment_disk_bytes(row: AttachmentRow, attachment_root: Path) -> bytes | None:
    """Resolve bytes from storage_key, unique-key sibling, or legacy/shared sha256 path."""
    candidates: list[Path] = []
    key = (row.storage_key or "").strip()
    if key:
        candidates.append(attachment_root / key)
        # Unique keys look like ab/<64hex>-<uuid> — also try ab/<64hex>.
        name = Path(key).name
        if len(name) > 65 and name[64] == "-":
            candidates.append(attachment_root / Path(key).parent / name[:64])
    digest = (row.sha256 or "").strip()
    if len(digest) >= 4:
        candidates.append(attachment_root / _content_addressed_blob_rel(digest))
    seen: set[str] = set()
    for path in candidates:
        marker = str(path).casefold()
        if marker in seen:
            continue
        seen.add(marker)
        if path.is_file():
            return path.read_bytes()
    return None


def _attachment_payload_bytes(row: AttachmentRow, attachment_root: Path) -> bytes | None:
    """MSSQL content first, then on-disk blob (shared or unique key)."""
    if row.content:
        return bytes(row.content)
    return _resolve_attachment_disk_bytes(row, attachment_root)


def _supersede_active_attachments(
    session: Session,
    *,
    entity_id: str,
    entity_type: str,
    keep_id: str | None = None,
) -> int:
    """Soft-delete every active attachment of this type except ``keep_id`` (if any)."""
    now = datetime.now(UTC)
    superseded = 0
    for prior in session.scalars(
        select(AttachmentRow).where(
            AttachmentRow.entity_id == str(entity_id),
            AttachmentRow.entity_type == entity_type[:50],
            AttachmentRow.deleted_at.is_(None),
        )
    ):
        if keep_id is not None and str(prior.id) == str(keep_id):
            continue
        prior.deleted_at = now
        prior.version = int(prior.version or 1) + 1
        superseded += 1
    return superseded


def _active_attachment_by_hash(
    session: Session,
    *,
    entity_id: str,
    entity_type: str,
    digest: str,
) -> AttachmentRow | None:
    """Return the active row for this ticket/type/hash, if any."""
    return session.scalar(
        select(AttachmentRow)
        .where(
            AttachmentRow.entity_id == str(entity_id),
            AttachmentRow.entity_type == entity_type[:50],
            AttachmentRow.sha256 == digest,
            AttachmentRow.deleted_at.is_(None),
        )
        .order_by(AttachmentRow.created_at.desc(), AttachmentRow.id.desc())
        .limit(1)
    )


def _persist_ticket_pdf_attachment(
    session: Session,
    attachment_root: Path,
    *,
    ticket_id: str,
    content: bytes,
    filename: str,
    created_by: str | None = None,
) -> AttachmentRow:
    """Store A4 allocation PDF — one active ``ticket`` row per ticket (replace, not stack).

    Edit / Save & WhatsApp used to append a new A4 every send. Same bytes → keep the
    existing row; different bytes → soft-delete priors then insert one.
    """
    digest = hashlib.sha256(content).hexdigest()
    existing = _active_attachment_by_hash(
        session,
        entity_id=str(ticket_id),
        entity_type="ticket",
        digest=digest,
    )
    if existing is not None:
        # Collapse any historical duplicates of type=ticket, keep this hash.
        _supersede_active_attachments(
            session,
            entity_id=str(ticket_id),
            entity_type="ticket",
            keep_id=str(existing.id),
        )
        return existing

    storage_key = _write_attachment_blob(attachment_root, digest, content)
    _supersede_active_attachments(
        session, entity_id=str(ticket_id), entity_type="ticket"
    )
    item = AttachmentRow(
        entity_type="ticket",
        entity_id=str(ticket_id),
        original_name=filename[:255],
        content_type="application/pdf",
        size_bytes=len(content),
        sha256=digest,
        storage_key=storage_key,
        content=content,
        scan_status="pending",
        created_by=created_by,
    )
    session.add(item)
    session.flush()
    return item


def _render_and_persist_issue_pdf(
    session: Session,
    *,
    attachment_root: Path,
    ticket: TicketRow,
    employee: EmployeeRow | None,
    linked_loan: LoanRow | None,
    prepared_by: str,
) -> dict[str, Any]:
    """Render print-format PDF, gate for WA, persist on ticket. Never raises for issue path."""
    from airfare_management.whatsapp.gates import AttachmentGateError, validate_attachment_bytes

    settings = get_settings()
    code = (employee.code if employee is not None else None) or "allocation"
    voucher = ticket.ticket_code or str(ticket.id)[:8]
    filename = f"airfare-allocation-{code}-{voucher}.pdf"
    try:
        company_id, data = _build_ticket_allocation_print_data(
            session, ticket, employee, linked_loan, prepared_by=prepared_by
        )
        if not company_id:
            return {
                "pdf_attached": False,
                "pdf_error": "No company found for allocation print PDF.",
                "pdf_bytes": 0,
            }
        branding_root = attachment_root / "branding"
        pdf = render_allocation_print_pdf(
            session,
            branding_root=branding_root,
            company_id=company_id,
            data=data,
            prepared_by=prepared_by,
        )
        gate = validate_attachment_bytes(
            pdf,
            declared_mime="application/pdf",
            filename=filename,
            max_bytes=settings.whatsapp_max_attachment_bytes,
            require_clamav=bool(getattr(settings, "whatsapp_require_clamav", False)),
        )
        row = _persist_ticket_pdf_attachment(
            session,
            attachment_root,
            ticket_id=ticket.id,
            content=pdf,
            filename=filename,
            created_by=prepared_by or None,
        )
        return {
            "pdf_attached": False,  # set True after Evolution send_media
            "attachment_id": row.id,
            "pdf_bytes": gate.size,
            "pdf_filename": filename,
            "pdf_b64": base64.b64encode(pdf).decode("ascii"),
            "pdf_error": None,
        }
    except AttachmentGateError as exc:
        return {
            "pdf_attached": False,
            "pdf_bytes": 0,
            "pdf_error": f"PDF blocked ({exc.code}): {exc}",
        }
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("airfare.allocation").exception("issue_pdf_render_failed")
        return {
            "pdf_attached": False,
            "pdf_bytes": 0,
            "pdf_error": f"PDF render failed: {str(exc)[:200]}",
        }



def _load_ticket_whatsapp_docs(
    session: Session,
    attachment_root: Path,
    ticket_id: str,
) -> list[dict[str, Any]]:
    """Load Ticket document + Leave settlement bytes for WhatsApp fan-out."""
    docs: list[dict[str, Any]] = []
    for row in _latest_mergeable_attachments(session, str(ticket_id)):
        payload = _attachment_payload_bytes(row, attachment_root)
        if not payload:
            continue
        mime = sniff_content_type(payload, row.content_type)
        if mime not in {"application/pdf", "image/jpeg", "image/png"}:
            mime = "application/pdf" if str(row.original_name).lower().endswith(".pdf") else mime
        mediatype = "document" if mime == "application/pdf" else "image"
        docs.append(
            {
                "kind": row.entity_type,
                "label": MERGED_DOCUMENT_LABELS.get(row.entity_type, row.entity_type),
                "filename": row.original_name or f"{row.entity_type}.bin",
                "mimetype": mime,
                "mediatype": mediatype,
                "bytes": payload,
                "attachment_id": row.id,
            }
        )
    return docs


def _allocation_wa_pack_filename(
    *,
    code: str,
    include_slip: bool,
    include_ticket_doc: bool,
    include_leave_doc: bool,
    include_merged: bool = False,
    parts: Sequence[Any] | None = None,
) -> str:
    """WhatsApp attachment filename from pack ticks.

    Explicit Merged → Merged-{code}.pdf.
    One selected type → that type name (A4-Allocation / Ticket-Document / Leave-Settlement).
    Two or more → All-Documents-{code}.pdf
    """
    del parts  # reserved for future original-name preference
    safe_code = (code or "allocation").replace("/", "-").replace("\\", "-")[:64]
    if include_merged:
        return f"Merged-{safe_code}.pdf"
    selected = sum(1 for flag in (include_slip, include_ticket_doc, include_leave_doc) if flag)
    if selected >= 2:
        return f"All-Documents-{safe_code}.pdf"
    if include_slip:
        return f"A4-Allocation-{safe_code}.pdf"
    if include_ticket_doc:
        return f"Ticket-Document-{safe_code}.pdf"
    if include_leave_doc:
        return f"Leave-Settlement-{safe_code}.pdf"
    return f"All-Documents-{safe_code}.pdf"


def _build_allocation_merged_whatsapp_doc(
    session: Session,
    attachment_root: Path,
    ticket_id: str,
    *,
    slip: bytes,
    code: str,
    include_slip: bool = True,
    include_ticket_doc: bool = True,
    include_leave_doc: bool = True,
    include_merged: bool = False,
) -> dict[str, Any] | None:
    """One PDF (selected slip / ticket / leave) for WhatsApp — same pack as documents.pdf viewer."""
    if include_slip and not slip:
        return None
    parts, _missing = _allocation_merge_parts(
        session,
        attachment_root,
        str(ticket_id),
        slip=slip if include_slip else b"",
        code=code or "allocation",
        include_slip=include_slip,
        include_ticket_doc=include_ticket_doc,
        include_leave_doc=include_leave_doc,
    )
    usable = [p for p in parts if p.data]
    if not usable:
        return None
    if (
        len(usable) == 1
        and include_slip
        and usable[0].label == "Allocation slip"
        and not include_merged
    ):
        # Single slip — caller already has slip bytes; skip merge overhead.
        return None
    merged = merge_documents(usable)
    filename = _allocation_wa_pack_filename(
        code=code or "allocation",
        include_slip=include_slip,
        include_ticket_doc=include_ticket_doc,
        include_leave_doc=include_leave_doc,
        include_merged=include_merged,
        parts=usable,
    )
    return {
        "kind": "merged_documents",
        "label": "All documents (merged)" if include_merged else "Selected documents (merged)",
        "filename": filename,
        "mimetype": "application/pdf",
        "mediatype": "document",
        "bytes": merged.pdf,
        "attachment_id": None,
        "merged_count": len(usable) - len(merged.skipped),
        "skipped": list(merged.skipped),
    }


def _fanout_whatsapp_pdf(
    *,
    recipients: Sequence[str],
    text: str,
    caption: str,
    pdf_bytes: bytes | None,
    filename: str,
    external_id: str,
    purpose: str,
    event_detail: dict[str, Any] | None = None,
    pdf_meta: dict[str, Any] | None = None,
    extra_docs: Sequence[Mapping[str, Any]] | None = None,
    media_items: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve Evolution session and fan-out text + PDF + Ticket/Leave docs.

    WhatsApp carries one file per message, so the A4 PDF and every extra document
    (``extra_docs`` / ``media_items``) are sent as separate sendMedia calls. Media is
    attempted even when the text message fails.
    """
    settings = get_settings()
    numbers = [n for n in recipients if n]
    extras = [d for d in [*(extra_docs or []), *(media_items or [])] if d.get("bytes")]
    planned = (["a4_pdf"] if pdf_bytes else []) + [
        str(d.get("kind") or d.get("filename") or "doc") for d in extras
    ]
    meta = {
        "pdf_attached": False,
        "pdf_bytes": len(pdf_bytes) if pdf_bytes else 0,
        "attachment_id": None,
        "pdf_error": None,
        "attachments_planned": planned,
        "attachments_sent": [],
        "attachments_count": 0,
        **(pdf_meta or {}),
    }
    if pdf_meta and pdf_meta.get("attachments_planned") is not None:
        meta["attachments_planned"] = list(pdf_meta.get("attachments_planned") or [])
    detail_base = dict(event_detail or {})

    def _with_meta(result: dict[str, Any]) -> dict[str, Any]:
        out = {**result}
        out.setdefault("pdf_attached", meta.get("pdf_attached", False))
        out.setdefault("pdf_bytes", meta.get("pdf_bytes", 0))
        out.setdefault("attachment_id", meta.get("attachment_id"))
        out.setdefault("attachments_planned", meta.get("attachments_planned", []))
        out.setdefault("attachments_sent", meta.get("attachments_sent", []))
        out.setdefault("attachments_count", meta.get("attachments_count", 0))
        out.setdefault("recipients", numbers)
        out.setdefault("to", numbers[0] if numbers else None)
        if meta.get("pdf_error") and not out.get("pdf_error"):
            out["pdf_error"] = meta["pdf_error"]
        # Surface I — always return distinguishable outbound_status.
        classified = with_outbound_status(out)
        LOGGER.info(
            "whatsapp_outbound_classified",
            extra={
                "outbound_status": classified.get("outbound_status"),
                "purpose": purpose,
                "sent": bool(classified.get("sent")),
                "skipped": classified.get("skipped"),
                "queued": bool(classified.get("queued")),
            },
        )
        return classified

    if not settings.evolution_enabled or not settings.evolution_api_key:
        return _with_meta({"sent": False, "skipped": "evolution_disabled"})
    if not numbers:
        return _with_meta({"sent": False, "skipped": "no_number"})

    clean_text = _strip_wa_emoji(text)
    clean_caption = _strip_wa_emoji(caption)

    # Dedupe guard: same ticket/event + same number + same body within the TTL
    # window is a duplicate (edit storm, double-click, retry loop) — skip it.
    fingerprints = {
        digits: _wa_dedupe_fingerprint(
            purpose=purpose,
            external_id=external_id,
            number=digits,
            text=clean_text,
            caption=clean_caption,
            filename=filename,
        )
        for digits in numbers
    }
    deduped = [d for d in numbers if _wa_dedupe_check(fingerprints[d])]
    if deduped:
        LOGGER.info(
            "whatsapp_dedupe_skip",
            extra={"purpose": purpose, "external_id": external_id, "deduped": deduped},
        )
    numbers = [d for d in numbers if d not in deduped]
    if not numbers:
        return _with_meta(
            {"sent": False, "skipped": "deduped", "deduped": deduped, "recipients": deduped}
        )

    pdf_b64 = base64.b64encode(pdf_bytes).decode("ascii") if pdf_bytes else None
    preferred = (settings.whatsapp_default_instance or "").strip()

    try:
        from airfare_management.whatsapp import events as wa_events
        from airfare_management.whatsapp.client import EvolutionClient, EvolutionError

        client = EvolutionClient(settings.evolution_base_url, settings.evolution_api_key)
        instance, state = client.resolve_open_instance(preferred)
        if not instance:
            return _with_meta(
                {
                    "sent": False,
                    "queued": False,
                    "skipped": "no_instance",
                    "error": "No Evolution WhatsApp instance found. Create one in Settings.",
                }
            )

        if state != "open":
            try:
                client.connect(instance)
                _, state = client.resolve_open_instance(instance)
            except EvolutionError:
                pass

        if state != "open":
            alt, alt_state = client.resolve_open_instance(None)
            if alt and alt_state == "open":
                instance, state = alt, alt_state

        if state != "open":
            queued_ids: list[str] = []
            # Media rows hold references (attachment id / file name), not file bytes:
            # the outbox is an in-memory deque and the PDFs are already persisted.
            queued_media: list[dict[str, Any]] = []
            if pdf_bytes and not meta.get("pdf_error"):
                queued_media.append(
                    {
                        "kind": "a4_pdf",
                        "file_name": filename,
                        "attachment_id": meta.get("attachment_id"),
                        "mimetype": "application/pdf",
                    }
                )
            for doc in extras:
                queued_media.append(
                    {
                        "kind": str(doc.get("kind") or doc.get("filename") or "doc"),
                        "file_name": str(doc.get("filename") or "document.pdf"),
                        "attachment_id": doc.get("attachment_id"),
                        "mimetype": str(doc.get("mimetype") or "application/pdf"),
                    }
                )
            reason = f"session_{state or 'offline'}"
            for digits in numbers:
                queued = wa_events.enqueue_outbox(
                    instance=instance,
                    kind="text",
                    payload={"number": digits, "text": clean_text, "external_id": external_id},
                    reason=reason,
                )
                queued_ids.append(str(queued.get("id") or ""))
                # Mark now: a queued copy will deliver on drain — a retry must not double it.
                _wa_dedupe_mark(fingerprints[digits])
                for item in queued_media:
                    queued = wa_events.enqueue_outbox(
                        instance=instance,
                        kind="media",
                        payload={"number": digits, "external_id": external_id, **item},
                        reason=reason,
                    )
                    queued_ids.append(str(queued.get("id") or ""))
            return _with_meta(
                {
                    "sent": False,
                    "queued": True,
                    "instance": instance,
                    "state": state,
                    "to": numbers[0],
                    "recipients": list(numbers),
                    "deduped": deduped,
                    "outbox_ids": queued_ids,
                    "results": [{"to": d, "sent": False, "queued": True} for d in numbers],
                    "error": (
                        f"WhatsApp session '{instance}' is {state or 'offline'}. "
                        "Open Settings → WhatsApp, scan QR until Connected, then retry or drain outbox."
                    ),
                }
            )

        results: list[dict[str, Any]] = []
        pdf_ok_any = False
        sent_any = False
        sent_kinds: list[str] = []
        attachments_count = 0
        last_error: str | None = None
        for idx, digits in enumerate(numbers):
            if idx > 0:
                time.sleep(WA_MULTI_SEND_DELAY_SEC)
            row: dict[str, Any] = {"to": digits, "sent": False, "pdf_attached": False}
            try:
                client.send_text(instance, digits, clean_text)
                sent_any = True
                row["sent"] = True
                _wa_dedupe_mark(fingerprints[digits])
                wa_events.set_instance_meta(instance, state="open")
                wa_events.push_event(
                    event_type="SEND_TEXT",
                    instance=instance,
                    summary=f"{purpose} → {digits}",
                    detail={**detail_base, "purpose": purpose},
                )
            except Exception as send_exc:  # noqa: BLE001
                row["error"] = str(send_exc)[:200]
                last_error = str(send_exc)[:240]
                try:
                    queued = wa_events.enqueue_outbox(
                        instance=instance,
                        kind="text",
                        payload={"number": digits, "text": clean_text, "external_id": external_id},
                        reason="send_failed",
                    )
                    row["queued"] = True
                    row["outbox_id"] = queued.get("id")
                    # Queued copy will deliver on drain — block an immediate duplicate retry.
                    _wa_dedupe_mark(fingerprints[digits])
                except Exception:  # noqa: BLE001
                    pass
            if pdf_b64 and not meta.get("pdf_error"):
                try:
                    client.send_media(
                        instance,
                        number=digits,
                        mediatype="document",
                        mimetype="application/pdf",
                        media=pdf_b64,
                        file_name=filename,
                        caption=clean_caption,
                    )
                    row["pdf_attached"] = True
                    pdf_ok_any = True
                    attachments_count += 1
                    if "a4_pdf" not in sent_kinds:
                        sent_kinds.append("a4_pdf")
                    wa_events.push_event(
                        event_type="SEND_MEDIA",
                        instance=instance,
                        summary=f"{purpose} PDF → {digits}",
                        detail={
                            **detail_base,
                            "attachment_id": meta.get("attachment_id"),
                            "file": filename,
                            "pdf_bytes": meta.get("pdf_bytes"),
                        },
                    )
                except Exception as media_exc:  # noqa: BLE001
                    row["pdf_error"] = str(media_exc)[:200]
                    last_error = f"PDF WhatsApp send failed: {str(media_exc)[:200]}"
                    wa_events.push_event(
                        event_type="SEND_MEDIA_FAILED",
                        instance=instance,
                        summary=f"{purpose} PDF failed → {digits}",
                        detail={**detail_base, "error": str(media_exc)[:200]},
                    )
            for doc in extras:
                try:
                    time.sleep(0.35)
                    doc_bytes = doc["bytes"]
                    doc_b64 = base64.b64encode(doc_bytes).decode("ascii")
                    doc_name = str(doc.get("filename") or "document.pdf")
                    doc_mime = str(doc.get("mimetype") or "application/pdf")
                    doc_media = str(doc.get("mediatype") or "document")
                    doc_kind = str(doc.get("kind") or doc_name)
                    doc_caption = doc.get("caption") or (
                        f"ATLAS {doc.get('label') or doc_kind} — {external_id}"
                    )
                    client.send_media(
                        instance,
                        number=digits,
                        mediatype=doc_media,
                        mimetype=doc_mime,
                        media=doc_b64,
                        file_name=doc_name,
                        caption=_strip_wa_emoji(str(doc_caption)),
                    )
                    attachments_count += 1
                    row.setdefault("docs_sent", []).append(doc_kind)
                    if doc_kind not in sent_kinds:
                        sent_kinds.append(doc_kind)
                    wa_events.push_event(
                        event_type="SEND_MEDIA",
                        instance=instance,
                        summary=f"{purpose} {doc_kind} → {digits}",
                        detail={
                            **detail_base,
                            "attachment_id": doc.get("attachment_id"),
                            "file": doc_name,
                            "kind": doc_kind,
                        },
                    )
                except Exception as doc_exc:  # noqa: BLE001
                    row.setdefault("doc_errors", []).append(
                        f"{doc.get('kind')}: {str(doc_exc)[:160]}"
                    )
                    last_error = f"Doc WhatsApp send failed: {str(doc_exc)[:200]}"
            results.append(row)

        meta["pdf_attached"] = pdf_ok_any
        meta["attachments_sent"] = sent_kinds
        meta["attachments_count"] = attachments_count
        if last_error and not pdf_ok_any and meta.get("pdf_error") is None:
            meta["pdf_error"] = last_error

        wa_events.drain_outbox(instance)
        # Documents that reached the manager count as delivered even if the text
        # failed; reporting "failed" there invites a resend and duplicate PDFs.
        delivered = sent_any or attachments_count > 0
        return _with_meta(
            {
                "sent": delivered,
                "text_sent": sent_any,
                "instance": instance,
                "state": "open",
                "to": numbers[0],
                "recipients": list(numbers),
                "deduped": deduped,
                "results": results,
                "raw_ok": delivered,
                "pdf_attached": pdf_ok_any,
                "attachments_sent": sent_kinds,
                "attachments_count": attachments_count,
                "warning": last_error if delivered else None,
                "error": None if delivered else (last_error or "WhatsApp send failed"),
            }
        )
    except Exception as exc:  # noqa: BLE001
        try:
            from airfare_management.whatsapp import events as wa_events

            queued_ids = []
            for digits in numbers:
                queued = wa_events.enqueue_outbox(
                    instance=preferred or "unknown",
                    kind="text",
                    payload={"number": digits, "text": clean_text, "external_id": external_id},
                    reason="send_failed",
                )
                queued_ids.append(queued.get("id"))
                _wa_dedupe_mark(fingerprints[digits])
            return _with_meta(
                {
                    "sent": False,
                    "queued": True,
                    "instance": preferred or None,
                    "to": numbers[0],
                    "recipients": list(numbers),
                    "deduped": deduped,
                    "error": str(exc)[:240],
                    "outbox_ids": queued_ids,
                }
            )
        except Exception:  # noqa: BLE001
            return _with_meta(
                {
                    "sent": False,
                    "error": str(exc)[:240],
                    "instance": preferred or None,
                    "to": numbers[0] if numbers else None,
                    "recipients": list(numbers),
                }
            )


def _notify_allocation_whatsapp(
    *,
    manager_wa: str | Sequence[str],
    approval_ref: str,
    ticket: TicketRow,
    employee: EmployeeRow | None,
    session: Session | None = None,
    attachment_root: Path | None = None,
    linked_loan: LoanRow | None = None,
    prepared_by: str = "",
    purpose: Literal["issue", "update"] = "issue",
    trip_type: str | None = None,
    include_slip: bool = True,
    include_ticket_doc: bool = True,
    include_leave_doc: bool = True,
    include_merged: bool = False,
) -> dict[str, Any]:
    """Send approval text + **exactly one** PDF via Evolution (never slip + merge).

    Research: Meta DOCUMENT templates and Evolution sendMedia are one-file-per-message.
    Default policy ``single_pack`` puts selected slip + ticket + leave into that one PDF.
    """
    from airfare_management.application.allocation_whatsapp import (
        build_allocation_wa_caption,
        build_allocation_wa_text,
        load_allocation_wa_policy,
    )

    recipients = _parse_whatsapp_recipients(manager_wa)
    policy = load_allocation_wa_policy(session)

    # Explicit Merged option → include every available part under Merged-{code}.pdf.
    if include_merged:
        include_slip = True
        include_ticket_doc = True
        include_leave_doc = True

    pdf_meta: dict[str, Any] = {
        "pdf_attached": False,
        "pdf_bytes": 0,
        "attachment_id": None,
        "pdf_error": None,
    }
    slip_bytes: bytes | None = None
    ticket_code = str(ticket.ticket_code or ticket.id)
    pack_code = ticket_code[:64]
    pdf_filename = _allocation_wa_pack_filename(
        code=pack_code,
        include_slip=include_slip,
        include_ticket_doc=include_ticket_doc,
        include_leave_doc=include_leave_doc,
        include_merged=include_merged,
    )
    if include_slip and session is not None and attachment_root is not None:
        rendered = _render_and_persist_issue_pdf(
            session,
            attachment_root=attachment_root,
            ticket=ticket,
            employee=employee,
            linked_loan=linked_loan,
            prepared_by=prepared_by,
        )
        pdf_meta.update(
            {
                "pdf_attached": False,
                "pdf_bytes": rendered.get("pdf_bytes") or 0,
                "attachment_id": rendered.get("attachment_id"),
                "pdf_error": rendered.get("pdf_error"),
                "pdf_filename": rendered.get("pdf_filename"),
            }
        )
        # Single A4 only → prefer generated allocation name; multi/other uses pack naming.
        if (
            include_slip
            and not include_ticket_doc
            and not include_leave_doc
            and not include_merged
        ):
            pdf_filename = rendered.get("pdf_filename") or pdf_filename
        b64 = rendered.get("pdf_b64")
        if b64 and not rendered.get("pdf_error"):
            try:
                slip_bytes = base64.b64decode(b64)
            except Exception:  # noqa: BLE001
                pdf_meta["pdf_error"] = "Invalid PDF encoding after render."

    emp_label = ""
    if employee is not None:
        emp_label = f"{employee.code} — {employee.full_name}"

    # Resolve THE single attachment — never pass both slip and extra_docs.
    send_bytes = slip_bytes if include_slip else None
    send_name = pdf_filename
    pack_attached = False
    if (
        policy.attachment_mode == "single_pack"
        and session is not None
        and attachment_root is not None
        and (include_slip or include_ticket_doc or include_leave_doc)
    ):
        merged_doc = _build_allocation_merged_whatsapp_doc(
            session,
            attachment_root,
            str(ticket.id),
            slip=slip_bytes or b"",
            code=pack_code,
            include_slip=include_slip,
            include_ticket_doc=include_ticket_doc,
            include_leave_doc=include_leave_doc,
            include_merged=include_merged,
        )
        if merged_doc is not None and merged_doc.get("bytes"):
            send_bytes = bytes(merged_doc["bytes"])
            # Filename mirrors the pack ticks (Leave / Ticket / Merged / All-Documents).
            send_name = str(merged_doc.get("filename") or pdf_filename)
            pack_attached = True
            pdf_meta["pdf_bytes"] = len(send_bytes)
            pdf_meta["pack"] = "merged_documents"
            pdf_meta["merged_count"] = merged_doc.get("merged_count")
            pdf_meta["pdf_filename"] = send_name
        elif not include_slip:
            # Docs-only selection without a successful merge → nothing to send as PDF.
            send_bytes = None
        else:
            send_name = pdf_filename
            pdf_meta["pdf_filename"] = send_name
    else:
        pdf_meta["pdf_filename"] = send_name
    pdf_meta["wa_include"] = {
        "slip": include_slip,
        "ticket_doc": include_ticket_doc,
        "leave_doc": include_leave_doc,
        "merged": include_merged,
    }

    caption = build_allocation_wa_caption(
        ticket_code=ticket_code,
        style=policy.caption_style,
        pack=pack_attached,
    )
    text = ""
    if policy.send_text:
        text = build_allocation_wa_text(
            purpose=purpose,
            ticket_code=ticket_code,
            employee_label=emp_label,
            travel_date=ticket.travel_date,
            leave_start=getattr(ticket, "leave_start_date", None),
            leave_end=getattr(ticket, "leave_end_date", None),
            origin=str(ticket.origin_code or ""),
            destination=str(ticket.destination_code or ""),
            trip_label=_trip_type_label(trip_type, getattr(ticket, "notes", None))
            if trip_type
            else "",
            ticket_amount=ticket.ticket_cost,
            entitlement=ticket.entitlement,
            excess=ticket.excess_cost,
            settlement=ticket.excess_handling,
            approval_ref=approval_ref,
            pack_attached=pack_attached,
            style=policy.caption_style,
        )

    kind = "merged_pack" if pack_attached else "a4_pdf"
    pdf_meta["attachments_planned"] = [kind] if send_bytes else []
    pdf_meta["attachment_mode"] = policy.attachment_mode
    return _fanout_whatsapp_pdf(
        recipients=recipients,
        text=text,
        caption=caption,
        pdf_bytes=send_bytes,
        filename=send_name,
        external_id=str(ticket.id),
        purpose=f"allocation_{purpose}",
        event_detail={
            "ticket_id": str(ticket.id),
            "ticket_code": ticket.ticket_code,
            "attachment_mode": policy.attachment_mode,
            "pack": pack_attached,
        },
        pdf_meta=pdf_meta,
        extra_docs=[],  # hard rule: never a second PDF alongside the pack
    )


def _notify_document_whatsapp(
    session: Session,
    *,
    document_id: str,
    document_root: str | Path,
    numbers: str | Sequence[str],
    prepared_by: str = "",
) -> dict[str, Any]:
    """Send any HR document PDF (offer/contract/lifecycle) via Evolution WhatsApp."""
    from airfare_management.whatsapp.gates import AttachmentGateError, validate_attachment_bytes

    settings = get_settings()
    recipients = _parse_whatsapp_recipients(numbers)
    row = get_document(session, document_id)
    kind_label = {
        "offer_letter": "Offer Letter",
        "contract": "Employment Contract",
        **KIND_TITLES,
    }.get(row.kind, row.title or "HR Document")
    voucher = row.voucher_no or row.title or row.id
    party = ""
    params = row.params if isinstance(getattr(row, "params", None), dict) else {}
    if isinstance(params, dict):
        from airfare_management.application.documents import sanitize_printable_field

        party = sanitize_printable_field(str(params.get("full_name") or ""), limit=200)

    pdf_meta: dict[str, Any] = {
        "pdf_attached": False,
        "pdf_bytes": 0,
        "attachment_id": None,
        "pdf_error": None,
    }
    pdf_bytes: bytes | None = None
    safe_name = f"{str(voucher).replace(' ', '_')}.pdf"
    try:
        path = document_pdf_path(document_root, row)
        data = path.read_bytes()
        gate = validate_attachment_bytes(
            data,
            declared_mime="application/pdf",
            filename=safe_name,
            max_bytes=settings.whatsapp_max_attachment_bytes,
            require_clamav=bool(getattr(settings, "whatsapp_require_clamav", False)),
        )
        pdf_bytes = data
        pdf_meta["pdf_bytes"] = gate.size
    except AttachmentGateError as exc:
        pdf_meta["pdf_error"] = f"PDF blocked ({exc.code}): {exc}"
    except Exception as exc:  # noqa: BLE001
        pdf_meta["pdf_error"] = f"PDF load failed: {str(exc)[:200]}"

    lines = [
        f"ATLAS {kind_label}",
        f"Voucher: {voucher}",
        f"Party: {party}" if party else "",
        f"Prepared by: {prepared_by}" if prepared_by else "",
        "PDF document is attached when WhatsApp delivery succeeds.",
    ]
    text = "\n".join(ln for ln in lines if ln)
    caption = f"ATLAS {kind_label} {voucher}"
    return _fanout_whatsapp_pdf(
        recipients=recipients,
        text=text,
        caption=caption,
        pdf_bytes=pdf_bytes,
        filename=safe_name,
        external_id=str(row.id),
        purpose=f"document_{row.kind}",
        event_detail={
            "document_id": str(row.id),
            "voucher_no": row.voucher_no,
            "kind": row.kind,
        },
        pdf_meta=pdf_meta,
    )


def _as_decimal(value: object) -> Decimal | None:
    """Coerce JSON/preference values to Decimal."""
    if value is None or value == "":
        return None
    return Decimal(str(value))


def _installment_payload(part: LoanInstallment | LoanInstallmentRow) -> dict[str, Any]:
    """Serialize one EMI installment for API and report consumers."""
    due = part.due_date
    return {
        "number": part.number,
        "due_date": due.isoformat() if hasattr(due, "isoformat") else due,
        "opening_balance": part.opening_balance,
        "principal": part.principal,
        "interest": part.interest,
        "payment": part.payment,
        "closing_balance": part.closing_balance,
    }


def _loan_plan(
    session: Session, loan: LoanRow
) -> Sequence[LoanInstallment | LoanInstallmentRow]:
    """Stored EMI plan, or a fresh one when none exists or it no longer covers the balance.

    The plan is fixed when the loan is created, restructured, deferred or returned;
    payments are applied against it instead of re-spreading the balance over the full term.
    """
    return _plan_from(loan, LoanRepository(session).schedule(loan.id))


def _plan_from(
    loan: LoanRow, persisted: Sequence[LoanInstallmentRow]
) -> Sequence[LoanInstallment | LoanInstallmentRow]:
    """Pick the stored plan when it still covers the balance, else re-plan the balance."""
    if persisted and Decimal(str(persisted[0].opening_balance)) >= Decimal(str(loan.outstanding)):
        return persisted
    base = loan.outstanding if loan.outstanding > 0 else loan.principal
    try:
        return fallback_plan(loan, base)
    except ValidationError:
        return ()


def _loan_terms_payload(
    loan: LoanRow, plan: Sequence[LoanInstallment | LoanInstallmentRow]
) -> dict[str, Any]:
    """Repayment basis, remaining instalments, last instalment and end date of a loan."""
    summary = plan_summary(loan, plan)
    return {
        "repayment_basis": loan_basis(loan),
        "remaining_installments": summary["remaining_installments"],
        "next_due_date": summary["next_due_date"],
        "last_installment": summary["last_installment"],
        "end_date": summary["end_date"],
    }


def _loan_schedule_payload(
    loan: LoanRow,
    plan: Sequence[LoanInstallment | LoanInstallmentRow],
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Plan rows with the amount recovered so far applied to installments oldest first."""
    if not plan:
        return []
    base = Decimal(str(plan[0].opening_balance))
    if loan.status == "settled":
        recovered = base
    else:
        recovered = min(base, max(Decimal("0"), base - Decimal(str(loan.outstanding))))
    today = today or date.today()
    rows: list[dict[str, Any]] = []
    for part in plan:
        payment = Decimal(str(part.payment))
        paid = min(payment, recovered)
        recovered -= paid
        balance_due = payment - paid
        if balance_due <= 0:
            status = "paid"
        elif paid > 0:
            status = "partial"
        elif loan.status == "active" and part.due_date < today:
            status = "overdue"
        else:
            status = "due"
        rows.append(
            {
                **_installment_payload(part),
                "paid": quantize_money(paid),
                "balance_due": quantize_money(balance_due),
                "status": status,
            }
        )
    return rows


def _employee_username_map(session: Session, employee_ids: Sequence[UUID]) -> dict[UUID, str]:
    """Map employee identifiers to linked usernames."""
    if not employee_ids:
        return {}
    return {
        row.employee_id: row.username
        for row in session.execute(
            select(UserRow.employee_id, UserRow.username).where(
                UserRow.employee_id.in_(tuple(employee_ids)),
                UserRow.deleted_at.is_(None),
                UserRow.employee_id.is_not(None),
            )
        )
        if row.employee_id is not None
    }


def _allocation_response(
    preview: AllocationPreview,
    *,
    date_of_joining: date | None = None,
    employee: EmployeeRow | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    """Serialize an allocation engine preview for the API."""
    entitlement = preview.entitlement
    start = entitlement.timeline[0] if entitlement.timeline else None
    remaining = entitlement.total_entitlement_days
    ticket = preview.requested_ticket_amount
    excess = Decimal("0")
    if ticket is not None:
        excess = max(Decimal("0"), ticket - entitlement.final_entitlement_amount)
    body: dict[str, Any] = {
        "scenario": entitlement.scenario.value,
        "accrual_start": entitlement.accrual_start.isoformat(),
        "accrued_days": _decimal_text(entitlement.accrued_days),
        "current_year_earned_days": _decimal_text(entitlement.accrued_days),
        "daily_rate": _decimal_text(entitlement.daily_rate, 4),
        "airfare_rate": _decimal_text(entitlement.airfare_rate),
        "max_payout": _decimal_text(entitlement.airfare_rate),
        "rate_source": entitlement.rate_source.value,
        "rate_days": _decimal_text(entitlement.rate_days),
        "calculated_entitlement_amount": _decimal_text(entitlement.calculated_entitlement_amount),
        "current_year_amount": _decimal_text(entitlement.current_year_amount),
        "current_year_earned_amount": _decimal_text(entitlement.current_year_amount),
        "total_entitlement_days": _decimal_text(remaining),
        "remaining_days": _decimal_text(remaining),
        "days_left": _decimal_text(remaining),
        "opening_balance_days": _decimal_text(entitlement.opening_balance_days),
        "opening_balance_amount": _decimal_text(entitlement.opening_balance_amount),
        "final_entitlement_amount": _decimal_text(entitlement.final_entitlement_amount),
        "entitlement_amount": _decimal_text(entitlement.final_entitlement_amount),
        "max_entitlement_cap_rate": _decimal_text(entitlement.max_entitlement_cap_rate),
        "last_ticket_date": (
            entitlement.last_ticket_date.isoformat() if entitlement.last_ticket_date else None
        ),
        "previous_allocation_date": (
            entitlement.last_ticket_date.isoformat() if entitlement.last_ticket_date else None
        ),
        "date_of_joining": date_of_joining.isoformat() if date_of_joining else None,
        "join_date": date_of_joining.isoformat() if date_of_joining else None,
        "already_paid_days": _decimal_text(entitlement.already_paid_days),
        "already_paid_amount": _decimal_text(entitlement.already_paid_amount),
        "current_year_remaining": _decimal_text(entitlement.current_year_remaining),
        "total_available_funds": _decimal_text(entitlement.total_available_funds),
        "eligible_balance_days": _decimal_text(remaining),
        "airfare_entitlement_amount": _decimal_text(entitlement.final_entitlement_amount),
        "per_day_rate": _decimal_text(entitlement.daily_rate, 4),
        "maximum_payout": _decimal_text(entitlement.airfare_rate),
        "policy_notes": list(getattr(entitlement, "policy_notes", ()) or ()),
        "entitlement_method": entitlement.entitlement_method,
        "starting_balance_days": None if start is None else _decimal_text(start.balance_days),
        "starting_balance_date": None if start is None else start.event_date.isoformat(),
    }
    if ticket is not None:
        body.update(
            {
                "requested_ticket_amount": _decimal_text(ticket),
                "excess_cost": _decimal_text(excess),
                "excess_requires_choice": bool(excess > 0 and preview.settlement is None),
            }
        )
    if employee is not None:
        body.update(
            {
                "employee_id": str(employee.id),
                "employee_code": employee.code,
                "employee_name": employee.full_name,
                "username": username,
                "pay_group": employee.pay_group,
                "department": employee.department,
                "designation": employee.designation,
                "nationality": employee.nationality,
                "branch": employee.branch,
                "email": employee.email,
                "reporting_officer_id": employee.reporting_officer_id,
            }
        )
        if not body.get("join_date") and employee.join_date is not None:
            body["join_date"] = employee.join_date.isoformat()
            body["date_of_joining"] = employee.join_date.isoformat()
    if preview.settlement is not None:
        settlement = preview.settlement
        option = settlement.option
        if not isinstance(option, str):
            option = getattr(option, "value", option)
        body.update(
            {
                "requested_ticket_amount": _decimal_text(settlement.requested_ticket_amount),
                "excess_cost": _decimal_text(settlement.excess_cost),
                "excess_option": str(option),
                "employee_payable": _decimal_text(settlement.employee_payable),
                "company_payout": _decimal_text(settlement.company_payout),
                "loan_principal": _decimal_text(settlement.loan_principal),
                "emi": _decimal_text(settlement.emi),
                "tenure_months": settlement.tenure_months,
                "last_installment": _decimal_text(settlement.last_installment),
                "repayment_basis": settlement.repayment_basis,
                "loan_status": settlement.loan_status,
                "excess_requires_choice": False,
            }
        )
    return body


def _problem(
    status: int,
    code: str,
    detail: str,
    *,
    error_class: str | None = None,
) -> JSONResponse:
    """RFC7807-style problem body with mandatory ``error_class`` (surface H)."""
    klass = classify_error_class(code, status=status, explicit=error_class)  # type: ignore[arg-type]
    return JSONResponse(
        status_code=status,
        content={
            "type": f"https://airfare.local/problems/{code}",
            "title": "Request rejected",
            "status": status,
            "code": code,
            "detail": detail,
            "error_class": klass,
            "correlation_id": correlation_context.get() or "",
        },
    )


def _preference_decimal(session: Session, key: str, default: Decimal | None = None) -> Decimal | None:
    """Read a global preference as Decimal."""
    item = session.scalar(
        select(PreferenceRow).where(
            PreferenceRow.scope_type == "global",
            PreferenceRow.scope_id == "",
            PreferenceRow.preference_key == key,
            PreferenceRow.deleted_at.is_(None),
        )
    )
    value = _as_decimal(None if item is None else item.value)
    return value if value is not None else default


def _employee_lookup(session: Session) -> dict[str, EmployeeRow]:
    """Return active employees keyed by lower-case code."""
    return {
        employee.code.casefold(): employee
        for employee in session.scalars(
            select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None))
        )
    }


def _find_employee_by_code(
    employees: Mapping[str, EmployeeRow], code: str
) -> EmployeeRow | None:
    """Exact code first; else a unique match ignoring leading zeros (Excel drops them)."""
    key = code.casefold()
    if key in employees or not key:
        return employees.get(key)
    bare = key.lstrip("0")
    matches = [employee for k, employee in employees.items() if k.lstrip("0") == bare]
    return matches[0] if len(matches) == 1 else None


def _import_decimal(value: object, label: str, default: Decimal | None = None) -> Decimal:
    """Parse a workbook number with a message an HR user can act on."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is None:
            raise ValueError(f"{label} is required.")
        return default
    text = str(value).strip()
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{label} must be a number (found '{value}').") from exc
    if not number.is_finite():
        raise ValueError(f"{label} must be a number (found '{value}').")
    return number


# Employee Excel columns that feed Lookups master data (same workbook → masters + people).
_EMPLOYEE_LOOKUP_FIELDS: tuple[tuple[str, str], ...] = (
    ("department", "departments"),
    ("emp_department", "emp_departments"),
    ("designation", "designations"),
    ("nationality", "nationalities"),
    ("pay_group", "pay_groups"),
    ("sub_section", "sub_sections"),
    ("repair_center", "repair_centers"),
)


def _lookup_code_from_value(value: str) -> str:
    """Stable lookup code: keep short codes; slug longer display names (DB max 30)."""
    raw = value.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{1,30}", raw):
        return raw
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_").upper()
    return (slug or "VAL")[:30]


def _find_lookup(
    session: Session, *, lookup_type: str, value: str
) -> LookupRow | None:
    needle = value.strip()
    if not needle:
        return None
    return session.scalar(
        select(LookupRow)
        .where(
            LookupRow.lookup_type == lookup_type,
            LookupRow.deleted_at.is_(None),
            or_(
                func.upper(LookupRow.code) == needle.upper(),
                func.upper(LookupRow.name) == needle.upper(),
            ),
        )
        .limit(1)
    )


def _plan_lookups_from_employee_records(
    session: Session, records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Propose lookup INSERT/UPDATE from distinct employee master columns (Dayforce-style)."""
    proposals: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        for field, lookup_type in _EMPLOYEE_LOOKUP_FIELDS:
            raw = record.get(field)
            if raw is None:
                continue
            value = str(raw).strip()
            if not value:
                continue
            existing = _find_lookup(session, lookup_type=lookup_type, value=value)
            if existing is not None:
                key = (lookup_type, existing.code.upper())
                if key in proposals and proposals[key]["action"] == "INSERT":
                    continue
                new_name = value if value.upper() != existing.code.upper() else existing.name
                if new_name != existing.name:
                    proposals[key] = {
                        "lookup_type": lookup_type,
                        "code": existing.code,
                        "name": new_name,
                        "action": "UPDATE",
                        "message": f"Update {lookup_type} {existing.code} name → {new_name}",
                    }
                else:
                    proposals.setdefault(
                        key,
                        {
                            "lookup_type": lookup_type,
                            "code": existing.code,
                            "name": existing.name,
                            "action": "UNCHANGED",
                            "message": f"{lookup_type} {existing.code} already exists",
                        },
                    )
                continue
            code = _lookup_code_from_value(value)
            # Avoid colliding with an existing code that matched a different name path.
            conflict = session.scalar(
                select(LookupRow).where(
                    LookupRow.lookup_type == lookup_type,
                    func.upper(LookupRow.code) == code.upper(),
                    LookupRow.deleted_at.is_(None),
                )
            )
            if conflict is not None:
                key = (lookup_type, conflict.code.upper())
                proposals.setdefault(
                    key,
                    {
                        "lookup_type": lookup_type,
                        "code": conflict.code,
                        "name": conflict.name,
                        "action": "UNCHANGED",
                        "message": f"{lookup_type} {conflict.code} already exists",
                    },
                )
                continue
            key = (lookup_type, code.upper())
            if key in proposals:
                continue
            proposals[key] = {
                "lookup_type": lookup_type,
                "code": code,
                "name": value,
                "action": "INSERT",
                "message": f"Create {lookup_type} {code} ({value})",
            }
    order = {"INSERT": 0, "UPDATE": 1, "UNCHANGED": 2}
    return sorted(
        proposals.values(),
        key=lambda row: (order.get(str(row["action"]), 9), row["lookup_type"], row["code"]),
    )


def _apply_lookup_proposals(
    session: Session, proposals: list[dict[str, Any]]
) -> dict[str, int]:
    """Persist INSERT/UPDATE lookup proposals; return counts."""
    now = datetime.now(UTC)
    created = 0
    updated = 0
    for item in proposals:
        action = item.get("action")
        lookup_type = str(item["lookup_type"])
        code = str(item["code"])
        name = str(item["name"])
        if action == "INSERT":
            session.add(
                LookupRow(
                    id=str(uuid4()),
                    lookup_type=lookup_type,
                    code=code,
                    name=name,
                    active=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                    deleted_at=None,
                )
            )
            created += 1
        elif action == "UPDATE":
            existing = session.scalar(
                select(LookupRow).where(
                    LookupRow.lookup_type == lookup_type,
                    func.upper(LookupRow.code) == code.upper(),
                    LookupRow.deleted_at.is_(None),
                )
            )
            if existing is None:
                continue
            existing.name = name
            existing.active = True
            existing.updated_at = now
            existing.version += 1
            updated += 1
    if created or updated:
        session.flush()
    return {"lookups_created": created, "lookups_updated": updated}


# Pay group is stored as the lookup *code* (Rates scope_id alignment).
_LOOKUP_CODE_STORAGE_FIELDS = frozenset({"pay_group"})
# Nationality keeps the workbook display value as-is: live masters and reports
# group on the Focus Soft names, and seeded nationality codes must not rewrite them.
_LOOKUP_RAW_STORAGE_FIELDS = frozenset({"nationality"})
# Every other lookup-backed employee column (department, emp_department,
# designation, sub_section, repair_center) stores the lookup *display name* —
# the same text shown on master, reports, print sheets, and filters.


def _canonicalize_employee_lookup_fields(
    session: Session, fields: dict[str, Any]
) -> dict[str, Any]:
    """Resolve free-text master columns against Lookups after sync.

    Storage convention: pay group → lookup code (rates reference codes);
    nationality → raw workbook text; department/emp department/designation/
    sub section/repair center → lookup display name (one display convention).
    """
    out = dict(fields)
    for field, lookup_type in _EMPLOYEE_LOOKUP_FIELDS:
        raw = out.get(field)
        if raw is None:
            continue
        value = str(raw).strip()
        if not value:
            out[field] = ""
            continue
        if field in _LOOKUP_RAW_STORAGE_FIELDS:
            out[field] = value
            continue
        existing = _find_lookup(session, lookup_type=lookup_type, value=value)
        if existing is not None:
            out[field] = (
                existing.code if field in _LOOKUP_CODE_STORAGE_FIELDS else existing.name
            )
            continue
        out[field] = (
            _lookup_code_from_value(value)
            if field in _LOOKUP_CODE_STORAGE_FIELDS
            else value
        )
    return out


def _company_label_key(value: str) -> str:
    """Normalize company labels from Focus Soft Excel (strip legal suffixes)."""
    text = str(value or "").strip().lower()
    # Strip legal forms before alnum collapse so "W.L.L." / "B.S.C." match.
    text = re.sub(
        r"\b(w\.?\s*l\.?\s*l\.?|b\.?\s*s\.?\s*c\.?|llc|ltd|limited|co\.?|company|corp\.?|inc\.?)\b",
        " ",
        text,
    )
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\b(w\s*l\s*l|b\s*s\s*c)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _find_company_by_ref(session: Session, raw: str) -> CompanyRow | None:
    """Match company by id, code, or name (Focus Soft Company column)."""
    needle = str(raw or "").strip()
    if not needle:
        return None
    if is_company_id(needle):
        try:
            cid = coerce_company_id(needle)
        except ValueError:
            cid = needle
        hit = session.get(CompanyRow, cid)
        if hit is not None and hit.deleted_at is None:
            return hit
    upper = needle.upper()
    by_code = session.scalar(
        select(CompanyRow)
        .where(
            CompanyRow.deleted_at.is_(None),
            func.upper(CompanyRow.code) == upper,
        )
        .limit(1)
    )
    if by_code is not None:
        return by_code
    by_name = session.scalar(
        select(CompanyRow)
        .where(
            CompanyRow.deleted_at.is_(None),
            func.upper(CompanyRow.name) == upper,
        )
        .limit(1)
    )
    if by_name is not None:
        return by_name
    want = _company_label_key(needle)
    if not want:
        return None
    for company in session.scalars(
        select(CompanyRow).where(CompanyRow.deleted_at.is_(None))
    ):
        if _company_label_key(company.name) == want or _company_label_key(company.code) == want:
            return company
    return None


def _ensure_company_from_import_ref(
    session: Session, raw: str, *, create: bool
) -> tuple[str | None, str | None]:
    """Resolve Excel company ref to id; optionally auto-create company master.

    Returns (company_id, error_message).
    """
    needle = str(raw or "").strip()
    if not needle:
        default = session.get(CompanyRow, DEFAULT_COMPANY_ID)
        if default is not None and default.deleted_at is None:
            return DEFAULT_COMPANY_ID, None
        sole = session.scalar(
            select(CompanyRow)
            .where(CompanyRow.deleted_at.is_(None), CompanyRow.active == true())
            .order_by(CompanyRow.code)
            .limit(1)
        )
        if sole is not None:
            return str(sole.id), None
        return None, "No company exists to attach employees."
    existing = _find_company_by_ref(session, needle)
    if existing is not None:
        return str(existing.id), None
    if is_company_id(needle):
        return None, f"Company reference '{needle}' does not exist."
    if not create:
        return None, (
            f"Company '{needle}' was not found. Import will create it on commit, "
            "or create the company master first."
        )
    now = datetime.now(UTC)
    new_id = allocate_next_company_id(session)
    code = _lookup_code_from_value(needle)[:30]
    # Avoid unique code collisions.
    conflict = session.scalar(
        select(CompanyRow).where(
            func.upper(CompanyRow.code) == code.upper(),
            CompanyRow.deleted_at.is_(None),
        )
    )
    if conflict is not None:
        code = f"{code[:26]}_{new_id}"[:30]
    session.add(
        CompanyRow(
            id=new_id,
            code=code,
            name=needle[:200],
            currency="BHD",
            active=True,
            version=1,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
    )
    session.flush()
    return new_id, None


def _normalize_employee_import_record(
    session: Session, record: dict[str, Any], *, create_company: bool
) -> dict[str, Any]:
    """Resolve Focus Soft company names before EmployeeCreate validation."""
    out = dict(record)
    raw_company = out.get("company_id")
    company_id, error = _ensure_company_from_import_ref(
        session, str(raw_company or ""), create=create_company
    )
    if company_id is not None:
        out["company_id"] = company_id
        out.pop("_company_error", None)
    else:
        out["_company_error"] = error or "Company reference does not exist."
    return out


def _preview_employee_import(
    session: Session, records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Validate employee workbook rows for preview and selection."""
    preview_rows: list[dict[str, Any]] = []
    seen_codes: set[tuple[str, str]] = set()
    active_codes: set[tuple[str, str]] = set()
    soft_deleted_codes: set[tuple[str, str]] = set()
    code_to_companies: dict[str, list[str]] = {}
    for employee in session.scalars(select(EmployeeRow)):
        key = (str(employee.company_id), employee.code.casefold())
        code_to_companies.setdefault(employee.code.casefold(), []).append(str(employee.company_id))
        if employee.deleted_at is None:
            active_codes.add(key)
        else:
            soft_deleted_codes.add(key)
    for record in records:
        row_number = int(record.get("_row") or 0)
        try:
            normalized = _normalize_employee_import_record(
                session, record, create_company=False
            )
            company_error = normalized.pop("_company_error", None)
            # Preview: if company name is unknown, plan auto-create and use a temp id slot
            # only when the raw value is a display name (not a missing 4-digit/UUID).
            raw_company = str(record.get("company_id") or "").strip()
            if company_error and raw_company and not is_company_id(raw_company):
                # Will be created on commit — treat as READY for new company path.
                # Match existing employees by unique code across companies for UPDATE.
                code_key = str(record.get("code") or "").casefold()
                companies_for_code = [
                    cid
                    for cid in code_to_companies.get(code_key, [])
                    if (cid, code_key) in active_codes or (cid, code_key) in soft_deleted_codes
                ]
                if len(companies_for_code) == 1:
                    normalized["company_id"] = companies_for_code[0]
                    company_error = None
                else:
                    # Placeholder: validate other fields with default company then rewrite message.
                    normalized["company_id"] = DEFAULT_COMPANY_ID
                    if session.get(CompanyRow, DEFAULT_COMPANY_ID) is None:
                        sole = session.scalar(
                            select(CompanyRow)
                            .where(CompanyRow.deleted_at.is_(None))
                            .order_by(CompanyRow.code)
                            .limit(1)
                        )
                        if sole is not None:
                            normalized["company_id"] = str(sole.id)
            if company_error and is_company_id(raw_company):
                preview_rows.append(
                    {
                        "row": row_number,
                        "code": record.get("code"),
                        "full_name": record.get("full_name"),
                        "company_id": raw_company,
                        "severity": "ERROR",
                        "status": "ERROR",
                        "message": company_error,
                        "selected": False,
                        "action": None,
                    }
                )
                continue
            candidate = EmployeeCreate.model_validate(
                {
                    key: value
                    for key, value in normalized.items()
                    if value is not None
                    and key
                    not in {
                        "_row",
                        "row",
                        "selected",
                        "severity",
                        "status",
                        "message",
                        "action",
                        "_company_error",
                    }
                }
            )
            # Preserve Excel company display name for commit auto-create when unresolved.
            if company_error and raw_company and not is_company_id(raw_company):
                # Mark as insert under to-be-created company; commit resolves for real.
                dump = candidate.model_dump(mode="json")
                dump["company_id"] = raw_company  # commit path re-resolves / creates
                key = ("__new__:" + raw_company.casefold(), candidate.code.casefold())
                duplicate_file = key in seen_codes
                if duplicate_file:
                    preview_rows.append(
                        {
                            "row": row_number,
                            **dump,
                            "severity": "ERROR",
                            "status": "ERROR",
                            "message": "Duplicate employee code inside this Excel file.",
                            "selected": False,
                            "action": None,
                        }
                    )
                else:
                    seen_codes.add(key)
                    code_key = candidate.code.casefold()
                    companies_for_code = code_to_companies.get(code_key, [])
                    active_hits = [c for c in companies_for_code if (c, code_key) in active_codes]
                    if len(active_hits) == 1:
                        dump["company_id"] = active_hits[0]
                        preview_rows.append(
                            {
                                "row": row_number,
                                **dump,
                                "severity": "READY",
                                "status": "READY",
                                "message": "Ready to update existing employee.",
                                "selected": True,
                                "action": "UPDATE",
                            }
                        )
                    else:
                        preview_rows.append(
                            {
                                "row": row_number,
                                **dump,
                                "severity": "READY",
                                "status": "READY",
                                "message": (
                                    f"Ready for import (company '{raw_company}' will be created)."
                                ),
                                "selected": True,
                                "action": "INSERT",
                            }
                        )
                continue
            key = (str(candidate.company_id), candidate.code.casefold())
            duplicate_file = key in seen_codes
            if session.get(CompanyRow, str(candidate.company_id)) is None:
                preview_rows.append(
                    {
                        "row": row_number,
                        **candidate.model_dump(mode="json"),
                        "severity": "ERROR",
                        "status": "ERROR",
                        "message": "Company reference does not exist.",
                        "selected": False,
                        "action": None,
                    }
                )
            elif duplicate_file:
                preview_rows.append(
                    {
                        "row": row_number,
                        **candidate.model_dump(mode="json"),
                        "severity": "ERROR",
                        "status": "ERROR",
                        "message": "Duplicate employee code inside this Excel file.",
                        "selected": False,
                        "action": None,
                    }
                )
            elif key in active_codes or key in soft_deleted_codes:
                seen_codes.add(key)
                preview_rows.append(
                    {
                        "row": row_number,
                        **candidate.model_dump(mode="json"),
                        "severity": "READY",
                        "status": "READY",
                        "message": (
                            "Ready to update existing employee."
                            if key in active_codes
                            else "Ready to reactivate and update soft-deleted employee."
                        ),
                        "selected": True,
                        "action": "UPDATE",
                    }
                )
            else:
                seen_codes.add(key)
                preview_rows.append(
                    {
                        "row": row_number,
                        **candidate.model_dump(mode="json"),
                        "severity": "READY",
                        "status": "READY",
                        "message": "Ready for import.",
                        "selected": True,
                        "action": "INSERT",
                    }
                )
        except Exception as exc:
            preview_rows.append(
                {
                    "row": row_number,
                    "code": record.get("code"),
                    "full_name": record.get("full_name"),
                    "company_id": record.get("company_id"),
                    "join_date": record.get("join_date"),
                    "severity": "ERROR",
                    "status": "ERROR",
                    "message": str(exc),
                    "selected": False,
                    "action": None,
                }
            )
    return preview_rows


def _opening_days_error(opening_days: Decimal, paid_days: Decimal, limit: int) -> str | None:
    """Message when opening or paid days fall outside 0..max_balance_days, else None."""
    if opening_days < 0 or opening_days > limit:
        return f"Opening days must be between 0 and {limit} (the maximum balance in Settings)."
    if paid_days < 0 or paid_days > limit:
        return f"Paid days must be between 0 and {limit} (the maximum balance in Settings)."
    return None


def _check_opening_days(session: Session, opening_days: Decimal, paid_days: Decimal) -> None:
    message = _opening_days_error(opening_days, paid_days, load_policy(session).max_balance_days)
    if message is not None:
        raise DomainError("opening_days_out_of_range", message)


def _preview_opening_balance_import(
    session: Session, records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Validate opening-balance workbook rows for preview and selection."""
    employees = _employee_lookup(session)
    rate = global_max_payout(session)
    max_days = load_policy(session).max_balance_days
    preview_rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int]] = set()
    existing_balances = {
        (balance.employee_id, balance.balance_year): balance
        for balance in session.scalars(
            select(OpeningBalanceRow).where(OpeningBalanceRow.deleted_at.is_(None))
        )
    }
    for record in records:
        row_number = int(record.get("_row") or 0)
        employee_code = str(record.get("employee_code") or "").strip()
        try:
            year_value = _import_decimal(record.get("balance_year"), "Balance year")
            if year_value != year_value.to_integral_value():
                raise ValueError("Balance year must be a whole year such as 2026.")
            balance_year = int(year_value)
            if balance_year < 2000 or balance_year > 2200:
                raise ValueError("Balance year must be between 2000 and 2200.")
            opening_days = _import_decimal(record.get("opening_days"), "Opening days")
            paid_days = _import_decimal(record.get("paid_days"), "Paid days", Decimal("0"))
            days_error = _opening_days_error(opening_days, paid_days, max_days)
            if days_error is not None:
                raise ValueError(days_error)
            maximum_payout = _import_decimal(
                record.get("maximum_payout"), "Maximum payout", rate
            )
            if record.get("opening_amount") in (None, ""):
                opening_amount = fn_atlas_airfare_amount(
                    opening_days, maximum_payout, Decimal(max_days)
                )
            else:
                opening_amount = _import_decimal(record.get("opening_amount"), "Opening amount")
            if opening_amount < 0 or maximum_payout < 0:
                raise ValueError("Amounts must be zero or greater.")
            employee = _find_employee_by_code(employees, employee_code)
            if employee is not None:
                employee_code = employee.code
            duplicate_file = (employee_code.casefold(), balance_year) in seen_keys
            if not employee_code:
                message = "Employee code is required."
                severity = "ERROR"
            elif employee is None:
                message = "Employee code not found in Employee Master."
                severity = "ERROR"
            elif duplicate_file:
                message = "Duplicate employee/year inside this Excel file."
                severity = "ERROR"
            else:
                seen_keys.add((employee_code.casefold(), balance_year))
                message = "Ready for import."
                severity = "READY"
            existing = None if employee is None else existing_balances.get((employee.id, balance_year))
            preview_rows.append(
                {
                    "row": row_number,
                    "employee_code": employee_code,
                    "employee_id": str(employee.id) if employee is not None else None,
                    "employee_name": employee.full_name if employee is not None else record.get("employee_name"),
                    "balance_year": balance_year,
                    "opening_days": _decimal_text(opening_days),
                    "paid_days": _decimal_text(paid_days),
                    "opening_amount": _decimal_text(opening_amount),
                    "maximum_payout": _decimal_text(maximum_payout),
                    "severity": severity,
                    "status": severity,
                    "message": message if severity == "ERROR" else (
                        "Ready to update existing opening balance."
                        if existing is not None
                        else "Ready for import."
                    ),
                    "selected": severity == "READY",
                    "action": (
                        None
                        if severity != "READY"
                        else ("UPDATE" if existing is not None else "INSERT")
                    ),
                }
            )
        except Exception as exc:
            preview_rows.append(
                {
                    "row": row_number,
                    "employee_code": employee_code,
                    "employee_id": None,
                    "balance_year": record.get("balance_year"),
                    "opening_days": record.get("opening_days"),
                    "severity": "ERROR",
                    "status": "ERROR",
                    "message": str(exc),
                    "selected": False,
                    "action": None,
                }
            )
    return preview_rows


def _import_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Summarize import preview rows."""
    return {
        "total": len(rows),
        "ready": sum(1 for row in rows if row.get("severity") == "READY"),
        "errors": sum(1 for row in rows if row.get("severity") == "ERROR"),
        "selected": sum(1 for row in rows if row.get("selected")),
    }


def _ensure_employee_hcm_columns(bind: Any) -> None:
    """Add HCM lookup columns on existing MSSQL/SQLite employees tables."""
    inspector = inspect(bind)
    if "employees" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("employees")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("emp_department", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("designation", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("nationality", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("sub_section", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("reporting_officer_id", "VARCHAR(200) NULL"),
        ("arabic_name", "VARCHAR(200) NOT NULL DEFAULT ''"),
        ("cpr_no", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ("date_of_birth", "DATE NULL"),
        ("gender", "VARCHAR(20) NOT NULL DEFAULT ''"),
        ("passport_expiry", "DATE NULL"),
        ("visa_no", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ("visa_expiry", "DATE NULL"),
        ("airline_sector", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("travel_class", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ("last_airticket_date", "DATE NULL"),
        ("repair_center", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("grade", "VARCHAR(20) NOT NULL DEFAULT ''"),
        ("contract_type", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ("origin_country", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("employment_status", "VARCHAR(40) NOT NULL DEFAULT 'active'"),
        ("monthly_salary", "DECIMAL(19,4) NULL"),
        ("basic_salary", "DECIMAL(19,4) NULL"),
        ("hra", "DECIMAL(19,4) NULL"),
        ("special_duty_allowance", "DECIMAL(19,4) NULL"),
        ("probation_end_date", "DATE NULL"),
        ("whatsapp_mobile", "VARCHAR(32) NOT NULL DEFAULT ''"),
        ("position_id", "VARCHAR(36) NULL"),
        ("sio_number", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ("bank_iban", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE employees ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE employees ADD COLUMN {name} {ddl}"))
            # Prior monthly_salary was treated as Basic — seed the component column once.
            if name == "basic_salary":
                connection.execute(
                    text(
                        "UPDATE employees SET basic_salary = monthly_salary "
                        "WHERE basic_salary IS NULL AND monthly_salary IS NOT NULL"
                    )
                )
        # Focus Soft "Reporting To" stores a display name, not a 36-char id.
        if dialect == "mssql" and "reporting_officer_id" in existing:
            connection.execute(
                text(
                    """
                    IF EXISTS (
                        SELECT 1 FROM sys.columns
                        WHERE object_id = OBJECT_ID(N'dbo.employees')
                          AND name = N'reporting_officer_id'
                          AND max_length < 400
                    )
                    ALTER TABLE employees ALTER COLUMN reporting_officer_id VARCHAR(200) NULL
                    """
                )
            )


def _ensure_company_profile_columns(bind: Any) -> None:
    """Add CR No. and address columns used by Settings company profile."""
    inspector = inspect(bind)
    if "companies" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("companies")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("cr_no", "VARCHAR(60) NULL"),
        ("address", "VARCHAR(500) NULL"),
        ("po_box", "VARCHAR(120) NULL"),
        ("phone", "VARCHAR(60) NULL"),
        ("email", "VARCHAR(120) NULL"),
        ("arabic_name", "NVARCHAR(200) NULL" if dialect == "mssql" else "TEXT NULL"),
        (
            "logo_data",
            "VARBINARY(MAX) NULL" if dialect == "mssql" else "BLOB NULL",
        ),
        ("logo_content_type", "VARCHAR(50) NULL"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE companies ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE companies ADD COLUMN {name} {ddl}"))


def _ensure_tt_alert_settings_columns(bind: Any) -> None:
    """Additive TT WhatsApp policy columns (grace + buffer alert timing)."""
    inspector = inspect(bind)
    if "tt_company_alert_settings" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("tt_company_alert_settings")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("alert_buffer_minutes", "INT NOT NULL DEFAULT 15"),
        ("late_after_minutes", "INT NOT NULL DEFAULT 15"),
        ("early_out_grace_minutes", "INT NOT NULL DEFAULT 15"),
        ("extra_whatsapp", "NVARCHAR(MAX) NOT NULL DEFAULT ''" if dialect == "mssql" else "TEXT NOT NULL DEFAULT ''"),
        ("auto_jobs_json", "NVARCHAR(MAX) NOT NULL DEFAULT ''" if dialect == "mssql" else "TEXT NOT NULL DEFAULT ''"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE tt_company_alert_settings ADD {name} {ddl}"))
            else:
                connection.execute(
                    text(f"ALTER TABLE tt_company_alert_settings ADD COLUMN {name} {ddl}")
                )


def _ensure_tt_workplace_tables(bind: Any) -> None:
    """Create SAP-parity workplace tables if missing (absence / eval / corrections / OT)."""
    from airfare_management.infrastructure.time_tracking_schema import (
        TtAbsenceRow,
        TtCorrectionRequestRow,
        TtEvalMessageRow,
        TtOtRequestRow,
    )

    for table in (
        TtAbsenceRow.__table__,
        TtEvalMessageRow.__table__,
        TtCorrectionRequestRow.__table__,
        TtOtRequestRow.__table__,
    ):
        table.create(bind, checkfirst=True)


def _ensure_hrms_tables(bind: Any) -> None:
    """Create HRMS add-on tables (OM, leave, exit, talent) if missing."""
    from airfare_management.infrastructure.hrms_schema import (
        HrmsAppraisalCycleRow,
        HrmsAppraisalRow,
        HrmsCandidateRow,
        HrmsJobRow,
        HrmsLeaveBalanceRow,
        HrmsLeaveRequestRow,
        HrmsLeaveTypeRow,
        HrmsOnboardingTaskRow,
        HrmsOrgUnitRow,
        HrmsPositionRow,
        HrmsResignationRow,
    )

    for table in (
        HrmsOrgUnitRow.__table__,
        HrmsPositionRow.__table__,
        HrmsLeaveTypeRow.__table__,
        HrmsLeaveBalanceRow.__table__,
        HrmsLeaveRequestRow.__table__,
        HrmsResignationRow.__table__,
        HrmsJobRow.__table__,
        HrmsCandidateRow.__table__,
        HrmsOnboardingTaskRow.__table__,
        HrmsAppraisalCycleRow.__table__,
        HrmsAppraisalRow.__table__,
    ):
        table.create(bind, checkfirst=True)


def _ensure_payroll_tables(bind: Any) -> None:
    """Create Smart Payroll document tables if missing."""
    from airfare_management.infrastructure.payroll_schema import (
        PayrollAssignmentRow,
        PayrollComponentRow,
        PayrollInputRow,
        PayrollPayslipLineRow,
        PayrollPayslipRow,
        PayrollPeriodRow,
        PayrollRunRow,
        PayrollStructureLineRow,
        PayrollStructureRow,
    )

    for table in (
        PayrollComponentRow.__table__,
        PayrollStructureRow.__table__,
        PayrollStructureLineRow.__table__,
        PayrollAssignmentRow.__table__,
        PayrollPeriodRow.__table__,
        PayrollRunRow.__table__,
        PayrollInputRow.__table__,
        PayrollPayslipRow.__table__,
        PayrollPayslipLineRow.__table__,
    ):
        table.create(bind, checkfirst=True)

    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    dialect = bind.dialect.name
    flag = "BIT" if dialect == "mssql" else "BOOLEAN"
    wanted: dict[str, list[tuple[str, str]]] = {
        "hrms_leave_type": [
            ("accrual_mode", "VARCHAR(20) NOT NULL DEFAULT 'upfront'"),
            ("min_notice_days", "INT NOT NULL DEFAULT 0"),
            ("max_days_per_request", "INT NOT NULL DEFAULT 0"),
            ("allow_negative_balance", f"{flag} NOT NULL DEFAULT 0"),
            ("allow_backdated", f"{flag} NOT NULL DEFAULT 0"),
        ]
    }
    with bind.begin() as connection:
        for table, additions in wanted.items():
            if table not in tables:
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in additions:
                if name in existing:
                    continue
                keyword = "ADD" if dialect == "mssql" else "ADD COLUMN"
                connection.execute(text(f"ALTER TABLE {table} {keyword} {name} {ddl}"))


def _ensure_tt_shift_columns(bind: Any) -> None:
    """Additive shift-master columns (shift type, weekly off, overtime) and attendance overtime."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    dialect = bind.dialect.name
    flag = "BIT" if dialect == "mssql" else "BOOLEAN"
    wanted: dict[str, list[tuple[str, str]]] = {
        "tt_shift": [
            ("shift_type", "VARCHAR(10) NOT NULL DEFAULT 'regular'"),
            ("weekly_off_days", "VARCHAR(30) NOT NULL DEFAULT ''"),
            ("ot_enabled", f"{flag} NOT NULL DEFAULT 0"),
            ("ot_min_minutes", "INT NOT NULL DEFAULT 30"),
            ("ot_max_minutes", "INT NOT NULL DEFAULT 0"),
            ("ot_after_minutes", "INT NOT NULL DEFAULT 0"),
            ("ot_before_shift", f"{flag} NOT NULL DEFAULT 0"),
            ("full_day_minutes", "INT NOT NULL DEFAULT 360"),
        ],
        "tt_attendance_day": [
            ("overtime_minutes", "INT NOT NULL DEFAULT 0"),
            ("approved_overtime_minutes", "INT NOT NULL DEFAULT 0"),
        ],
    }
    with bind.begin() as connection:
        for table, additions in wanted.items():
            if table not in tables:
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in additions:
                if name in existing:
                    continue
                keyword = "ADD" if dialect == "mssql" else "ADD COLUMN"
                connection.execute(text(f"ALTER TABLE {table} {keyword} {name} {ddl}"))
                # Preserve prior Half Day threshold (was Focus full-day min).
                if table == "tt_shift" and name == "full_day_minutes":
                    connection.execute(
                        text(
                            "UPDATE tt_shift SET full_day_minutes = half_day_minutes "
                            "WHERE half_day_minutes > 0"
                        )
                    )


def _ensure_ticket_leave_columns(bind: Any) -> None:
    """Add round-trip leave window columns on existing tickets tables."""
    inspector = inspect(bind)
    if "tickets" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("tickets")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("leave_start_date", "DATE NULL"),
        ("leave_end_date", "DATE NULL"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE tickets ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE tickets ADD COLUMN {name} {ddl}"))


def _ensure_leave_return_outcome_column(bind: Any) -> None:
    """Additive: leave_returns.outcome (returned | cancelled) for employee-cancel disposition."""
    inspector = inspect(bind)
    if "leave_returns" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("leave_returns")}
    if "outcome" in existing:
        return
    keyword = "ADD" if bind.dialect.name == "mssql" else "ADD COLUMN"
    # Default returned so historical rows stay “back from leave”.
    ddl = "VARCHAR(20) NOT NULL DEFAULT 'returned'"
    with bind.begin() as connection:
        connection.execute(text(f"ALTER TABLE leave_returns {keyword} outcome {ddl}"))


def _ensure_loan_repayment_columns(bind: Any) -> None:
    """Add the repayment basis (tenure vs fixed EMI) column on existing loans tables."""
    inspector = inspect(bind)
    if "loans" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("loans")}
    if "repayment_basis" in existing:
        return
    keyword = "ADD" if bind.dialect.name == "mssql" else "ADD COLUMN"
    with bind.begin() as connection:
        connection.execute(text(f"ALTER TABLE loans {keyword} repayment_basis VARCHAR(12) NULL"))


def _ensure_user_iam_columns(bind: Any) -> None:
    """Add IAM security / company columns on existing users tables."""
    inspector = inspect(bind)
    if "users" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("users")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("last_login_at", "DATETIME NULL" if dialect != "mssql" else "DATETIMEOFFSET NULL"),
        (
            "failed_login_count",
            "INTEGER NOT NULL DEFAULT 0" if dialect != "mssql" else "INT NOT NULL DEFAULT 0",
        ),
        ("locked_until", "DATETIME NULL" if dialect != "mssql" else "DATETIMEOFFSET NULL"),
        (
            "must_change_password",
            "BOOLEAN NOT NULL DEFAULT 0"
            if dialect != "mssql"
            else "BIT NOT NULL DEFAULT 0",
        ),
        ("company_id", "VARCHAR(36) NULL"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE users ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))


def _ensure_role_acl_columns(bind: Any) -> None:
    """Add screen/report ACL JSON columns on role_definitions."""
    inspector = inspect(bind)
    if "role_definitions" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("role_definitions")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("screen_acl", "NVARCHAR(MAX) NULL" if dialect == "mssql" else "TEXT"),
        ("report_acl", "NVARCHAR(MAX) NULL" if dialect == "mssql" else "TEXT"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE role_definitions ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE role_definitions ADD COLUMN {name} {ddl}"))


def _ensure_ess_request_columns(bind: Any) -> None:
    """Add leave window, return trip and ticket link columns on existing ess_requests."""
    inspector = inspect(bind)
    if "ess_requests" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("ess_requests")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("trip_type", "VARCHAR(12) NULL"),
        ("return_date", "DATE NULL"),
        ("leave_start_date", "DATE NULL"),
        ("leave_end_date", "DATE NULL"),
        ("ticket_id", "VARCHAR(36) NULL"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE ess_requests ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE ess_requests ADD COLUMN {name} {ddl}"))


_ESS_FIELDS = (
    "id",
    "employee_id",
    "request_type",
    "trip_type",
    "travel_date",
    "return_date",
    "leave_start_date",
    "leave_end_date",
    "origin_code",
    "destination_code",
    "status",
    "notes",
    "ticket_id",
    "version",
    "created_at",
)


def _ess_request_rows(session: Session, items: list[EssRequestRow]) -> list[dict[str, Any]]:
    """ESS requests with employee name/code, inclusive leave days and the linked ticket."""
    employee_ids = {item.employee_id for item in items}
    ticket_ids = {item.ticket_id for item in items if item.ticket_id}
    employees = (
        {e.id: e for e in session.scalars(select(EmployeeRow).where(EmployeeRow.id.in_(employee_ids)))}
        if employee_ids
        else {}
    )
    tickets = (
        {
            t.id: t
            for t in session.scalars(
                select(TicketRow).where(TicketRow.id.in_(ticket_ids), TicketRow.deleted_at.is_(None))
            )
        }
        if ticket_ids
        else {}
    )
    rows: list[dict[str, Any]] = []
    for item in items:
        employee = employees.get(item.employee_id)
        ticket = tickets.get(item.ticket_id) if item.ticket_id else None
        leave_days = (
            (item.leave_end_date - item.leave_start_date).days + 1
            if item.leave_start_date is not None and item.leave_end_date is not None
            else None
        )
        rows.append(
            {
                **_row(item, *_ESS_FIELDS),
                "trip_type": item.trip_type or "ROUND_TRIP",
                "employee_name": employee.full_name if employee else None,
                "employee_code": employee.code if employee else None,
                "employee_whatsapp_on_file": bool(
                    employee is not None and _parse_whatsapp_recipients(employee.whatsapp_mobile or "")
                ),
                "leave_days": leave_days,
                "ticket_code": ticket.ticket_code if ticket else None,
                "ticket_status": ticket.status if ticket else None,
            }
        )
    return rows


def _ess_approver_numbers(session: Session, employee: EmployeeRow) -> list[str]:
    """Approver audience for ESS — Reporting-to from Employee Master first.

    Reporting manager WhatsApp always comes from the officer's employee master
    row. Settings HR / MD / org-manager lists remain additional recipients.
    """
    from airfare_management.application.allocation_whatsapp import load_wa_distribution

    distribution = load_wa_distribution(session, company_id=employee.company_id)
    officer = _resolve_reporting_officer_row(session, employee)
    officer_nums = _parse_whatsapp_recipients(
        getattr(officer, "whatsapp_mobile", "") or "" if officer is not None else ""
    )
    return _parse_whatsapp_recipients(
        officer_nums,
        list(distribution.managers),
        list(distribution.hr),
        list(distribution.md),
    )


def _ticket_edit_has_changes(
    item: TicketRow,
    payload: "TicketUpdate",
    *,
    drawn: Decimal,
) -> bool:
    """True when persisted ticket fields differ from the PUT payload (CR: no WA on no-op)."""
    handling = payload.excess_handling
    if handling == "LOAN":
        handling = "CONVERT_TO_LOAN"
    item_handling = (item.excess_handling or "SELF_PAID").upper()
    if item_handling == "LOAN":
        item_handling = "CONVERT_TO_LOAN"
    pairs: list[tuple[Any, Any]] = [
        (item.travel_date, payload.travel_date),
        ((item.origin_code or "").upper(), payload.origin_code.upper()),
        ((item.destination_code or "").upper(), payload.destination_code.upper()),
        (item.ticket_cost, payload.ticket_cost),
        (item.entitlement, drawn),
        (item_handling, handling),
        ((item.notes or "").strip(), (payload.notes or "").strip()),
        (item.leave_start_date, payload.leave_start_date),
        (item.leave_end_date, payload.leave_end_date),
        (item.tenure_months, payload.tenure_months),
    ]
    return any(left != right for left, right in pairs)


def _ess_dmy(value: date | None) -> str:
    return value.strftime("%d-%m-%Y") if value else ""


def _ess_whatsapp_text(
    item: EssRequestRow,
    employee: EmployeeRow | None,
    event: str,
    *,
    reason: str = "",
    ticket: TicketRow | None = None,
    changes: str = "",
) -> str:
    """Very short utility copy (Meta utility guidance: specific, non-promotional,
    well under ~512 chars). One or two lines: who, what happened, refs."""
    code = employee.code if employee else "?"
    kind = item.request_type.title()
    leave = ""
    if item.leave_start_date and item.leave_end_date:
        days = (item.leave_end_date - item.leave_start_date).days + 1
        leave = (
            f" Leave {_ess_dmy(item.leave_start_date)}→{_ess_dmy(item.leave_end_date)}"
            f" ({days}d)."
        )
    route = ""
    if item.request_type != "loan" and item.origin_code and item.destination_code:
        route = f" {item.origin_code}→{item.destination_code}."
    ticket_code = ticket.ticket_code if ticket is not None and ticket.ticket_code else ""
    why = f" Reason: {reason}." if reason else ""
    delta = f" Changed: {changes}." if changes else ""
    text = {
        "submitted": f"ESS {kind} from {code} awaiting approval.{leave}{route}",
        "approved": f"ESS {kind} approved for {code}.{leave} HR will book the ticket.",
        "updated": f"ESS {kind} from {code} changed, awaiting approval.{delta}{leave}{route}",
        "withdrawn": f"ESS {kind} from {code} withdrawn.{why}",
        "employee_updated": f"Your ESS {kind} was changed by HR.{delta}",
        "cancelled": f"Your ESS {kind} was cancelled by HR.{why}",
        "rejected": f"ESS {kind} for {code} not approved.{why}",
        "allocated": f"Ticket {ticket_code} issued for {code}." if ticket_code else "",
        "paid": f"Ticket {ticket_code} paid. ESS closed." if ticket_code else "",
    }.get(event, "")
    if not text:
        text = f"ESS {kind} {event} for {code}."
    return " ".join(text.split())


def _notify_ess_whatsapp(
    session: Session,
    item: EssRequestRow,
    event: str,
    *,
    reason: str = "",
    ticket: TicketRow | None = None,
    changes: str = "",
) -> dict[str, Any]:
    """WhatsApp is the notification layer; the ESS row stays the system of record."""
    employee = session.get(EmployeeRow, item.employee_id)
    audience = "approver" if event in {"submitted", "updated", "withdrawn"} else "employee"
    if employee is None:
        return {"sent": False, "skipped": "no_employee", "audience": audience}
    numbers = (
        _ess_approver_numbers(session, employee)
        if audience == "approver"
        else _parse_whatsapp_recipients(employee.whatsapp_mobile or "")
    )
    if not numbers:
        return {"sent": False, "skipped": "no_number", "audience": audience}
    try:
        result = _fanout_whatsapp_pdf(
            recipients=numbers,
            text=_ess_whatsapp_text(
                item, employee, event, reason=reason, ticket=ticket, changes=changes
            ),
            caption="",
            pdf_bytes=None,
            filename="",
            external_id=str(item.id),
            purpose=f"ess_{event}",
            event_detail={"ess_request_id": str(item.id), "event": event},
        )
    except Exception as exc:  # noqa: BLE001 - never fail the workflow on a notice
        LOGGER.warning("ess_whatsapp_failed", extra={"event": event, "error": str(exc)[:200]})
        result = {"sent": False, "error": str(exc)[:200]}
    return {**result, "audience": audience}


def _assert_no_ess_overlap(
    session: Session,
    employee_id: UUID | str,
    start: date | None,
    end: date | None,
    *,
    exclude_id: str | None = None,
) -> None:
    """One live (not rejected) leave window per employee per day."""
    if start is None or end is None:
        return
    query = select(EssRequestRow).where(
        EssRequestRow.employee_id == employee_id,
        EssRequestRow.deleted_at.is_(None),
        EssRequestRow.status != "rejected",
        EssRequestRow.leave_start_date <= end,
        EssRequestRow.leave_end_date >= start,
    )
    if exclude_id is not None:
        query = query.where(EssRequestRow.id != exclude_id)
    clash = session.scalar(query)
    if clash is not None:
        raise DomainError(
            "ess_leave_overlap",
            "This employee already has a leave request from "
            f"{_ess_dmy(clash.leave_start_date)} to {_ess_dmy(clash.leave_end_date)} "
            f"({clash.status}). Change the dates or reject the other request first.",
        )


def _ess_claim_version(session: Session, item: EssRequestRow, expected: int) -> None:
    """Row compare-and-swap: of two concurrent writers the first wins, the second gets stale_version."""
    table = EssRequestRow.__table__
    result = session.execute(
        update(table)
        .where(table.c.id == item.id, table.c.version == expected)
        .values(version=expected + 1)
    )
    if result.rowcount != 1:
        raise DomainError(
            "stale_version", "The request was modified by another user. Reload and try again."
        )
    set_committed_value(item, "version", expected + 1)


def _ess_append_note(item: EssRequestRow, line: str) -> None:
    item.notes = "\n".join(part for part in [item.notes or "", line] if part)[-4000:]


_ESS_HISTORY_LINE = re.compile(
    r"^(?:Approved|Rejected|Paid|Deleted|Edited|Edited after approval|Notes edited) "
    r"by .+? on \d{2}-\d{2}-\d{4}\b"
)


def _ess_one_line(value: str) -> str:
    return " ".join((value or "").split())


def _ess_split_notes(notes: str | None) -> tuple[str, list[str]]:
    """Typed notes vs the system history lines (who approved, edited or deleted, and why)."""
    typed: list[str] = []
    history: list[str] = []
    for line in (notes or "").splitlines():
        (history if _ESS_HISTORY_LINE.match(line) else typed).append(line)
    return "\n".join(typed).strip(), history


def _ess_typed_notes(notes: str | None) -> str:
    """Typed notes can neither remove nor forge history lines."""
    return _ess_split_notes(notes)[0]


def _ess_change_summary(item: EssRequestRow, new: dict[str, Any]) -> str:
    def leave(start: date | None, end: date | None) -> str:
        return f"{_ess_dmy(start)} to {_ess_dmy(end)}" if start and end else "none"

    def trip(value: str | None) -> str:
        return "one-way" if value == "ONE_WAY" else "return"

    pairs = [
        ("type", item.request_type, new["request_type"]),
        (
            "leave",
            leave(item.leave_start_date, item.leave_end_date),
            leave(new["leave_start_date"], new["leave_end_date"]),
        ),
        ("trip", trip(item.trip_type), trip(new["trip_type"])),
        ("departure", _ess_dmy(item.travel_date), _ess_dmy(new["travel_date"])),
        ("return", _ess_dmy(item.return_date) or "none", _ess_dmy(new["return_date"]) or "none"),
        (
            "route",
            f"{item.origin_code}-{item.destination_code}",
            f"{new['origin_code']}-{new['destination_code']}",
        ),
    ]
    return "; ".join(f"{label} was {old}, now {now}" for label, old, now in pairs if old != now)


def _sync_ess_for_ticket(
    session: Session, ticket_id: str, *, paid: bool = False, released: bool = False
) -> None:
    """Keep the ESS request that produced a ticket in step with the ticket."""
    for request in list(
        session.scalars(
            select(EssRequestRow).where(
                EssRequestRow.ticket_id == ticket_id, EssRequestRow.deleted_at.is_(None)
            )
        )
    ):
        if released and request.status == "allocated":
            _ess_claim_version(session, request, request.version)
            request.status = "approved"
            request.ticket_id = None
        elif paid and request.status == "allocated":
            _ess_claim_version(session, request, request.version)
            request.status = "paid"
            _notify_ess_whatsapp(session, request, "paid", ticket=session.get(TicketRow, ticket_id))


def _ensure_commission_voucher_columns(bind: Any) -> None:
    """Add the voucher FK on existing commission_lines tables (runtime ensure)."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "commission_lines" not in tables:
        return
    existing = {column["name"] for column in inspector.get_columns("commission_lines")}
    dialect = bind.dialect.name
    with bind.begin() as connection:
        if "voucher_id" not in existing:
            if dialect == "mssql":
                connection.execute(
                    text("ALTER TABLE commission_lines ADD voucher_id VARCHAR(36) NULL")
                )
            else:
                connection.execute(
                    text(
                        "ALTER TABLE commission_lines ADD COLUMN voucher_id VARCHAR(36) NULL"
                    )
                )
        if "line_no" not in existing:
            if dialect == "mssql":
                connection.execute(
                    text(
                        "ALTER TABLE commission_lines ADD line_no INT NOT NULL "
                        "CONSTRAINT df_commission_lines_line_no DEFAULT 0"
                    )
                )
            else:
                connection.execute(
                    text(
                        "ALTER TABLE commission_lines ADD COLUMN line_no INTEGER "
                        "NOT NULL DEFAULT 0"
                    )
                )
        if dialect == "mssql" and "commission_vouchers" in tables:
            fk_names = {
                fk["name"]
                for fk in inspector.get_foreign_keys("commission_lines")
                if fk.get("name")
            }
            index_names = {
                idx["name"] for idx in inspector.get_indexes("commission_lines")
            }
            if "ix_commission_lines_voucher_id" not in index_names:
                connection.execute(
                    text(
                        "CREATE INDEX ix_commission_lines_voucher_id "
                        "ON commission_lines (voucher_id)"
                    )
                )
            if "fk_commission_lines_voucher" not in fk_names:
                connection.execute(
                    text(
                        "ALTER TABLE commission_lines ADD CONSTRAINT "
                        "fk_commission_lines_voucher FOREIGN KEY (voucher_id) "
                        "REFERENCES commission_vouchers (id)"
                    )
                )


def _ensure_document_hr_columns(bind: Any) -> None:
    """Add Focus-inspired HR voucher columns on existing documents tables."""
    inspector = inspect(bind)
    if "documents" not in inspector.get_table_names():
        return
    existing = {column["name"] for column in inspector.get_columns("documents")}
    dialect = bind.dialect.name
    additions: list[tuple[str, str]] = [
        ("voucher_no", "VARCHAR(40) NULL"),
        ("document_date", "DATE NULL"),
        ("joining_date", "DATE NULL"),
        ("narration", "NVARCHAR(MAX) NULL" if dialect == "mssql" else "TEXT NULL"),
        ("employee_name_arabic", "VARCHAR(200) NULL"),
        ("cpr_no", "VARCHAR(40) NULL"),
        ("nature_of_employment", "VARCHAR(120) NULL"),
        ("basic_salary", "DECIMAL(19,4) NULL"),
        ("hra", "DECIMAL(19,4) NULL"),
        ("petrol_allowance", "DECIMAL(19,4) NULL"),
        ("car_allowance", "DECIMAL(19,4) NULL"),
        ("special_duty_allowance", "DECIMAL(19,4) NULL"),
        ("net_amount", "DECIMAL(19,4) NULL"),
        (
            "traveling_airfare",
            "BIT NOT NULL DEFAULT 0" if dialect == "mssql" else "BOOLEAN NOT NULL DEFAULT 0",
        ),
        ("additional_details", "NVARCHAR(MAX) NULL" if dialect == "mssql" else "TEXT NULL"),
        ("address_villa", "VARCHAR(120) NULL"),
        ("address_street", "VARCHAR(120) NULL"),
        ("address_block", "VARCHAR(40) NULL"),
        ("company_id", "VARCHAR(36) NULL"),
    ]
    with bind.begin() as connection:
        for name, ddl in additions:
            if name in existing:
                continue
            if dialect == "mssql":
                connection.execute(text(f"ALTER TABLE documents ADD {name} {ddl}"))
            else:
                connection.execute(text(f"ALTER TABLE documents ADD COLUMN {name} {ddl}"))
        if "voucher_no" not in existing or dialect == "mssql":
            # Best-effort unique index; ignore if already present.
            try:
                if dialect == "mssql":
                    connection.execute(
                        text(
                            "IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ux_documents_voucher_no') "
                            "CREATE UNIQUE INDEX ux_documents_voucher_no ON documents(voucher_no) "
                            "WHERE voucher_no IS NOT NULL"
                        )
                    )
                else:
                    connection.execute(
                        text(
                            "CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_voucher_no "
                            "ON documents(voucher_no)"
                        )
                    )
            except Exception:  # noqa: BLE001
                pass
        # Offer/contract vouchers may exist before Employee Master — allow NULL.
        # MSSQL refuses ALTER when a FK is present; drop/recreate the employee_id FK.
        try:
            if dialect == "mssql":
                fk_rows = connection.execute(
                    text(
                        """
                        SELECT fk.name AS fk_name
                        FROM sys.foreign_keys fk
                        JOIN sys.foreign_key_columns fkc
                          ON fkc.constraint_object_id = fk.object_id
                        JOIN sys.columns col
                          ON col.object_id = fkc.parent_object_id
                         AND col.column_id = fkc.parent_column_id
                        WHERE fk.parent_object_id = OBJECT_ID(N'dbo.documents')
                          AND col.name = N'employee_id'
                        """
                    )
                ).fetchall()
                for (fk_name,) in fk_rows:
                    connection.execute(text(f"ALTER TABLE documents DROP CONSTRAINT [{fk_name}]"))
                connection.execute(
                    text("ALTER TABLE documents ALTER COLUMN employee_id UNIQUEIDENTIFIER NULL")
                )
                for (fk_name,) in fk_rows:
                    connection.execute(
                        text(
                            f"IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'{fk_name}') "
                            f"ALTER TABLE documents ADD CONSTRAINT [{fk_name}] "
                            f"FOREIGN KEY (employee_id) REFERENCES employees(id)"
                        )
                    )
        except Exception:  # noqa: BLE001
            pass


def _ensure_hr_lifecycle_tables(bind: Any) -> None:
    """Additive: widen documents.kind + create form/template tables (checkfirst)."""
    inspector = inspect(bind)
    dialect = bind.dialect.name
    with bind.begin() as connection:
        if "documents" in inspector.get_table_names():
            try:
                if dialect == "mssql":
                    connection.execute(
                        text(
                            "IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = "
                            "OBJECT_ID(N'dbo.documents') AND name = N'kind' AND max_length < 80) "
                            "ALTER TABLE documents ALTER COLUMN kind VARCHAR(40) NOT NULL"
                        )
                    )
            except Exception:  # noqa: BLE001
                pass
    HrFormDefinitionRow.__table__.create(bind=bind, checkfirst=True)
    HrDocTemplateRow.__table__.create(bind=bind, checkfirst=True)


def _first_of_next_month(anchor: date) -> date:
    """Return the first calendar day of the month after *anchor*."""
    if anchor.month == 12:
        return date(anchor.year + 1, 1, 1)
    return date(anchor.year, anchor.month + 1, 1)


def _employee_has_open_loan(session: Session, employee_id: UUID) -> bool:
    """True when the employee has any active loan with a remaining balance."""
    return (
        session.scalar(
            select(func.count())
            .select_from(LoanRow)
            .where(
                LoanRow.employee_id == employee_id,
                LoanRow.deleted_at.is_(None),
                LoanRow.status == "active",
                LoanRow.outstanding > 0,
            )
        )
        or 0
    ) > 0


def _assert_unlocked(session: Session, created_at: datetime | None, entity: str) -> None:
    """Enforce the transaction lock period from global preferences."""
    settings = load_policy(session)
    if settings.transaction_lock_days <= 0 or created_at is None:
        return
    age = datetime.now(UTC) - (
        created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
    )
    if age.days >= settings.transaction_lock_days:
        raise DomainError(
            "transaction_locked",
            f"{entity} older than {settings.transaction_lock_days} days cannot be modified.",
        )


def _require_active_employee(session: Session, employee_id: UUID) -> EmployeeRow:
    """Raise when the employee is missing or soft-deleted."""
    emp = session.scalar(
        select(EmployeeRow).where(
            EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
        )
    )
    if emp is None:
        raise DomainError("not_found", "Active employee not found.")
    return emp


ALLOWED_ATTACHMENT_TYPES = {"application/pdf", "image/jpeg", "image/png"}
# The declared type must match the file's own signature so a renamed HTML/script file
# can never be stored (and later previewed) as a PDF or image.
ATTACHMENT_SIGNATURES = {
    "application/pdf": (b"%PDF-",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
}
# Client upload whitelist — system A4 slips (entity_type=ticket) are created only by the issuer.
UPLOADABLE_ATTACHMENT_TYPES = {"ticket_receipt", "leave_settlement"}
# Generated A4 allocation slips are system records; only uploaded Ticket/Leave docs may be removed.
REMOVABLE_ATTACHMENT_TYPES = {"ticket_receipt", "leave_settlement"}
# Merge order after the freshly rendered slip; the stored A4 snapshot ("ticket") would duplicate it.
MERGED_DOCUMENT_LABELS = {
    "ticket_receipt": "Ticket document",
    "leave_settlement": "Leave settlement",
}


def _latest_mergeable_attachments(
    session: Session, ticket_id: str
) -> list[AttachmentRow]:
    """Latest non-deleted ticket_receipt + leave_settlement (one each), merge order."""
    rows = list(
        session.scalars(
            select(AttachmentRow)
            .where(
                AttachmentRow.entity_id == str(ticket_id),
                AttachmentRow.deleted_at.is_(None),
                AttachmentRow.entity_type.in_(tuple(MERGED_DOCUMENT_LABELS)),
            )
            .order_by(AttachmentRow.created_at.desc(), AttachmentRow.id.desc())
        )
    )
    picked: dict[str, AttachmentRow] = {}
    for row in rows:
        if row.entity_type not in picked:
            picked[row.entity_type] = row
    return [picked[kind] for kind in MERGED_DOCUMENT_LABELS if kind in picked]


def _allocation_merge_parts(
    session: Session,
    attachment_root: Path,
    ticket_id: str,
    *,
    slip: bytes,
    code: str,
    include_slip: bool = True,
    include_ticket_doc: bool = True,
    include_leave_doc: bool = True,
) -> tuple[list[MergePart], list[str]]:
    """Slip + latest uploads with resolvable bytes; returns (parts, missing_names)."""
    parts: list[MergePart] = []
    if include_slip and slip:
        parts.append(
            MergePart(
                "Allocation slip",
                f"airfare-allocation-{code}.pdf",
                "application/pdf",
                slip,
            )
        )
    missing: list[str] = []
    allow = {
        "ticket_receipt": include_ticket_doc,
        "leave_settlement": include_leave_doc,
    }
    for row in _latest_mergeable_attachments(session, str(ticket_id)):
        if not allow.get(row.entity_type, False):
            continue
        label = MERGED_DOCUMENT_LABELS[row.entity_type]
        name = row.original_name or f"{row.entity_type}.bin"
        payload = _attachment_payload_bytes(row, attachment_root)
        if not payload:
            missing.append(name)
            parts.append(MergePart(label, name, "application/pdf", b""))
            continue
        ctype = sniff_content_type(payload, row.content_type)
        parts.append(MergePart(label, name, ctype, payload))
    return parts, missing


def _commit_employee_import(session: Session, payload: EmployeeImportCommit) -> dict[str, Any]:
    """Persist selected employee import rows after validation (insert or upsert).

    Same Excel also upserts Lookups (departments, designations, nationalities,
    pay groups, sub sections, repair centers) before writing employees, then
    canonicalizes those columns to lookup codes. Company names from Focus Soft
    are resolved or auto-created as company masters.
    """
    selected = [row for row in payload.rows if row.selected]
    if not selected:
        raise DomainError("no_rows_selected", "Select at least one valid row to import.")
    companies_created = 0
    resolved_records: list[dict[str, Any]] = []
    for row in selected:
        raw = row.model_dump() | {"_row": row.row}
        before = _find_company_by_ref(session, str(raw.get("company_id") or ""))
        company_id, err = _ensure_company_from_import_ref(
            session, str(raw.get("company_id") or ""), create=True
        )
        if err or not company_id:
            raise DomainError(
                "invalid_import_rows",
                err or f"Could not resolve company for employee {raw.get('code')}.",
            )
        if before is None and not is_company_id(str(row.company_id)):
            companies_created += 1
        raw["company_id"] = company_id
        resolved_records.append(raw)

    preview = _preview_employee_import(session, resolved_records)
    if any(row["severity"] != "READY" for row in preview):
        raise DomainError("invalid_import_rows", "One or more selected rows failed validation.")
    lookup_plan = _plan_lookups_from_employee_records(session, resolved_records)
    lookup_counts = _apply_lookup_proposals(
        session, [item for item in lookup_plan if item.get("action") in {"INSERT", "UPDATE"}]
    )
    action_by_row = {int(item["row"]): item.get("action") for item in preview}
    now = datetime.now(UTC)
    imported = 0
    updated = 0
    for raw in resolved_records:
        fields = _canonicalize_employee_lookup_fields(
            session,
            {
                key: value
                for key, value in raw.items()
                if key not in {"row", "selected", "_row"}
            },
        )
        fields["company_id"] = str(fields["company_id"])
        action = action_by_row.get(int(raw["_row"])) or "INSERT"
        existing = session.scalar(
            select(EmployeeRow)
            .where(
                EmployeeRow.company_id == fields["company_id"],
                func.lower(EmployeeRow.code) == fields["code"].casefold(),
            )
            .order_by(
                case((EmployeeRow.deleted_at.is_(None), 0), else_=1),
                EmployeeRow.updated_at.desc(),
            )
        )
        # Cross-company unique code: update the sole existing employee when Excel company was remapped.
        if existing is None:
            code_matches = list(
                session.scalars(
                    select(EmployeeRow).where(
                        func.lower(EmployeeRow.code) == fields["code"].casefold(),
                        EmployeeRow.deleted_at.is_(None),
                    )
                )
            )
            if len(code_matches) == 1:
                existing = code_matches[0]
                action = "UPDATE"
        if action == "UPDATE" or existing is not None:
            if existing is None:
                raise DomainError(
                    "invalid_import_rows",
                    f"Employee {fields['code']} marked UPDATE but not found.",
                )
            for key, value in fields.items():
                setattr(existing, key, value)
            existing.active = True
            existing.deleted_at = None
            existing.updated_at = now
            existing.version += 1
            updated += 1
        else:
            session.add(
                EmployeeRow(
                    id=uuid4(),
                    active=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                    deleted_at=None,
                    **fields,
                )
            )
            imported += 1
    return {
        "imported": imported,
        "updated": updated,
        "committed": True,
        "companies_created": companies_created,
        **lookup_counts,
        "lookups": [item for item in lookup_plan if item.get("action") != "UNCHANGED"],
    }


def _commit_opening_balance_import(
    session: Session, payload: OpeningBalanceImportCommit
) -> dict[str, Any]:
    """Persist selected opening-balance import rows after validation."""
    selected = [row for row in payload.rows if row.selected]
    if not selected:
        raise DomainError("no_rows_selected", "Select at least one valid row to import.")
    preview = _preview_opening_balance_import(
        session,
        [
            {
                "_row": row.row,
                "employee_code": row.employee_code,
                "balance_year": row.balance_year,
                "opening_days": row.opening_days,
                "paid_days": row.paid_days,
                "opening_amount": row.opening_amount,
                "maximum_payout": row.maximum_payout,
            }
            for row in selected
        ],
    )
    if any(row["severity"] != "READY" for row in preview):
        raise DomainError("invalid_import_rows", "One or more selected rows failed validation.")
    now = datetime.now(UTC)
    imported = 0
    updated = 0
    for row in selected:
        # Remove soft-deleted ghosts so import recreate does not hit unique conflicts.
        for stale in session.scalars(
            select(OpeningBalanceRow).where(
                OpeningBalanceRow.employee_id == row.employee_id,
                OpeningBalanceRow.balance_year == row.balance_year,
                OpeningBalanceRow.deleted_at.is_not(None),
            )
        ):
            session.delete(stale)
        existing = session.scalar(
            select(OpeningBalanceRow).where(
                OpeningBalanceRow.employee_id == row.employee_id,
                OpeningBalanceRow.balance_year == row.balance_year,
                OpeningBalanceRow.deleted_at.is_(None),
            )
        )
        values = {
            "opening_days": row.opening_days,
            "paid_days": row.paid_days,
            "opening_amount": row.opening_amount,
            "maximum_payout": row.maximum_payout,
        }
        if existing is None:
            session.add(
                OpeningBalanceRow(
                    id=str(uuid4()),
                    employee_id=row.employee_id,
                    balance_year=row.balance_year,
                    version=1,
                    created_at=now,
                    updated_at=now,
                    deleted_at=None,
                    **values,
                )
            )
            imported += 1
        else:
            for key, value in values.items():
                setattr(existing, key, value)
            existing.updated_at = now
            existing.version += 1
            updated += 1
    return {"imported": imported, "updated": updated, "committed": True}


def _ensure_nationality_lookups(session: Session) -> int:
    """Upsert missing ISO nationality / country alias rows without touching others."""
    now = datetime.now(UTC)
    created = 0
    for lookup_type, code, name in all_nationality_seed_rows():
        existing = session.scalar(
            select(LookupRow).where(
                LookupRow.lookup_type == lookup_type,
                func.upper(LookupRow.code) == code.upper(),
                LookupRow.deleted_at.is_(None),
            )
        )
        if existing is not None:
            continue
        session.add(
            LookupRow(
                lookup_type=lookup_type,
                code=code,
                name=name,
                active=True,
                version=1,
                created_at=now,
                updated_at=now,
                deleted_at=None,
            )
        )
        created += 1
    if created:
        session.flush()
    return created


def _seed_default_preferences(session: Session) -> int:
    """Restore global ATLAS cycle defaults when no live preference row exists."""
    created = 0
    all_defaults: list[tuple[str, Any]] = [
        *DEFAULT_PREFERENCES,
        *policy_default_rows(),
    ]
    seen: set[str] = set()
    for key, value in all_defaults:
        if key in seen:
            continue
        seen.add(key)
        existing = session.scalar(
            select(PreferenceRow).where(
                PreferenceRow.scope_type == "global",
                PreferenceRow.scope_id == "",
                PreferenceRow.preference_key == key,
                PreferenceRow.deleted_at.is_(None),
            )
        )
        if existing is None:
            session.add(
                PreferenceRow(
                    scope_type="global",
                    scope_id="",
                    preference_key=key,
                    value=value,
                    is_locked=False,
                )
            )
            created += 1
        elif key in {"global_company_preference_days", "airfare_rate_days"} and str(
            existing.value
        ) in {"365", "365.0"}:
            existing.value = "60"
            existing.version += 1
    return created


def _erase_operational_data(session: Session) -> dict[str, int]:
    """Permanently remove transactional airfare data; keep users, companies, and lookups."""
    counts: dict[str, int] = {}
    unlinked = session.execute(
        update(UserRow).values(employee_id=None).where(UserRow.employee_id.is_not(None))
    )
    counts["users_unlinked"] = int(unlinked.rowcount or 0)
    for model in (
        LoanPaymentRow,
        LoanInstallmentRow,
        LoanRow,
        TicketRow,
        OpeningBalanceRow,
        EssRequestRow,
        DocumentRow,
        EntitlementRateRow,
        AttachmentRow,
        PreferenceRow,
        EmployeeRow,
    ):
        result = session.execute(delete(model))
        counts[model.__tablename__] = int(result.rowcount or 0)
    revoked = session.execute(
        delete(RefreshTokenRow).where(RefreshTokenRow.revoked_at.is_(None))
    )
    counts["refresh_tokens"] = int(revoked.rowcount or 0)
    # Bulk deletes bypass ORM audit events, so record the erasure explicitly.
    session.add(
        AuditRow(
            occurred_at=datetime.now(UTC),
            actor_id=actor_context.get(),
            correlation_id=correlation_context.get(),
            ip_address=ip_context.get(),
            action="erase",
            entity_type="OperationalData",
            entity_id="all",
            changes={key: {"old": value, "new": 0} for key, value in counts.items()},
        )
    )
    return counts


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the fully wired API application."""
    config = settings or get_settings()
    configure_logging(config)
    sessions = create_session_factory(config)
    engine = sessions.bind_engine
    web_root = Path(__file__).resolve().parents[1] / "interface" / "web_dist"
    _next_root = Path(__file__).resolve().parents[1] / "interface" / "web_dist_next"
    if (_next_root / "index.html").is_file():
        web_root = _next_root
    if config.environment == "test":
        Base.metadata.create_all(engine)
    else:
        ReportTemplateRow.__table__.create(bind=engine, checkfirst=True)
        AiAgentAuditRow.__table__.create(bind=engine, checkfirst=True)
        AiRepairLogRow.__table__.create(bind=engine, checkfirst=True)
        CommissionVoucherRow.__table__.create(bind=engine, checkfirst=True)
        CommissionLineRow.__table__.create(bind=engine, checkfirst=True)
        LeaveReturnRow.__table__.create(bind=engine, checkfirst=True)
        for ops_row in (
            WaOutboxRow,
            WaEventLogRow,
            WaNonceRow,
            WaUsedTokenRow,
            TtFailureKbRow,
            AiHelpChunkRow,
            RoleDefinitionRow,
        ):
            ops_row.__table__.create(bind=engine, checkfirst=True)
    _ensure_employee_hcm_columns(engine)
    _ensure_document_hr_columns(engine)
    _ensure_hr_lifecycle_tables(engine)
    _ensure_company_profile_columns(engine)
    _ensure_tt_alert_settings_columns(engine)
    _ensure_tt_workplace_tables(engine)
    _ensure_tt_shift_columns(engine)
    _ensure_hrms_tables(engine)
    _ensure_payroll_tables(engine)
    _ensure_ticket_leave_columns(engine)
    _ensure_leave_return_outcome_column(engine)
    _ensure_loan_repayment_columns(engine)
    _ensure_ess_request_columns(engine)
    _ensure_commission_voucher_columns(engine)
    _ensure_user_iam_columns(engine)
    _ensure_role_acl_columns(engine)
    attachment_root = Path(config.attachment_root).resolve()
    attachment_root.mkdir(parents=True, exist_ok=True)
    branding_root = attachment_root / "branding"
    branding_root.mkdir(parents=True, exist_ok=True)
    preference_cache = EpochPreferenceCache()

    if inspect(engine).has_table("users"):
        with sessions.begin() as session:
            try:
                remap_legacy_default_company_id(session)
            except Exception:
                LOGGER.exception("company_id short remap failed (non-fatal)")
            if session.get(CompanyRow, DEFAULT_COMPANY_ID) is None:
                session.add(
                    CompanyRow(
                        id=DEFAULT_COMPANY_ID,
                        code="DEFAULT",
                        name="Atlas Aluminum",
                        currency="BHD",
                    )
                )
            else:
                existing = session.get(CompanyRow, DEFAULT_COMPANY_ID)
                if existing is not None and existing.name.strip().lower() in {
                    "default company",
                    "default",
                }:
                    existing.name = "Atlas Aluminum"
                if existing is not None and (existing.currency or "").upper() != "BHD":
                    existing.currency = "BHD"
            # Application standard currency is Bahraini Dinar (BHD).
            for company in session.scalars(select(CompanyRow)).all():
                if (company.currency or "").upper() != "BHD":
                    company.currency = "BHD"
            try:
                from airfare_management.ai_agent.product_knowledge import (
                    ensure_product_knowledge_learned,
                )

                ensure_product_knowledge_learned(session, actor="system")
            except Exception:
                # Learning store may be unavailable during early boot; never block API.
                pass
            if (
                session.scalar(
                    select(UserRow).where(UserRow.username == config.bootstrap_admin_username)
                )
                is None
            ):
                session.add(
                    UserRow(
                        username=config.bootstrap_admin_username,
                        password_hash=hash_password(config.bootstrap_admin_password),
                        display_name="System Administrator",
                        roles=[
                            "SYSTEM_ADMIN",
                            "HR_MANAGER",
                            "FINANCE_MANAGER",
                            "admin",
                            "hr",
                            "manager",
                            "finance",
                            "auditor",
                        ],
                    )
                )
            if config.environment != "test":
                if session.scalar(select(func.count()).select_from(LookupRow)) == 0:
                    now = datetime.now(UTC)
                    for lookup_type, code, name in DEFAULT_LOOKUPS:
                        session.add(
                            LookupRow(
                                lookup_type=lookup_type,
                                code=code,
                                name=name,
                                active=True,
                                created_at=now,
                                updated_at=now,
                            )
                        )
                else:
                    _ensure_nationality_lookups(session)
                _seed_default_preferences(session)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        LOGGER.info("api_started", extra={"environment": config.environment, "port": config.port})
        if config.environment != "test":
            routes = route_catalog(app)
            configure_system_sources(lambda session: build_system_sources(session, routes=routes))
            sync_help_library_background(
                sessions, doc_paths=config.ai_help_doc_paths, exclude=config.ai_help_exclude
            )
            if config.ai_semantic_enabled and config.ai_ollama_enabled:
                from airfare_management.ai_agent.help_ai_runtime import start_help_ai

                start_help_ai(
                    sessions,
                    base_url=config.ai_ollama_base_url,
                    chat_model=config.ai_ollama_model,
                    embed_model=config.ai_embed_model,
                    cache_dir=Path(config.attachment_root) / "ai-index",
                )
        if config.environment != "test" and config.tt_auto_sync_enabled:
            try:
                from airfare_management.application.tt_scheduler import start_tt_scheduler

                status = start_tt_scheduler(
                    enabled=True,
                    sync_interval_seconds=config.tt_auto_sync_seconds,
                    alert_interval_seconds=config.tt_auto_alert_seconds,
                )
                LOGGER.info("tt_scheduler_boot", extra=status)
            except Exception:  # noqa: BLE001
                LOGGER.exception("tt_scheduler_boot_failed")
        # Always resume company Auto sync / Auto WhatsApp that were left Running
        # (never stop on API restart — loop until user clicks Stop).
        if config.environment != "test":
            try:
                from airfare_management.application.tt_auto_jobs import resume_enabled_auto_jobs_on_boot

                resume = resume_enabled_auto_jobs_on_boot()
                LOGGER.info("tt_auto_jobs_boot", extra=resume)
            except Exception:  # noqa: BLE001
                LOGGER.exception("tt_auto_jobs_boot_failed")
        if (
            config.environment != "test"
            and config.evolution_enabled
            and config.evolution_keepalive_enabled
        ):
            try:
                from airfare_management.application.wa_keepalive import start_wa_keepalive

                wa_ka = start_wa_keepalive(
                    enabled=True,
                    interval_seconds=config.evolution_keepalive_seconds,
                )
                LOGGER.info("wa_keepalive_boot", extra=wa_ka)
            except Exception:  # noqa: BLE001
                LOGGER.exception("wa_keepalive_boot_failed")
        from airfare_management.mcp.mount import mcp_session_lifespan

        async with mcp_session_lifespan():
            try:
                yield
            finally:
                try:
                    from airfare_management.application.tt_scheduler import stop_tt_scheduler

                    stop_tt_scheduler()
                except Exception:  # noqa: BLE001
                    LOGGER.exception("tt_scheduler_stop_failed")
                try:
                    from airfare_management.application.wa_keepalive import stop_wa_keepalive

                    stop_wa_keepalive()
                except Exception:  # noqa: BLE001
                    LOGGER.exception("wa_keepalive_stop_failed")
                LOGGER.info("api_shutdown", extra={"port": config.port})
                engine.dispose()

    app = FastAPI(
        title="HCM Airfare Management API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if config.environment != "production" else None,
        redoc_url=None,
    )
    app.state.session_factory = sessions
    error_journal = ErrorJournal(
        None if config.environment == "test" else Path(config.error_journal_path)
    )
    app.state.error_journal = error_journal
    app.add_middleware(PrometheusMiddleware)
    if config.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "If-Match", "X-Correlation-ID"],
        )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_correlation_id = correlation_id(request.headers.get("X-Correlation-ID"))
        context_token = correlation_context.set(request_correlation_id)
        ip_token = ip_context.set(request.client.host if request.client else None)
        # Set on this task, not inside the route. A sync route runs on a worker
        # thread, and a ContextVar set there is gone by the time the session commits.
        actor_token = actor_context.set(None)
        session_token = session_context.set(None)
        authorization = request.headers.get("authorization") or ""
        if authorization.lower().startswith("bearer "):
            try:
                claims = decode_access_token(authorization[7:].strip(), config)
            except DomainError:
                claims = None
            if claims is not None and claims.get("sub"):
                actor_context.set(str(claims["sub"]))
            if claims is not None and claims.get("session_id"):
                session_context.set(str(claims["session_id"]))
        started = time.perf_counter()
        status = 500
        try:
            try:
                response = await call_next(request)
            except Exception as exc:
                LOGGER.exception("request_failed", extra={"path": request.url.path})
                request.state.error_info = ("server_error", f"{type(exc).__name__}: {exc}", [])
                response = _problem(
                    500,
                    "server_error",
                    "Unexpected server error. Quote the correlation id to support.",
                )
            status = response.status_code
            response.headers["X-Correlation-ID"] = request_correlation_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            return response
        finally:
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            LOGGER.info(
                "request_completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "status_ms": elapsed,
                },
            )
            if status >= 400:
                code, message, fields = getattr(request.state, "error_info", (None, None, None))
                route = request.scope.get("route")
                error_journal.record(
                    method=request.method,
                    path=request.url.path,
                    route=getattr(route, "path", None),
                    status=status,
                    duration_ms=elapsed,
                    correlation_id=request_correlation_id,
                    code=code,
                    message=message,
                    fields=fields,
                )
            correlation_context.reset(context_token)
            ip_context.reset(ip_token)
            session_context.reset(session_token)
            actor_context.reset(actor_token)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        problems = error.errors()
        fields = [
            ".".join(str(part) for part in item.get("loc", ()) if part != "body")
            for item in problems
        ]
        message = "; ".join(
            f"{field or 'body'}: {item.get('msg', '')}"
            for field, item in zip(fields, problems, strict=False)
        )
        request.state.error_info = ("validation_error", message, fields)
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, error: DomainError) -> JSONResponse:
        request.state.error_info = (error.code, str(error), [])
        status = {
            "invalid_token": 401,
            "token_reuse": 401,
            "account_locked": 403,
            "forbidden": 403,
            "not_found": 404,
            "gone": 410,
            "stale_version": 409,
            "password_reuse": 409,
            "duplicate_employee_code": 409,
            "employee_code_retired": 409,
            "duplicate_opening_loan": 409,
            "pdf_missing": 503,
            "storage_unavailable": 503,
            "upstream_unavailable": 503,
            "evolution_unreachable": 503,
        }.get(error.code, 422)
        return _problem(
            status,
            error.code,
            str(error),
            error_class=getattr(error, "error_class", None),
        )

    @app.exception_handler(WorkbookError)
    async def workbook_error(request: Request, error: WorkbookError) -> JSONResponse:
        request.state.error_info = ("invalid_workbook", str(error), [])
        return _problem(422, "invalid_workbook", str(error), error_class="business_rule")

    @app.exception_handler(IntegrityError)
    async def integrity_error(request: Request, error: IntegrityError) -> JSONResponse:
        LOGGER.warning("database_constraint", exc_info=error)
        request.state.error_info = (
            "duplicate_or_invalid_reference",
            str(error.orig)[:300] if error.orig else "constraint violation",
            [],
        )
        return _problem(
            409,
            "duplicate_or_invalid_reference",
            "The record conflicts with existing data.",
            error_class="business_rule",
        )

    database = build_database(sessions)
    wa_events.configure_store(sessions)
    configure_kb_store(sessions)
    authenticated = build_authenticated(config)
    authorized = build_authorized(authenticated)
    app.include_router(create_reports_router(database, authorized))
    from airfare_management.api.routers.entitlement import create_entitlement_router
    from airfare_management.api.routers.finance import create_finance_router

    app.include_router(create_entitlement_router(database, authorized))
    app.include_router(create_finance_router(database, authorized))
    from airfare_management.api.routers.commissions import create_commissions_router

    app.include_router(create_commissions_router(database, authorized))
    from airfare_management.api.routers.whatsapp import create_whatsapp_router

    app.include_router(create_whatsapp_router(database, authorized))
    from airfare_management.api.routers.admin import create_admin_router
    from airfare_management.api.routers.ai import create_ai_router
    from airfare_management.api.routers.employees import create_employees_router
    from airfare_management.api.routers.tickets import create_tickets_router

    app.include_router(
        create_ai_router(database, authenticated, authorized, _require_active_employee)
    )


    def scoped_employee_id(session: Session, claims: Claims) -> UUID | None:
        """Return an employee restriction for non-privileged identities."""
        privileged = {
            "SYSTEM_ADMIN",
            "HR_MANAGER",
            "FINANCE_MANAGER",
            "admin",
            "hr",
            "manager",
            "finance",
            "auditor",
        }
        if claims.roles.intersection(privileged):
            return None
        user = session.get(UserRow, str(claims.subject))
        if user is None or user.employee_id is None:
            raise DomainError("forbidden", "No employee profile is linked to this account.")
        return user.employee_id

    ess_staff_roles = {"admin", "hr", "manager", "SYSTEM_ADMIN", "HR_MANAGER"}

    def ess_change_scope(session: Session, claims: Claims) -> UUID | None:
        """None for HR staff; otherwise the caller's own employee (finance/auditor only view)."""
        if claims.roles.intersection(ess_staff_roles):
            return None
        user = session.get(UserRow, str(claims.subject))
        if user is None or user.employee_id is None:
            raise DomainError("forbidden", "Your role can view ESS requests but not change them.")
        return user.employee_id


    app.include_router(
        create_employees_router(database, authenticated, authorized, scoped_employee_id)
    )
    app.include_router(
        create_tickets_router(
            database, authenticated, authorized, scoped_employee_id, config
        )
    )
    app.include_router(
        create_admin_router(database, authorized, config, preference_cache)
    )
    from airfare_management.api.routers.time_tracking import create_time_tracking_router
    from airfare_management.api.routers.hrms import create_hrms_router
    from airfare_management.api.routers.payroll import create_payroll_router
    import airfare_management.infrastructure.hrms_schema  # noqa: F401 — register ORM tables
    import airfare_management.infrastructure.payroll_schema  # noqa: F401 — register ORM tables

    app.include_router(create_time_tracking_router(database, authorized, authenticated))
    app.include_router(create_hrms_router(database, authorized))
    app.include_router(create_payroll_router(database, authorized))
    from airfare_management.api.routers.roles import create_roles_router

    app.include_router(create_roles_router(database, authorized, lambda: app.routes))
    from airfare_management.api.data_exchange import create_exchange_router
    from airfare_management.api.dependencies import has_role

    app.include_router(create_exchange_router(app, database, authenticated, has_role))

    @app.get("/v1/mcp/info", include_in_schema=True)
    def mcp_info() -> dict[str, Any]:
        """How to connect Cursor on another machine to this ATLAS MCP endpoint."""
        from airfare_management.mcp.mount import mcp_status

        public = (config.mcp_public_base_url or config.api_base_url or "").rstrip("/")
        enabled = bool(config.mcp_enabled and (config.mcp_api_key or "").strip())
        return {
            "enabled": enabled,
            "mounted": mcp_status().get("mounted"),
            "url": f"{public}/mcp" if enabled else None,
            "transport": "streamable-http",
            "auth": "Authorization: Bearer <AIRFARE_MCP_API_KEY>",
            "tools": [
                "atlas_health",
                "atlas_tips",
                "atlas_live_support",
                "atlas_diagnose",
                "atlas_whatsapp_status",
                "atlas_saa_baseline",
            ],
            "cursor_mcp_json": {
                "mcpServers": {
                    "atlas-hcm": {
                        "url": f"{public}/mcp",
                        "headers": {
                            "Authorization": "Bearer ${env:ATLAS_MCP_API_KEY}",
                        },
                    }
                }
            },
            # AutoGen remote client (Streamable HTTP) — same transport as Cursor.
            # Research: MCP + AutoGen tool wiring (stdio local / HTTP remote).
            "autogen": {
                "pip": 'pip install -U "autogen-agentchat" "autogen-ext[mcp,openai]"',
                "env": {
                    "ATLAS_MCP_URL": f"{public}/mcp" if enabled else None,
                    "ATLAS_MCP_API_KEY": "<same as AIRFARE_MCP_API_KEY>",
                },
                "snippet": (
                    "from autogen_ext.tools.mcp import StreamableHttpServerParams, mcp_server_tools\n"
                    "params = StreamableHttpServerParams(\n"
                    f'    url="{public}/mcp",\n'
                    '    headers={"Authorization": "Bearer <AIRFARE_MCP_API_KEY>"},\n'
                    ")\n"
                    "tools = await mcp_server_tools(params)"
                ),
                "install_patch": "scripts/mcp-patch/ (Install-AtlasMcp.ps1 + examples/autogen_atlas_mcp_agent.py)",
            },
            "tips": [
                "Set AIRFARE_MCP_API_KEY on the ATLAS server and the same value in ATLAS_MCP_API_KEY on the Cursor machine.",
                "Set AIRFARE_MCP_PUBLIC_BASE_URL to the LAN/VPN URL other machines use (e.g. http://192.168.1.20:3389).",
                "In Cursor: Settings → MCP → add remote server URL …/mcp with Bearer header.",
                "Other machines: run scripts/mcp-patch/Install-AtlasMcp.ps1 -AtlasUrl <LAN> -ApiKey <key>.",
                "AutoGen: pip install autogen-ext[mcp] then StreamableHttpServerParams → mcp_server_tools.",
                "Ask Cursor: use atlas_tips or atlas_live_support for operator help; atlas_diagnose for live findings.",
            ],
        }

    try:
        from airfare_management.mcp.mount import attach_mcp_to_app

        mcp_boot = attach_mcp_to_app(app, config)
        LOGGER.info("mcp_attach", extra=mcp_boot)
    except Exception:  # noqa: BLE001
        LOGGER.exception("mcp_attach_failed")

    web_assets = web_root / "assets"
    if web_assets.is_dir():
        app.mount("/assets", StaticFiles(directory=web_assets), name="web-assets")

    class ImmutableStaticFiles(StaticFiles):
        """Content-hashed build assets — safe to cache forever, never stale.

        Next.js chunk filenames embed the build hash, so a new deploy means new
        URLs; without an explicit header browsers fall back to heuristic caching.
        """

        async def get_response(self, path: str, scope: Any) -> Response:  # noqa: ANN401
            response = await super().get_response(path, scope)
            if response.status_code == 200:
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return response

    # Windows maps .mjs to text/plain; browsers refuse a module worker (pdf.js) served as that.
    mimetypes.add_type("text/javascript", ".mjs")
    next_assets = web_root / "_next"
    if next_assets.is_dir():
        app.mount("/_next", ImmutableStaticFiles(directory=next_assets), name="web-next-assets")

    def _spa_index() -> FileResponse:
        index = web_root / "index.html"
        if not index.is_file():
            raise HTTPException(503, "Web client is not built. Run `npm run build` in web/.")
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    @app.get("/", response_class=FileResponse)
    @app.get("/app", response_class=FileResponse)
    def landing() -> FileResponse:
        """Serve the browser application shell."""
        return _spa_index()

    @app.get("/favicon.ico")
    def favicon() -> Response:
        """Avoid noisy 404s from browsers requesting a missing icon."""
        return Response(status_code=204)

    @app.get("/health")
    def health() -> dict[str, str]:
        from airfare_management import APP_VERSION

        return {"status": "ok", "version": APP_VERSION, "port": str(config.port)}

    @app.get("/metrics")
    def metrics(session: Annotated[Session, Depends(database)]) -> Response:
        update_operational_gauges(session)
        return metrics_response()

    @app.get("/ready")
    def ready(session: Annotated[Session, Depends(database)]) -> dict[str, str]:
        session.scalar(select(func.count()).select_from(CompanyRow))
        return {"status": "ready"}

    @app.get("/v1/admin/errors")
    def recent_errors(
        _: Annotated[Claims, Depends(authorized("admin"))],
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        min_status: Annotated[int, Query(ge=400, le=599)] = 400,
        route: Annotated[str, Query(max_length=120)] = "",
        hours: Annotated[int | None, Query(ge=1, le=24 * 90)] = None,
    ) -> list[dict[str, Any]]:
        """Newest failed requests (401s excluded); metadata only, no request bodies."""
        since = datetime.now(UTC) - timedelta(hours=hours) if hours else None
        return error_journal.recent(
            limit=limit, min_status=min_status, route_contains=route, since=since
        )

    @app.get("/v1/admin/errors/summary")
    def error_summary(
        _: Annotated[Claims, Depends(authorized("admin"))],
        hours: Annotated[int | None, Query(ge=1, le=24 * 90)] = 24,
    ) -> dict[str, Any]:
        """Failed requests grouped by route, status and error code."""
        since = datetime.now(UTC) - timedelta(hours=hours) if hours else None
        return error_journal.summary(since=since)

    @app.post("/v1/auth/login")
    def login(
        payload: LoginRequest, session: Annotated[Session, Depends(database)]
    ) -> dict[str, Any]:
        user = session.scalar(select(UserRow).where(UserRow.username == payload.username))
        now = datetime.now(UTC)
        locked_until = None
        if user is not None and user.locked_until is not None:
            locked_until = (
                user.locked_until.replace(tzinfo=UTC)
                if user.locked_until.tzinfo is None
                else user.locked_until
            )
        if locked_until is not None and locked_until > now:
            raise DomainError("account_locked", "The account is temporarily locked.")
        if (
            user is None
            or not user.active
            or not verify_password(payload.password, user.password_hash)
        ):
            if user is not None:
                user.failed_login_count += 1
                if user.failed_login_count >= 5:
                    user.locked_until = now + timedelta(minutes=30)
                    user.failed_login_count = 0
                session.commit()
            raise DomainError("invalid_token", "Invalid username or password.")
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        session_id = str(uuid4())
        refresh = create_refresh_token()
        refresh_row = RefreshTokenRow(
            user_id=user.id,
            family_id=str(uuid4()),
            token_hash=refresh.digest,
            expires_at=now + timedelta(days=config.refresh_token_days),
            session_id=session_id,
        )
        session.add(refresh_row)
        token_roles, deny, acl = effective_access(session, user.roles)
        token = issue_access_token(
            UUID(user.id),
            token_roles,
            config,
            username=user.username,
            session_id=session_id,
            deny=deny,
            acl=acl,
        )
        return {
            "access_token": token,
            "refresh_token": refresh.value,
            "token_type": "bearer",
            "expires_in": config.access_token_minutes * 60,
            "must_change_password": bool(getattr(user, "must_change_password", False)),
        }

    @app.post("/v1/auth/refresh")
    def refresh_access(
        payload: RefreshRequest, session: Annotated[Session, Depends(database)]
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        token = session.scalar(
            select(RefreshTokenRow).where(
                RefreshTokenRow.token_hash == hash_refresh_token(payload.refresh_token)
            )
        )
        if token is None:
            raise DomainError("invalid_token", "The refresh token is invalid.")
        expires_at = (
            token.expires_at.replace(tzinfo=UTC)
            if token.expires_at.tzinfo is None
            else token.expires_at
        )
        if token.revoked_at is not None or expires_at <= now:
            raise DomainError("invalid_token", "The refresh token is invalid or expired.")
        if token.consumed_at is not None:
            session.query(RefreshTokenRow).filter(
                RefreshTokenRow.family_id == token.family_id
            ).update({RefreshTokenRow.revoked_at: now})
            session.commit()
            raise DomainError("token_reuse", "Refresh-token reuse revoked the session.")
        user = session.get(UserRow, token.user_id)
        if user is None or not user.active:
            raise DomainError("invalid_token", "The account is unavailable.")
        token.consumed_at = now
        replacement = create_refresh_token()
        session.add(
            RefreshTokenRow(
                user_id=user.id,
                family_id=token.family_id,
                token_hash=replacement.digest,
                expires_at=now + timedelta(days=config.refresh_token_days),
                session_id=token.session_id,
            )
        )
        token_roles, deny, acl = effective_access(session, user.roles)
        access = issue_access_token(
            UUID(user.id),
            token_roles,
            config,
            username=user.username,
            session_id=token.session_id,
            deny=deny,
            acl=acl,
        )
        return {
            "access_token": access,
            "refresh_token": replacement.value,
            "token_type": "bearer",
            "expires_in": config.access_token_minutes * 60,
        }

    @app.post("/v1/auth/logout", status_code=204)
    def logout(payload: RefreshRequest, session: Annotated[Session, Depends(database)]) -> Response:
        token = session.scalar(
            select(RefreshTokenRow).where(
                RefreshTokenRow.token_hash == hash_refresh_token(payload.refresh_token)
            )
        )
        if token is not None:
            token.revoked_at = datetime.now(UTC)
        return Response(status_code=204)

    @app.post("/v1/auth/change-password", status_code=204)
    def change_password(
        payload: PasswordChange,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> Response:
        user = session.get(UserRow, str(claims.subject))
        if user is None or not verify_password(payload.current_password, user.password_hash):
            raise DomainError("invalid_credentials", "The current password is incorrect.")
        history = session.scalars(
            select(PasswordHistoryRow)
            .where(PasswordHistoryRow.user_id == user.id)
            .order_by(PasswordHistoryRow.created_at.desc())
            .limit(5)
        )
        if verify_password(payload.new_password, user.password_hash) or any(
            verify_password(payload.new_password, item.password_hash) for item in history
        ):
            raise DomainError("password_reuse", "The new password was used recently.")
        session.add(PasswordHistoryRow(user_id=user.id, password_hash=user.password_hash))
        user.password_hash = hash_password(payload.new_password)
        user.must_change_password = False
        user.version += 1
        session.query(RefreshTokenRow).filter(
            RefreshTokenRow.user_id == user.id,
            RefreshTokenRow.revoked_at.is_(None),
        ).update({RefreshTokenRow.revoked_at: datetime.now(UTC)})
        return Response(status_code=204)

    @app.get("/v1/users")
    def list_users(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(UserRow)
            .where(UserRow.deleted_at.is_(None))
            .order_by(UserRow.username.asc())
        )
        return [_user_row(item) for item in rows]

    @app.post("/v1/users", status_code=201)
    def create_user(
        payload: UserCreate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        validate_role_codes(session, payload.roles)
        company_id = _validate_user_company_id(session, payload.company_id)
        item = UserRow(
            username=payload.username.strip(),
            password_hash=hash_password(payload.password),
            display_name=payload.display_name.strip(),
            roles=sorted(payload.roles),
            employee_id=payload.employee_id,
            company_id=company_id,
            must_change_password=bool(payload.must_change_password),
            created_by=str(claims.subject),
            updated_by=str(claims.subject),
        )
        session.add(item)
        session.flush()
        _iam_user_audit(
            session,
            actor_id=str(claims.subject),
            action="create",
            user_id=item.id,
            changes={
                "username": {"old": None, "new": item.username},
                "roles": {"old": None, "new": item.roles},
                "company_id": {"old": None, "new": item.company_id},
                "active": {"old": None, "new": item.active},
            },
        )
        session.flush()
        return _user_row(item)

    @app.put("/v1/users/{user_id}")
    def update_user(
        user_id: str,
        payload: UserUpdate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        item = session.get(UserRow, user_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "User not found.")
        data = payload.model_dump(exclude_unset=True)
        before = {
            "display_name": item.display_name,
            "roles": list(item.roles or []),
            "company_id": item.company_id,
            "active": item.active,
            "employee_id": str(item.employee_id) if item.employee_id else None,
            "must_change_password": bool(getattr(item, "must_change_password", False)),
        }
        if "roles" in data and data["roles"] is not None:
            validate_role_codes(session, data["roles"])
            data["roles"] = sorted(data["roles"])
            assert_not_last_admin(session, target_user_id=user_id, new_roles=data["roles"])
        if "active" in data and data["active"] is False:
            assert_not_last_admin(session, target_user_id=user_id, deactivating=True)
        if "company_id" in data:
            data["company_id"] = _validate_user_company_id(session, data["company_id"])
        if "password" in data:
            password = data.pop("password")
            if password:
                item.password_hash = hash_password(password)
                data["must_change_password"] = data.get(
                    "must_change_password", True
                )
        for key, value in data.items():
            setattr(item, key, value)
        item.updated_by = str(claims.subject)
        after = {
            "display_name": item.display_name,
            "roles": list(item.roles or []),
            "company_id": item.company_id,
            "active": item.active,
            "employee_id": str(item.employee_id) if item.employee_id else None,
            "must_change_password": bool(getattr(item, "must_change_password", False)),
        }
        changes = {
            key: {"old": before[key], "new": after[key]}
            for key in before
            if before[key] != after[key]
        }
        if "password" in payload.model_dump(exclude_unset=True) and payload.password:
            changes["password"] = {"old": "(set)", "new": "(rotated)"}
        if changes:
            _iam_user_audit(
                session,
                actor_id=str(claims.subject),
                action="update",
                user_id=item.id,
                changes=changes,
            )
        session.flush()
        return _user_row(item)

    @app.post("/v1/users/{user_id}/unlock", status_code=200)
    def unlock_user(
        user_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        item = session.get(UserRow, user_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "User not found.")
        before_lock = item.locked_until
        before_fails = item.failed_login_count
        item.locked_until = None
        item.failed_login_count = 0
        item.updated_by = str(claims.subject)
        _iam_user_audit(
            session,
            actor_id=str(claims.subject),
            action="unlock",
            user_id=item.id,
            changes={
                "locked_until": {
                    "old": before_lock.isoformat() if before_lock else None,
                    "new": None,
                },
                "failed_login_count": {"old": before_fails, "new": 0},
            },
        )
        session.flush()
        return _user_row(item)

    @app.post("/v1/users/{user_id}/revoke-sessions", status_code=200)
    def revoke_user_sessions(
        user_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        item = session.get(UserRow, user_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "User not found.")
        now = datetime.now(UTC)
        result = session.execute(
            update(RefreshTokenRow)
            .where(
                RefreshTokenRow.user_id == item.id,
                RefreshTokenRow.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        _iam_user_audit(
            session,
            actor_id=str(claims.subject),
            action="revoke_sessions",
            user_id=item.id,
            changes={"sessions_revoked": {"old": None, "new": int(result.rowcount or 0)}},
        )
        session.flush()
        return {"id": item.id, "sessions_revoked": int(result.rowcount or 0)}

    @app.delete("/v1/users/{user_id}", status_code=204)
    def delete_user(
        user_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin"))],
    ) -> Response:
        item = session.get(UserRow, user_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "User not found.")
        assert_not_last_admin(session, target_user_id=user_id, deleting=True)
        item.deleted_at = datetime.now(UTC)
        item.active = False
        item.updated_by = str(claims.subject)
        session.execute(
            update(RefreshTokenRow)
            .where(
                RefreshTokenRow.user_id == item.id,
                RefreshTokenRow.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC))
        )
        _iam_user_audit(
            session,
            actor_id=str(claims.subject),
            action="delete",
            user_id=item.id,
            changes={
                "username": {"old": item.username, "new": None},
                "roles": {"old": list(item.roles or []), "new": None},
                "active": {"old": True, "new": False},
            },
        )
        session.flush()
        return Response(status_code=204)

    @app.get("/v1/auth/me")
    def me(claims: Annotated[Claims, Depends(authenticated)]) -> dict[str, Any]:
        acl_hidden = hidden_screens_from_acl(claims.acl)
        module_hidden = hidden_screens(claims.deny)
        hidden = sorted(set(acl_hidden) | set(module_hidden))
        return {
            "id": claims.subject,
            "username": claims.username,
            "roles": sorted(claims.roles),
            "deny": sorted(claims.deny),
            "acl": claims.acl,
            "hidden_screens": hidden,
        }

    @app.get("/v1/dashboard")
    def dashboard(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        return {
            "employees": session.scalar(
                select(func.count())
                .select_from(EmployeeRow)
                .where(EmployeeRow.deleted_at.is_(None))
            )
            or 0,
            "open_tickets": session.scalar(
                select(func.count())
                .select_from(TicketRow)
                .where(
                    # Align with pending desk: not yet posted (draft / waiting / approved).
                    TicketRow.status.in_(["draft", "submitted", "approved"]),
                    TicketRow.deleted_at.is_(None),
                )
            )
            or 0,
            "active_loans": session.scalar(
                select(func.count())
                .select_from(LoanRow)
                .where(LoanRow.status != "settled", LoanRow.deleted_at.is_(None))
            )
            or 0,
            "outstanding_loans": session.scalar(
                select(func.coalesce(func.sum(LoanRow.outstanding), 0)).where(
                    LoanRow.deleted_at.is_(None)
                )
            )
            or Decimal("0"),
        }

    @app.get("/v1/leave/tracker")
    def leave_tracker_view(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
        past_days: Annotated[int, Query(ge=0, le=365)] = 60,
        ahead_days: Annotated[int, Query(ge=0, le=365)] = 30,
    ) -> dict[str, Any]:
        from airfare_management.application.leave_tracker import leave_tracker

        return leave_tracker(
            session, date.today(), past_days=past_days, ahead_days=ahead_days
        )

    @app.get("/v1/pending-tickets/tracker")
    def pending_ticket_tracker_view(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
        ahead_days: Annotated[int, Query(ge=0, le=365)] = 365,
        past_days: Annotated[int, Query(ge=0, le=365)] = 365,
    ) -> dict[str, Any]:
        """New Ticket (Pending) dashboard desk — waiting approval/payment + rejected.

        Includes backdated travel (past_days) so old application dates still appear.
        Path is under ``/pending-tickets`` (not ``/tickets/...``) so it never collides
        with ``GET /v1/tickets/{ticket_id}`` UUID validation.
        """
        from airfare_management.application.pending_ticket_tracker import (
            pending_ticket_tracker,
        )

        return pending_ticket_tracker(
            session, date.today(), ahead_days=ahead_days, past_days=past_days
        )

    @app.put("/v1/leave/returns/{ticket_id}")
    def leave_return_record(
        ticket_id: str,
        payload: LeaveReturnRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
    ) -> dict[str, Any]:
        from airfare_management.application.leave_tracker import record_leave_return

        item = record_leave_return(
            session,
            ticket_id,
            payload.actual_return_date,
            today=date.today(),
            note=payload.note,
            actor=str(claims.subject),
            outcome=payload.outcome,
        )
        return {
            "ticket_id": item.ticket_id,
            "actual_return_date": item.actual_return_date.isoformat(),
            "note": item.note,
            "outcome": getattr(item, "outcome", None) or payload.outcome,
            "status": "cancelled" if payload.outcome == "cancelled" else "returned",
        }

    @app.delete("/v1/leave/returns/{ticket_id}", status_code=204)
    def leave_return_undo(
        ticket_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> None:
        from airfare_management.application.leave_tracker import undo_leave_return

        undo_leave_return(session, ticket_id, actor=str(claims.subject))

    @app.get("/v1/nav/badges")
    def nav_badges(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        from airfare_management.application.nav_badges import compute_badges

        user = session.get(UserRow, str(claims.subject))
        return {
            "badges": compute_badges(
                session,
                roles=set(claims.roles),
                hidden=set(hidden_screens(claims.deny)),
                own_employee_id=user.employee_id if user else None,
            )
        }

    @app.get("/v1/dashboard/insights")
    def dashboard_insights(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        from airfare_management.application.dashboard_insights import compute_insights

        return compute_insights(
            session, roles=set(claims.roles), hidden=set(hidden_screens(claims.deny))
        )

    @app.get("/v1/search")
    def search_records(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        q: Annotated[str, Query(max_length=100)] = "",
        limit: Annotated[int, Query(ge=1, le=20)] = 6,
    ) -> dict[str, Any]:
        from airfare_management.application.global_search import global_search

        return global_search(
            session,
            q,
            roles=set(claims.roles),
            hidden=set(hidden_screens(claims.deny)),
            limit=limit,
        )

    @app.get("/v1/work")
    def work_items(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """Reviews, expiring documents, overdue leave and loan instalments for this user."""
        from airfare_management.application.work_inbox import work_inbox

        user = session.get(UserRow, str(claims.subject))
        return work_inbox(
            session,
            roles=set(claims.roles),
            hidden=set(hidden_screens(claims.deny)),
            own_employee_id=user.employee_id if user else None,
        )

    @app.get("/v1/templates")
    def list_templates(
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, list[str]]:
        return {"templates": list(list_import_templates())}

    @app.get("/v1/templates/{template_name}.xlsx")
    def download_template(
        template_name: TemplateName,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> Response:
        company_id = session.scalar(
            select(CompanyRow.id)
            .where(CompanyRow.deleted_at.is_(None))
            .order_by(CompanyRow.code)
            .limit(1)
        )
        workbook = build_import_template(
            template_name,
            company_id=str(company_id or DEFAULT_COMPANY_ID),
        )
        return Response(
            workbook,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{template_name}-template.xlsx"'
            },
        )

    @app.get("/v1/companies")
    def companies(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> list[dict[str, Any]]:
        branding = Path(config.attachment_root).resolve() / "branding"
        rows = []
        for item in session.scalars(
            select(CompanyRow)
            .where(CompanyRow.deleted_at.is_(None))
            .order_by(CompanyRow.code)
        ):
            has_db_logo = bool(getattr(item, "logo_data", None))
            logo_file = next(
                (
                    branding / f"{item.id}{ext}"
                    for ext in (".png", ".jpg", ".jpeg", ".webp")
                    if (branding / f"{item.id}{ext}").exists()
                ),
                None,
            )
            has_logo = has_db_logo or logo_file is not None
            rows.append(
                {
                    **_row(item, "id", "code", "name", "currency", "active"),
                    "arabic_name": getattr(item, "arabic_name", None),
                    "cr_no": getattr(item, "cr_no", None),
                    "address": getattr(item, "address", None),
                    "po_box": getattr(item, "po_box", None),
                    "phone": getattr(item, "phone", None),
                    "email": getattr(item, "email", None),
                    "has_logo": has_logo,
                    "logo_url": f"/v1/companies/{item.id}/logo" if has_logo else None,
                }
            )
        return rows

    @app.patch("/v1/companies/{company_id}")
    def update_company(
        company_id: str,
        payload: CompanyUpdate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        item = session.get(CompanyRow, company_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("company_not_found", "Company was not found.")
        if payload.name is not None:
            item.name = payload.name.strip()
        if payload.arabic_name is not None:
            item.arabic_name = payload.arabic_name.strip() or None
        if payload.currency is not None:
            item.currency = payload.currency.upper()
        if payload.cr_no is not None:
            item.cr_no = payload.cr_no.strip() or None
        if payload.address is not None:
            item.address = payload.address.strip() or None
        if payload.po_box is not None:
            item.po_box = payload.po_box.strip() or None
        if payload.phone is not None:
            item.phone = payload.phone.strip() or None
        if payload.email is not None:
            item.email = payload.email.strip() or None
        if payload.active is not None:
            item.active = payload.active
        item.version += 1
        session.flush()
        branding = Path(config.attachment_root).resolve() / "branding"
        has_db_logo = bool(getattr(item, "logo_data", None))
        logo_file = next(
            (branding / f"{item.id}{ext}" for ext in (".png", ".jpg", ".jpeg", ".webp")
             if (branding / f"{item.id}{ext}").exists()),
            None,
        )
        has_logo = has_db_logo or logo_file is not None
        return {
            **_row(item, "id", "code", "name", "currency", "active"),
            "arabic_name": getattr(item, "arabic_name", None),
            "cr_no": getattr(item, "cr_no", None),
            "address": getattr(item, "address", None),
            "po_box": getattr(item, "po_box", None),
            "phone": getattr(item, "phone", None),
            "email": getattr(item, "email", None),
            "has_logo": has_logo,
            "logo_url": f"/v1/companies/{item.id}/logo" if has_logo else None,
        }

    @app.post("/v1/companies/{company_id}/logo")
    async def upload_company_logo(
        company_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
        file: Annotated[UploadFile, File()],
    ) -> dict[str, Any]:
        item = session.get(CompanyRow, company_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("company_not_found", "Company was not found.")
        content_type = (file.content_type or "").lower()
        allowed = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/webp": ".webp",
        }
        if content_type not in allowed:
            raise DomainError("invalid_logo_type", "Upload a PNG, JPG, or WebP company logo.")
        payload = await file.read()
        if not payload:
            raise DomainError("empty_logo", "Logo file is empty.")
        if len(payload) > 2_000_000:
            raise DomainError("logo_too_large", "Logo must be 2 MB or smaller.")
        # Persist in MSSQL (source of truth) and mirror to disk for PDF rendering.
        item.logo_data = payload
        item.logo_content_type = content_type if content_type != "image/jpg" else "image/jpeg"
        item.version += 1
        branding = Path(config.attachment_root).resolve() / "branding"
        branding.mkdir(parents=True, exist_ok=True)
        for stale in branding.glob(f"{company_id}.*"):
            stale.unlink(missing_ok=True)
        destination = branding / f"{company_id}{allowed[content_type]}"
        destination.write_bytes(payload)
        session.flush()
        return {
            "id": company_id,
            "has_logo": True,
            "logo_url": f"/v1/companies/{company_id}/logo",
            "bytes": len(payload),
            "stored_in": "mssql",
        }

    @app.get("/v1/companies/{company_id}/logo")
    def company_logo(
        company_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> Response:
        item = session.get(CompanyRow, company_id)
        if item is None or item.deleted_at is not None:
            raise HTTPException(status_code=404, detail="Company not found")
        if getattr(item, "logo_data", None):
            media = getattr(item, "logo_content_type", None) or "image/png"
            return Response(content=bytes(item.logo_data), media_type=media)
        branding = Path(config.attachment_root).resolve() / "branding"
        for ext, media in (
            (".png", "image/png"),
            (".jpg", "image/jpeg"),
            (".jpeg", "image/jpeg"),
            (".webp", "image/webp"),
        ):
            candidate = branding / f"{company_id}{ext}"
            if candidate.exists():
                # Backfill disk logos into MSSQL so everything lives in the database.
                data = candidate.read_bytes()
                item.logo_data = data
                item.logo_content_type = media
                session.flush()
                return Response(content=data, media_type=media)
        raise HTTPException(status_code=404, detail="Company logo not uploaded")

    @app.delete("/v1/companies/{company_id}/logo", status_code=204)
    def delete_company_logo(
        company_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> Response:
        item = session.get(CompanyRow, company_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("company_not_found", "Company was not found.")
        item.logo_data = None
        item.logo_content_type = None
        item.version += 1
        branding = Path(config.attachment_root).resolve() / "branding"
        for stale in branding.glob(f"{company_id}.*"):
            stale.unlink(missing_ok=True)
        session.flush()
        return Response(status_code=204)

    @app.post("/v1/companies", status_code=201)
    def create_company(
        payload: CompanyCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        item = CompanyRow(
            id=allocate_next_company_id(session),
            **payload.model_dump(),
        )
        if not item.currency:
            item.currency = "BHD"
        else:
            item.currency = item.currency.upper()
        session.add(item)
        session.flush()
        return {
            **_row(item, "id", "code", "name", "currency", "active"),
            "arabic_name": getattr(item, "arabic_name", None),
            "cr_no": getattr(item, "cr_no", None),
            "address": getattr(item, "address", None),
            "po_box": getattr(item, "po_box", None),
            "phone": getattr(item, "phone", None),
            "email": getattr(item, "email", None),
            "has_logo": False,
            "logo_url": None,
        }

    @app.delete("/v1/companies/{company_id}", status_code=204)
    def delete_company(
        company_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> Response:
        """Soft-delete a company in MSSQL. Blocked when employees still reference it."""
        item = session.get(CompanyRow, company_id)
        if item is None or item.deleted_at is not None:
            raise DomainError("company_not_found", "Company was not found.")
        live_count = session.scalar(
            select(func.count())
            .select_from(CompanyRow)
            .where(CompanyRow.deleted_at.is_(None))
        ) or 0
        if live_count <= 1:
            raise DomainError(
                "company_last_remaining",
                "Cannot delete the last company. Create another company first.",
            )
        employee_count = session.scalar(
            select(func.count())
            .select_from(EmployeeRow)
            .where(
                EmployeeRow.company_id == company_id,
                EmployeeRow.deleted_at.is_(None),
            )
        ) or 0
        if employee_count:
            raise DomainError(
                "company_in_use",
                f"Cannot delete: {employee_count} active employee(s) still use this company. "
                "Reassign or deactivate those employees first.",
            )
        now = datetime.now(UTC)
        # Free unique business code so a future company can reuse it (soft-delete tombstone pattern).
        stamp = now.strftime("%Y%m%d%H%M%S")
        freed = f"{item.code}__DEL_{stamp}"
        item.code = freed[:30]
        item.active = False
        item.deleted_at = now
        item.version += 1
        # Keep logo_data in MSSQL for audit/restore; clear PDF disk cache.
        branding = Path(config.attachment_root).resolve() / "branding"
        for stale in branding.glob(f"{company_id}.*"):
            stale.unlink(missing_ok=True)
        session.flush()
        return Response(status_code=204)

    @app.get("/v1/lookups/{lookup_type}")
    def list_lookups(
        lookup_type: Literal[
            "designations",
            "nationalities",
            "pay_groups",
            "sub_sections",
            "departments",
            "emp_departments",
            "repair_centers",
        ],
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> list[dict[str, Any]]:
        return [
            _row(item, "id", "lookup_type", "code", "name", "active", "version")
            for item in session.scalars(
                select(LookupRow)
                .where(
                    LookupRow.lookup_type == lookup_type,
                    LookupRow.deleted_at.is_(None),
                )
                .order_by(LookupRow.code)
            )
        ]

    @app.get("/v1/lookup-types")
    def list_lookup_types(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> list[str]:
        rows = session.scalars(
            select(LookupRow.lookup_type)
            .where(LookupRow.deleted_at.is_(None))
            .distinct()
            .order_by(LookupRow.lookup_type.asc())
        )
        return list(rows)

    @app.post("/v1/lookups/{lookup_type}", status_code=201)
    def create_lookup(
        lookup_type: Literal[
            "designations",
            "nationalities",
            "pay_groups",
            "sub_sections",
            "departments",
            "emp_departments",
            "repair_centers",
        ],
        payload: LookupUpsert,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        item = LookupRow(lookup_type=lookup_type, **payload.model_dump())
        session.add(item)
        session.flush()
        return _row(item, "id", "lookup_type", "code", "name", "active", "version")

    @app.put("/v1/lookups/{lookup_type}/{lookup_id}")
    def update_lookup(
        lookup_type: str,
        lookup_id: UUID,
        payload: LookupUpsert,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(LookupRow, str(lookup_id))
        if item is None or item.lookup_type != lookup_type or item.deleted_at is not None:
            raise DomainError("not_found", "Lookup value not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The lookup was modified by another user.")
        for key, value in payload.model_dump().items():
            setattr(item, key, value)
        item.version += 1
        return _row(item, "id", "lookup_type", "code", "name", "active", "version")

    @app.delete("/v1/lookups/{lookup_type}/{lookup_id}", status_code=204)
    def delete_lookup(
        lookup_type: str,
        lookup_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = session.get(LookupRow, str(lookup_id))
        if item is None or item.lookup_type != lookup_type or item.deleted_at is not None:
            raise DomainError("not_found", "Lookup value not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The lookup was modified by another user.")
        item.deleted_at = datetime.now(UTC)
        item.version += 1
        return Response(status_code=204)

    @app.get("/v1/opening-balances/export.xlsx")
    def export_opening_balances(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        balance_year: Annotated[int | None, Query(ge=2000, le=2200)] = None,
    ) -> Response:
        query = (
            select(OpeningBalanceRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == OpeningBalanceRow.employee_id)
            .where(
                OpeningBalanceRow.deleted_at.is_(None),
                EmployeeRow.deleted_at.is_(None),
            )
        )
        scope = scoped_employee_id(session, claims)
        if scope is not None:
            query = query.where(OpeningBalanceRow.employee_id == scope)
        if balance_year is not None:
            query = query.where(OpeningBalanceRow.balance_year == balance_year)
        columns = (
            "employee_code",
            "balance_year",
            "opening_days",
            "paid_days",
            "opening_amount",
            "maximum_payout",
        )
        records = [
            {
                "employee_code": employee.code,
                "balance_year": balance.balance_year,
                "opening_days": balance.opening_days,
                "paid_days": balance.paid_days,
                "opening_amount": balance.opening_amount,
                "maximum_payout": balance.maximum_payout,
            }
            for balance, employee in session.execute(
                query.order_by(OpeningBalanceRow.balance_year.desc(), EmployeeRow.code)
            )
        ]
        return Response(
            export_workbook("Opening Balances", columns, records),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="opening-balances.xlsx"'},
        )

    @app.get("/v1/opening-balances")
    def balances(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        search: Annotated[str, Query(max_length=100)] = "",
        balance_year: Annotated[int | None, Query(ge=2000, le=2200)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort_by: Literal[
            "balance_year", "opening_days", "opening_amount", "maximum_payout"
        ] = "balance_year",
        sort_order: Literal["asc", "desc"] = "desc",
    ) -> list[dict[str, Any]]:
        query = select(OpeningBalanceRow).where(OpeningBalanceRow.deleted_at.is_(None))
        scope = scoped_employee_id(session, claims)
        if scope is not None:
            query = query.where(OpeningBalanceRow.employee_id == scope)
        if search:
            term = f"%{search}%"
            query = query.join(EmployeeRow).where(
                EmployeeRow.code.ilike(term) | EmployeeRow.full_name.ilike(term)
            )
        if balance_year is not None:
            query = query.where(OpeningBalanceRow.balance_year == balance_year)
        sort_column = {
            "balance_year": OpeningBalanceRow.balance_year,
            "opening_days": OpeningBalanceRow.opening_days,
            "opening_amount": OpeningBalanceRow.opening_amount,
            "maximum_payout": OpeningBalanceRow.maximum_payout,
        }[sort_by]
        ordering = sort_column.desc() if sort_order == "desc" else sort_column.asc()
        return _attach_employees(
            session,
            [
                _row(
                    item,
                    "id",
                    "employee_id",
                    "balance_year",
                    "opening_days",
                    "paid_days",
                    "opening_amount",
                    "maximum_payout",
                    "version",
                )
                for item in session.scalars(
                    query.order_by(ordering, OpeningBalanceRow.id).limit(limit).offset(offset)
                )
            ],
        )

    @app.post("/v1/opening-balances", status_code=201)
    def create_balance(
        payload: BalanceCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        _require_active_employee(session, payload.employee_id)
        _check_opening_days(session, payload.opening_days, payload.paid_days)
        # Purge soft-deleted legacy rows for the same natural key so recreate works
        # (soft-delete + unique conflict pattern — Odoo/SQLAlchemy discussions).
        for stale in session.scalars(
            select(OpeningBalanceRow).where(
                OpeningBalanceRow.employee_id == payload.employee_id,
                OpeningBalanceRow.balance_year == payload.balance_year,
                OpeningBalanceRow.deleted_at.is_not(None),
            )
        ):
            session.delete(stale)
        live = session.scalar(
            select(OpeningBalanceRow).where(
                OpeningBalanceRow.employee_id == payload.employee_id,
                OpeningBalanceRow.balance_year == payload.balance_year,
                OpeningBalanceRow.deleted_at.is_(None),
            )
        )
        if live is not None:
            raise DomainError(
                "duplicate_opening_balance",
                "An opening balance already exists for this employee and year. Edit or delete it first.",
            )
        item = OpeningBalanceRow(**payload.model_dump())
        session.add(item)
        session.flush()
        return _row(
            item,
            "id",
            "employee_id",
            "balance_year",
            "opening_days",
            "paid_days",
            "opening_amount",
            "maximum_payout",
            "version",
        )

    @app.put("/v1/opening-balances/{balance_id}")
    def update_balance(
        balance_id: UUID,
        payload: BalanceUpdate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(OpeningBalanceRow, str(balance_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Opening balance not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The balance was modified by another user.")
        _check_opening_days(session, payload.opening_days, payload.paid_days)
        for key, value in payload.model_dump().items():
            setattr(item, key, value)
        item.version += 1
        return _row(
            item,
            "id",
            "employee_id",
            "balance_year",
            "opening_days",
            "paid_days",
            "opening_amount",
            "maximum_payout",
            "version",
        )

    @app.delete("/v1/opening-balances/{balance_id}", status_code=204)
    def delete_balance(
        balance_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = session.get(OpeningBalanceRow, str(balance_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Opening balance not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The balance was modified by another user.")
        # Master-data delete: do not apply transaction_lock_days (imported legacy
        # balances are often older than the lock window; edit already skips the lock).
        # Permanent delete so the employee+year key can be reused (user-requested;
        # soft-delete left ghost rows that tripped unique / IntegrityError conflicts).
        session.delete(item)
        session.flush()
        return Response(status_code=204)

    @app.post("/v1/opening-balances/import/preview")
    async def preview_opening_balance_import(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        file: Annotated[UploadFile, File()],
    ) -> dict[str, Any]:
        records = parse_opening_balance_workbook(await file.read())
        rows = _preview_opening_balance_import(session, records)
        return {
            "file_name": file.filename or "opening-balance-import.xlsx",
            "summary": _import_summary(rows),
            "rows": rows,
        }

    @app.post("/v1/opening-balances/import/commit")
    def commit_opening_balance_import(
        payload: OpeningBalanceImportCommit,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        return _commit_opening_balance_import(session, payload)

    @app.post("/v1/opening-balances/import")
    async def import_opening_balances(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        file: Annotated[UploadFile, File()],
        dry_run: bool = True,
    ) -> dict[str, Any]:
        records = parse_opening_balance_workbook(await file.read())
        rows = _preview_opening_balance_import(session, records)
        summary = _import_summary(rows)
        if not dry_run:
            if summary["errors"]:
                raise DomainError("import_validation_failed", "Resolve import errors before committing.")
            selected = [row for row in rows if row.get("selected")]
            return _commit_opening_balance_import(
                session,
                OpeningBalanceImportCommit(
                    rows=[
                        OpeningBalanceImportCommitRow(
                            row=row["row"],
                            employee_code=row["employee_code"],
                            employee_id=UUID(row["employee_id"]),
                            balance_year=row["balance_year"],
                            opening_days=Decimal(str(row["opening_days"])),
                            paid_days=Decimal(str(row.get("paid_days") or "0")),
                            opening_amount=Decimal(str(row["opening_amount"])),
                            maximum_payout=Decimal(str(row["maximum_payout"])),
                            selected=True,
                        )
                        for row in selected
                    ]
                ),
            )
        return {
            "rows": summary["total"],
            "accepted": summary["ready"],
            "errors": [
                {"row": row["row"], "error": row["message"]}
                for row in rows
                if row.get("severity") == "ERROR"
            ],
            "committed": False,
            "preview": rows,
            "summary": summary,
        }

    @app.post("/v1/entitlements/preview")
    def entitlement_preview(
        payload: EntitlementRequest,
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Decimal]:
        if payload.current_working_days is not None:
            from airfare_management.domain.services import calculate_entitlement

            result = calculate_entitlement(
                payload.opening_days,
                payload.current_working_days,
                payload.paid_days,
                payload.maximum_payout,
            )
        else:
            values = payload.model_dump(exclude={"current_working_days"})
            result = calculate_entitlement_scenario(**values)
        return {
            "current_days": result.current_days,
            "remaining_days": result.remaining_days,
            "payable": result.payable,
        }

    def _allocation_query(
        session: Session,
        *,
        employee_id: UUID | None,
        as_of_date: date,
        date_of_joining: date | None,
        last_ticket_date: date | None,
        opening_balance_days: Decimal | None,
        opening_balance_amount: Decimal | None,
        employee_custom_rate: Decimal | None,
        pay_group_rate: Decimal | None,
        global_company_preference_rate: Decimal | None,
        global_company_preference_days: Decimal | None,
        max_entitlement_cap_rate: Decimal | None,
        requested_ticket_amount: Decimal | None,
        excess_option: ExcessSettlementOption | None,
        tenure_months: int | None,
        emi_amount: Decimal | None = None,
    ) -> PreviewAllocation:
        return build_allocation_query(
            session,
            employee_id=employee_id,
            as_of_date=as_of_date,
            date_of_joining=date_of_joining,
            last_ticket_date=last_ticket_date,
            opening_balance_days=opening_balance_days,
            opening_balance_amount=opening_balance_amount,
            employee_custom_rate=employee_custom_rate,
            pay_group_rate=pay_group_rate,
            global_company_preference_rate=global_company_preference_rate,
            global_company_preference_days=global_company_preference_days,
            max_entitlement_cap_rate=max_entitlement_cap_rate,
            requested_ticket_amount=requested_ticket_amount,
            excess_option=excess_option,
            tenure_months=tenure_months,
            emi_amount=emi_amount,
        )

    def _decorate_allocation(
        session: Session,
        preview: AllocationPreview,
        query: PreviewAllocation,
        employee_id: UUID | None,
    ) -> dict[str, Any]:
        employee = None
        username = None
        if employee_id is not None:
            employee = session.scalar(
                select(EmployeeRow).where(
                    EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
                )
            )
            if employee is not None:
                username = _employee_username_map(session, [employee.id]).get(employee.id)
        body = _allocation_response(
            preview,
            date_of_joining=query.date_of_joining,
            employee=employee,
            username=username,
        )
        settings = load_policy(session)
        body["policy"] = {
            "negative_balance_allowed": settings.negative_balance_allowed,
            "partial_claim_allowed": settings.partial_claim_allowed,
            "advance_booking_allowed": settings.advance_booking_allowed,
            "loan_recovery_method": settings.loan_recovery_method,
            "loan_recovery_priority": settings.loan_recovery_priority,
            "loan_interest_rate": str(settings.loan_interest_rate),
            "dependent_coverage": settings.dependent_coverage,
            "static_conversion_rate": str(settings.static_conversion_rate),
        }
        if employee is not None:
            as_of = query.as_of_date
            joined = query.date_of_joining
            months = (as_of.year - joined.year) * 12 + (as_of.month - joined.month)
            if as_of.day < joined.day:
                months -= 1
            months = max(0, months)
            body["service_years"] = months // 12
            body["service_months"] = months % 12
            # Record only: one ticket per 24 months of 30-day service, joining day included.
            service_days = max(0, rolling_day_serial(as_of) - rolling_day_serial(joined) + 1)
            body["service_days"] = service_days
            body["tickets_earned"] = service_days // (30 * 24)
            taken = (
                TicketRow.employee_id == employee.id,
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(("draft", "submitted", "approved", "paid")),
            )
            body["tickets_taken"] = int(
                session.scalar(select(func.count()).select_from(TicketRow).where(*taken)) or 0
            )
            latest = session.scalar(
                select(TicketRow)
                .where(*taken)
                .order_by(TicketRow.travel_date.desc(), TicketRow.created_at.desc())
                .limit(1)
            )
            body["register_last_ticket_date"] = (
                latest.travel_date.isoformat() if latest is not None else None
            )
            body["register_last_ticket_code"] = latest.ticket_code if latest is not None else None
            body["register_last_ticket_status"] = latest.status if latest is not None else None
            leave = session.scalar(
                select(TicketRow)
                .where(*taken, TicketRow.leave_end_date.is_not(None))
                .order_by(TicketRow.leave_end_date.desc(), TicketRow.created_at.desc())
                .limit(1)
            )
            body["last_leave_start_date"] = (
                leave.leave_start_date.isoformat()
                if leave is not None and leave.leave_start_date is not None
                else None
            )
            body["last_leave_end_date"] = (
                leave.leave_end_date.isoformat() if leave is not None else None
            )
            body["last_leave_ticket_code"] = leave.ticket_code if leave is not None else None
            came_back = (
                session.scalar(
                    select(LeaveReturnRow.actual_return_date).where(
                        LeaveReturnRow.ticket_id == leave.id,
                        LeaveReturnRow.deleted_at.is_(None),
                    )
                )
                if leave is not None
                else None
            )
            body["last_leave_returned_on"] = came_back.isoformat() if came_back else None
        if (
            employee_id is not None
            and settings.loan_recovery_method == "auto_deduct"
            and settings.loan_recovery_priority == "before_accrual"
        ):
            outstanding = session.scalar(
                select(func.coalesce(func.sum(LoanRow.outstanding), 0)).where(
                    LoanRow.employee_id == employee_id,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.status == "active",
                )
            ) or Decimal("0")
            outstanding = Decimal(str(outstanding))
            if outstanding > 0:
                gross = Decimal(str(body.get("final_entitlement_amount") or 0))
                net = max(Decimal("0"), quantize_money(gross - outstanding))
                body["loan_offset"] = _decimal_text(outstanding)
                body["final_entitlement_amount"] = _decimal_text(net)
                body["entitlement_amount"] = _decimal_text(net)
                body["airfare_entitlement_amount"] = _decimal_text(net)
                body["policy_notes"] = [
                    *body.get("policy_notes", []),
                    f"Auto-deduct: {outstanding} outstanding loan netted from entitlement",
                ]
        return body

    @app.get("/v1/fares/check")
    def fare_check(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
        origin: Annotated[str, Query(min_length=3, max_length=3)],
        destination: Annotated[str, Query(min_length=3, max_length=3)],
        amount: Annotated[Decimal, Query(ge=0)],
        as_of: date | None = None,
        exclude_ticket_id: str | None = None,
    ) -> dict[str, Any]:
        from airfare_management.application.fare_policy import check_fare

        return check_fare(
            session,
            origin,
            destination,
            amount,
            as_of or date.today(),
            exclude_ticket_id=exclude_ticket_id,
        )

    @app.post("/v1/allocations/preview")
    def allocation_preview(
        payload: AllocationPreviewRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        query = _allocation_query(
            session,
            employee_id=payload.employee_id,
            as_of_date=payload.as_of_date,
            date_of_joining=payload.date_of_joining,
            last_ticket_date=payload.last_ticket_date,
            opening_balance_days=payload.opening_balance_days,
            opening_balance_amount=payload.opening_balance_amount,
            employee_custom_rate=payload.employee_custom_rate,
            pay_group_rate=payload.pay_group_rate,
            global_company_preference_rate=payload.global_company_preference_rate,
            global_company_preference_days=payload.global_company_preference_days,
            max_entitlement_cap_rate=payload.max_entitlement_cap_rate,
            requested_ticket_amount=payload.requested_ticket_amount,
            excess_option=payload.excess_option,
            tenure_months=payload.tenure_months,
            emi_amount=payload.emi_amount,
        )
        return _decorate_allocation(
            session, AllocationQueryHandler().handle(query), query, payload.employee_id
        )

    @app.post("/v1/allocations/issue", status_code=201)
    def allocation_issue(
        payload: AllocationIssueRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
    ) -> dict[str, Any]:
        if payload.origin_code.upper() == payload.destination_code.upper():
            raise DomainError("invalid_route", "Origin and destination must differ.")
        _assert_no_same_date_ticket(session, payload.employee_id, payload.as_of_date)
        _assert_ticket_date_order(session, payload.employee_id, payload.as_of_date)
        ess_request: EssRequestRow | None = None
        if payload.ess_request_id is not None:
            ess_request = session.get(EssRequestRow, str(payload.ess_request_id))
            if ess_request is None or ess_request.deleted_at is not None:
                raise DomainError("not_found", "ESS request not found.")
            if ess_request.employee_id != payload.employee_id:
                raise DomainError(
                    "ess_employee_mismatch", "This ESS request belongs to another employee."
                )
            if ess_request.status != "approved" or ess_request.ticket_id:
                raise DomainError(
                    "ess_not_approved",
                    "Only an approved ESS request without a ticket can be allocated.",
                )
        query = _allocation_query(
            session,
            employee_id=payload.employee_id,
            as_of_date=payload.as_of_date,
            date_of_joining=None,
            last_ticket_date=None,
            opening_balance_days=None,
            opening_balance_amount=None,
            employee_custom_rate=None,
            pay_group_rate=None,
            global_company_preference_rate=None,
            global_company_preference_days=None,
            max_entitlement_cap_rate=None,
            requested_ticket_amount=payload.requested_ticket_amount,
            excess_option=payload.excess_option,
            tenure_months=payload.tenure_months,
            emi_amount=payload.emi_amount,
        )
        preview = AllocationQueryHandler().handle(query)
        entitlement = preview.entitlement
        settlement = preview.settlement
        policy = load_policy(session)
        if settlement is None:
            excess = max(
                Decimal("0"),
                payload.requested_ticket_amount - entitlement.final_entitlement_amount,
            )
            if excess > 0:
                raise DomainError(
                    "settlement_required",
                    "Ticket amount exceeds entitlement. Choose Self paid by employee, "
                    "Fully company paid, Make loan, or Entitlement amount.",
                )
            settlement = settle_excess_ticket(
                payload.requested_ticket_amount,
                entitlement.final_entitlement_amount,
                ExcessSettlementOption.SELF_PAID,
            )
        if (
            settlement.option is ExcessSettlementOption.ENTITLEMENT_AMOUNT
            and entitlement.final_entitlement_amount <= 0
        ):
            raise DomainError(
                "entitlement_amount_unavailable",
                "Entitlement amount is unavailable because this employee has no "
                "positive entitlement balance. Choose Self paid, Fully company paid, "
                "or Make loan.",
            )
        excess_cost = max(
            Decimal("0"),
            payload.requested_ticket_amount - entitlement.final_entitlement_amount,
        )
        if excess_cost > 0 and not policy.negative_balance_allowed:
            if is_loan_settlement(settlement.option):
                raise DomainError(
                    "negative_balance_forbidden",
                    "Negative balances are disabled. Reduce the ticket amount or choose "
                    "a settlement that does not create a loan.",
                )
        if (
            not policy.partial_claim_allowed
            and settlement.option
            in {
                ExcessSettlementOption.SELF_PAID,
                ExcessSettlementOption.ENTITLEMENT_AMOUNT,
            }
            and excess_cost > 0
        ):
            raise DomainError(
                "partial_claim_forbidden",
                "Partial claims are disabled. Cover the full ticket with entitlement, "
                "a loan, or company-paid settlement.",
            )
        if not policy.advance_booking_allowed and payload.as_of_date > date.today():
            raise DomainError(
                "advance_booking_forbidden",
                "Advance booking is disabled. Travel date cannot be in the future.",
            )
        if (
            policy.loan_recovery_method == "auto_deduct"
            and policy.loan_recovery_priority == "after_accrual"
            and _employee_has_open_loan(session, payload.employee_id)
        ):
            raise DomainError(
                "loan_blocks_claim",
                "An outstanding loan must be cleared before new claims "
                "(recovery priority: after accrual).",
            )
        # Always store the Allocation ticket fare (requested). Settlement / drawn
        # entitlement handle the cap — do not overwrite ticket_cost for ENTITLEMENT_AMOUNT
        # or reports and Allocation disagree on the fare.
        issued_ticket_cost = payload.requested_ticket_amount
        drawn_entitlement = ticket_drawn_amount(
            issued_ticket_cost, entitlement.final_entitlement_amount, settlement.option
        )
        approval_ref = str(payload.manager_approval or "").strip()
        employee_row = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == payload.employee_id,
                EmployeeRow.deleted_at.is_(None),
            )
        )
        wa_plan = _resolve_allocation_wa_recipients(
            manager_sources=[payload.manager_whatsapp_numbers, payload.manager_whatsapp],
            employee=employee_row,
            session=session,
        )
        wa_recipients = list(wa_plan["recipients"])
        settings = get_settings()
        notify_wa = bool(getattr(payload, "notify_whatsapp", False))
        if notify_wa and settings.evolution_enabled and not wa_recipients:
            raise DomainError(
                "manager_whatsapp_required",
                "No WhatsApp recipients resolved. Set the manager/HR/MD lists in Settings, "
                "or ensure the employee master WhatsApp is on file.",
            )
        if is_loan_settlement(settlement.option) and not approval_ref:
            raise DomainError(
                "manager_approval_required",
                "Loan settlement requires approval authority / manager reference before issue.",
            )
        year_start = date(payload.as_of_date.year, 1, 1)
        prior_tickets = session.scalar(
            select(func.count())
            .select_from(TicketRow)
            .where(
                TicketRow.employee_id == payload.employee_id,
                TicketRow.deleted_at.is_(None),
                TicketRow.travel_date >= year_start,
                TicketRow.travel_date <= payload.as_of_date,
                TicketRow.status.in_(("draft", "submitted", "approved", "paid")),
            )
        )
        if int(prior_tickets or 0) >= 1 and not approval_ref:
            raise DomainError(
                "manager_approval_required",
                "Second (or later) ticket in the travel year requires approval authority "
                "before issue. Each issued allocation counts as one claim "
                "(round trip going+return as one ticket = one claim).",
            )
        from airfare_management.application.fare_policy import check_fare

        fare = check_fare(
            session,
            payload.origin_code,
            payload.destination_code,
            payload.requested_ticket_amount,
            payload.as_of_date,
        )
        fare_reason = payload.fare_reason.strip()
        if fare["reason_required"] and not fare_reason:
            raise DomainError(
                "fare_reason_required",
                f"Fare check is red: {fare['message']} Enter the reason for the higher fare.",
            )
        if fare["reason_required"] and not approval_ref:
            raise DomainError(
                "fare_approval_required",
                f"Fare check is red: {fare['message']} Enter the approval authority.",
            )
        note_parts: list[str] = []
        note_parts.append(f"Trip type: {_trip_type_label(payload.trip_type, payload.notes)}")
        if fare["light"] in {"amber", "red"}:
            note_parts.append(f"Fare check: {fare['light'].upper()} - {fare['message']}")
        if fare_reason:
            note_parts.append(f"Fare reason: {fare_reason}")
        if payload.leave_start_date is not None and payload.leave_end_date is not None:
            note_parts.append(
                f"Leave: {payload.leave_start_date.isoformat()} → "
                f"{payload.leave_end_date.isoformat()}"
            )
        if approval_ref:
            note_parts.append(f"Approval authority: {approval_ref}")
        if ess_request is not None:
            note_parts.append(f"ESS request: {ess_request.id}")
        if wa_recipients:
            note_parts.append(f"WhatsApp fan-out: {', '.join(wa_recipients)}")
        user_notes = str(payload.notes or "").strip()
        if user_notes:
            note_parts.append(user_notes)
        composed_notes = "\n".join(note_parts)
        # SELF_PAID_FULL / COMPANY_PAID: settlement excess is 0 (nothing recovered from
        # the employee / pot). Store fare−pot as a marker so Ticket Cost can rebuild funds.
        stored_excess = settlement.excess_cost
        if settlement.option in {
            ExcessSettlementOption.SELF_PAID_FULL,
            ExcessSettlementOption.COMPANY_PAID,
        }:
            stored_excess = max(
                Decimal("0"),
                issued_ticket_cost - entitlement.final_entitlement_amount,
            )
        ticket = TicketRow(
            employee_id=payload.employee_id,
            travel_date=payload.as_of_date,
            origin_code=payload.origin_code.upper(),
            destination_code=payload.destination_code.upper(),
            ticket_cost=issued_ticket_cost,
            entitlement=drawn_entitlement,
            company_paid=settlement.company_payout,
            excess_handling=settlement.option.value,
            scenario=entitlement.scenario.value,
            accrued_days=entitlement.accrued_days,
            daily_rate=entitlement.daily_rate,
            airfare_rate=entitlement.airfare_rate,
            rate_source=entitlement.rate_source.value,
            excess_cost=stored_excess,
            employee_payable=settlement.employee_payable,
            company_payout=settlement.company_payout,
            last_ticket_date=entitlement.last_ticket_date,
            as_of_date=payload.as_of_date,
            leave_start_date=payload.leave_start_date,
            leave_end_date=payload.leave_end_date,
            tenure_months=settlement.tenure_months,
            # Trip purpose (FINAL / RETURN_LATER / RETURN_BACK) is encoded in notes —
            # tickets table has no trip_type column; reporting parses notes.
            # Entry lands in Waiting for approval; Approve → Waiting for payment → Paid.
            status="submitted",
            notes=composed_notes,
        )
        session.add(ticket)
        session.flush()
        ess_whatsapp: dict[str, Any] | None = None
        if ess_request is not None:
            _ess_claim_version(session, ess_request, ess_request.version)
            ess_request.ticket_id = ticket.id
            ess_request.status = "allocated"
            if payload.notify_whatsapp:
                ess_whatsapp = _notify_ess_whatsapp(session, ess_request, "allocated", ticket=ticket)
        loan = None
        if (
            is_loan_settlement(settlement.option)
            and settlement.loan_principal is not None
            and settlement.emi is not None
            and settlement.tenure_months is not None
        ):
            loan = _new_settlement_loan(
                session,
                employee_id=payload.employee_id,
                ticket_id=ticket.id,
                principal=settlement.loan_principal,
                rate=policy.loan_interest_rate,
                settlement=settlement,
                first_due=_first_of_next_month(payload.as_of_date),
            )
        from airfare_management.infrastructure import finance_ledger as finance_gl

        if employee_row is not None:
            finance_gl.safe_post(
                session,
                finance_gl.post_ticket_issue,
                company_id=employee_row.company_id,
                employee_id=payload.employee_id,
                ticket_id=ticket.id,
                entry_date=payload.as_of_date,
                company_payout=settlement.company_payout,
                loan_principal=settlement.loan_principal,
                employee_payable=settlement.employee_payable,
                ticket_cost=issued_ticket_cost,
                excess_handling=settlement.option.value,
                entitlement_drawn=drawn_entitlement,
                actor="system",
            )
        body = _decorate_allocation(session, preview, query, payload.employee_id)
        if not notify_wa:
            whatsapp_notify = {
                "attempted": False,
                "skipped": "notify_disabled",
                "recipients": list(wa_recipients),
                **{k: wa_plan[k] for k in ("managers", "employee", "include_employee", "employee_on_file")},
            }
        elif bool(getattr(payload, "defer_whatsapp", False)):
            whatsapp_notify = {
                "attempted": False,
                "deferred": True,
                "skipped": "defer_whatsapp",
                "recipients": list(wa_recipients),
                **{k: wa_plan[k] for k in ("managers", "employee", "include_employee", "employee_on_file")},
            }
        else:
            whatsapp_notify = _notify_allocation_whatsapp(
                manager_wa=wa_recipients,
                approval_ref=approval_ref,
                ticket=ticket,
                employee=employee_row,
                session=session,
                attachment_root=attachment_root,
                linked_loan=loan,
                prepared_by=claims.username or "",
                purpose="issue",
                trip_type=payload.trip_type,
                include_slip=bool(getattr(payload, "wa_include_slip", True)),
                include_ticket_doc=bool(getattr(payload, "wa_include_ticket_doc", True)),
                include_leave_doc=bool(getattr(payload, "wa_include_leave_doc", True)),
                include_merged=bool(getattr(payload, "wa_include_merged", False)),
            )
            whatsapp_notify.update(
                {k: wa_plan[k] for k in ("managers", "employee", "include_employee", "employee_on_file")}
            )
        body.update(
            {
                "id": ticket.id,
                "ticket_id": ticket.id,
                **_ticket_display(ticket),
                **_loan_display(loan),
                "status": ticket.status,
                "version": ticket.version,
                "message": _allocation_saved_message(ticket, loan),
                "whatsapp": whatsapp_notify,
                "ess_whatsapp": ess_whatsapp,
                "fare_check": fare,
            }
        )
        return body

    def _ticket_slip_pdf(
        session: Session,
        ticket_id: str,
        username: str | None,
        claims: Claims | None = None,
    ) -> tuple[bytes, str]:
        """Render a saved ticket's A4 allocation slip; returns the PDF and the employee code."""
        ticket = session.scalar(
            select(TicketRow).where(TicketRow.id == ticket_id, TicketRow.deleted_at.is_(None))
        )
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        linked_loan = _active_source_loan(session, ticket.id)
        employee = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == ticket.employee_id,
                EmployeeRow.deleted_at.is_(None),
            )
        )
        company_id, body = _build_ticket_allocation_print_data(
            session,
            ticket,
            employee,
            linked_loan,
            prepared_by=username,
        )
        if company_id is None:
            raise HTTPException(status_code=400, detail="No company found for allocation print")
        # Tenant gate: non-admin users cannot pull another company's ticket PDF by UUID.
        if claims is not None:
            enforce_company_scope(
                session,
                roles=claims.roles,
                user_id=str(claims.subject),
                company_id=str(company_id),
            )
        pdf = render_allocation_print_pdf(
            session,
            branding_root=attachment_root / "branding",
            company_id=company_id,
            data=body,
            prepared_by=username,
        )
        return pdf, str(body.get("employee_code") or "allocation")

    @app.get("/v1/allocations/whatsapp/policy")
    def get_allocation_whatsapp_policy(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        """Allocation WhatsApp send rules (one PDF pack by default)."""
        from airfare_management.application.allocation_whatsapp import load_allocation_wa_policy

        return load_allocation_wa_policy(session).to_dict()

    @app.put("/v1/allocations/whatsapp/policy")
    def put_allocation_whatsapp_policy(
        payload: AllocationWhatsAppPolicyRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        from airfare_management.application.allocation_whatsapp import save_allocation_wa_policy

        try:
            policy = save_allocation_wa_policy(
                session,
                {
                    "attachment_mode": payload.attachment_mode,
                    "send_text": payload.send_text,
                    "caption_style": payload.caption_style,
                    "include_employee": payload.include_employee,
                },
            )
        except ValueError as exc:
            raise DomainError("invalid_wa_policy", str(exc)) from exc
        return policy.to_dict()

    @app.post("/v1/allocations/{ticket_id}/whatsapp/preview")
    def preview_allocation_whatsapp(
        ticket_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        """Dry-run: show text + the single attachment plan without sending."""
        from airfare_management.application.allocation_whatsapp import (
            build_allocation_wa_caption,
            build_allocation_wa_text,
            load_allocation_wa_policy,
        )

        policy = load_allocation_wa_policy(session)
        ticket = session.scalar(
            select(TicketRow).where(TicketRow.id == str(ticket_id), TicketRow.deleted_at.is_(None))
        )
        if ticket is None:
            raise DomainError("not_found", "Ticket not found.")
        employee = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == ticket.employee_id,
                EmployeeRow.deleted_at.is_(None),
            )
        )
        slip, code = _ticket_slip_pdf(session, str(ticket_id), claims.username, claims=claims)
        ticket_code = str(ticket.ticket_code or ticket.id)
        pack = False
        attachment_kind = "a4_pdf"
        size = len(slip)
        filename = f"airfare-allocation-{code}-{ticket_code}.pdf"
        if policy.attachment_mode == "single_pack":
            merged_doc = _build_allocation_merged_whatsapp_doc(
                session,
                attachment_root,
                str(ticket.id),
                slip=slip,
                code=ticket_code[:64],
            )
            if merged_doc and merged_doc.get("bytes"):
                pack = True
                attachment_kind = "merged_pack"
                size = len(merged_doc["bytes"])
                filename = f"airfare-allocation-{code}-{ticket_code}.pdf"
        emp_label = f"{employee.code} — {employee.full_name}" if employee else ""
        text = build_allocation_wa_text(
            purpose="issue",
            ticket_code=ticket_code,
            employee_label=emp_label,
            travel_date=ticket.travel_date,
            leave_start=getattr(ticket, "leave_start_date", None),
            leave_end=getattr(ticket, "leave_end_date", None),
            origin=str(ticket.origin_code or ""),
            destination=str(ticket.destination_code or ""),
            trip_label="",
            ticket_amount=ticket.ticket_cost,
            entitlement=ticket.entitlement,
            excess=ticket.excess_cost,
            settlement=ticket.excess_handling,
            approval_ref="",
            pack_attached=pack,
            style=policy.caption_style,
        )
        caption = build_allocation_wa_caption(
            ticket_code=ticket_code, style=policy.caption_style, pack=pack
        )
        wa_plan = _resolve_allocation_wa_recipients(
            manager_sources=[],
            employee=employee,
            session=session,
        )
        return {
            "policy": policy.to_dict(),
            "ticket_id": str(ticket.id),
            "ticket_code": ticket_code,
            "text": text if policy.send_text else "",
            "caption": caption,
            "attachments": [
                {
                    "kind": attachment_kind,
                    "filename": filename,
                    "size_bytes": size,
                    "pack": pack,
                }
            ],
            "attachments_count": 1,
            "rule": (
                "Settings distribution (managers/HR/MD) + employee master (when on file) "
                "· one PDF pack."
            ),
            "recipients": wa_plan,
            "employee": {
                "id": str(employee.id) if employee else None,
                "code": employee.code if employee else None,
                "name": employee.full_name if employee else None,
                "whatsapp_mobile": getattr(employee, "whatsapp_mobile", None) if employee else None,
            },
        }

    @app.get("/v1/allocations/{ticket_id}/documents.pdf")
    def allocation_documents_pdf(
        ticket_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> Response:
        """One PDF: allocation slip, then latest ticket document, then leave settlement."""
        slip, code = _ticket_slip_pdf(session, str(ticket_id), claims.username, claims=claims)
        parts, _missing = _allocation_merge_parts(
            session, attachment_root, str(ticket_id), slip=slip, code=code
        )
        merged = merge_documents(parts)
        return Response(
            content=merged.pdf,
            media_type="application/pdf",
            headers={
                # inline so the allocation viewer can preview; download still works via filename
                "Content-Disposition": f'inline; filename="airfare-documents-{code}.pdf"',
                "X-Content-Type-Options": "nosniff",
                "X-Documents-Merged": str(len(parts) - len(merged.skipped)),
                "X-Documents-Skipped": str(len(merged.skipped)),
                "Cache-Control": "no-store",
            },
        )

    @app.post("/v1/allocations/print")
    @app.post("/v1/allocations/print.pdf")
    def allocation_print_pdf(
        payload: AllocationPrintRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> Response:
        """Generate a professional A4 airfare allocation print PDF from MSSQL."""
        employee_id = payload.employee_id
        as_of_date = payload.as_of_date
        requested_ticket_amount = payload.requested_ticket_amount
        excess_option = payload.excess_option
        tenure_months = payload.tenure_months
        origin_code = payload.origin_code.upper()
        destination_code = payload.destination_code.upper()
        notes = payload.notes
        ticket_code = payload.ticket_code
        status = payload.status

        if payload.ticket_id is not None:
            pdf, code = _ticket_slip_pdf(
                session, str(payload.ticket_id), claims.username, claims=claims
            )
            filename = f"airfare-allocation-{code}.pdf"
            return Response(
                content=pdf,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )

        query = _allocation_query(
            session,
            employee_id=employee_id,
            as_of_date=as_of_date,
            date_of_joining=payload.date_of_joining,
            last_ticket_date=payload.last_ticket_date,
            opening_balance_days=payload.opening_balance_days,
            opening_balance_amount=payload.opening_balance_amount,
            employee_custom_rate=payload.employee_custom_rate,
            pay_group_rate=payload.pay_group_rate,
            global_company_preference_rate=payload.global_company_preference_rate,
            global_company_preference_days=payload.global_company_preference_days,
            max_entitlement_cap_rate=payload.max_entitlement_cap_rate,
            requested_ticket_amount=requested_ticket_amount,
            excess_option=excess_option,
            tenure_months=tenure_months,
            emi_amount=payload.emi_amount,
        )
        body = _decorate_allocation(
            session, AllocationQueryHandler().handle(query), query, employee_id
        )
        company_id: str | None = None
        reporting_officer = ""
        employee = None
        if employee_id is not None:
            employee = session.scalar(
                select(EmployeeRow).where(
                    EmployeeRow.id == employee_id,
                    EmployeeRow.deleted_at.is_(None),
                )
            )
        company = _company_for_allocation_print(session, employee)
        if employee is not None:
            reporting_officer = _reporting_officer_name(session, employee)
        if company is not None:
            company_id = company.id
        if as_of_date is None:
            raise HTTPException(status_code=400, detail="as_of_date is required for allocation print")
        body.update(
            {
                "as_of_date": as_of_date.isoformat(),
                "origin_code": origin_code,
                "destination_code": destination_code,
                "notes": notes,
                "ticket_code": ticket_code or body.get("ticket_code"),
                "status": status or body.get("status") or "APPROVED",
                "reporting_officer": reporting_officer or body.get("reporting_officer"),
                "prepared_by": claims.username,
            }
        )
        if employee is not None:
            body.setdefault("employee_code", employee.code)
            body.setdefault("employee_name", employee.full_name)
            body.setdefault("arabic_name", getattr(employee, "arabic_name", None) or "")
            body.setdefault("nationality", employee.nationality)
            body.setdefault("department", employee.department)
            body.setdefault("designation", employee.designation)
            body.setdefault("pay_group", employee.pay_group)
            body.setdefault("branch", employee.branch)
            body.setdefault("join_date", employee.join_date.isoformat() if employee.join_date else None)
        if company_id is None:
            raise HTTPException(status_code=400, detail="No company found for allocation print")
        branding_root = Path(config.attachment_root).resolve() / "branding"
        pdf = render_allocation_print_pdf(
            session,
            branding_root=branding_root,
            company_id=company_id,
            data=body,
            prepared_by=claims.username,
        )
        code = body.get("employee_code") or "allocation"
        filename = f"airfare-allocation-{code}.pdf"
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/v1/entitlement-rates")
    def entitlement_rates(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> list[dict[str, Any]]:
        return [
            _row(
                item,
                "id",
                "scope_type",
                "scope_id",
                "amount",
                "effective_from",
                "effective_to",
                "cap_amount",
                "version",
            )
            for item in session.scalars(
                select(EntitlementRateRow)
                .where(EntitlementRateRow.deleted_at.is_(None))
                .order_by(EntitlementRateRow.effective_from.desc())
            )
        ]

    @app.post("/v1/entitlement-rates", status_code=201)
    def create_entitlement_rate(
        payload: RateCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        if payload.effective_to is not None and payload.effective_to < payload.effective_from:
            raise DomainError("invalid_date_range", "Effective-to cannot precede effective-from.")
        scope_id = "" if payload.scope_type == "global" else payload.scope_id.strip()
        if payload.scope_type != "global" and not scope_id:
            raise DomainError("scope_required", "Scope id is required for company, group, and employee rates.")
        now = datetime.now(UTC)
        prior_end = payload.effective_from - timedelta(days=1)
        for row in session.scalars(
            select(EntitlementRateRow).where(
                EntitlementRateRow.deleted_at.is_(None),
                EntitlementRateRow.scope_type == payload.scope_type,
                EntitlementRateRow.scope_id == scope_id,
            )
        ):
            if row.effective_from >= payload.effective_from:
                row.deleted_at = now
                row.version += 1
            elif row.effective_to is None or row.effective_to >= payload.effective_from:
                row.effective_to = prior_end if prior_end >= row.effective_from else row.effective_from
                row.version += 1
        item = EntitlementRateRow(**{**payload.model_dump(), "scope_id": scope_id})
        session.add(item)
        session.flush()
        return _row(
            item,
            "id",
            "scope_type",
            "scope_id",
            "amount",
            "effective_from",
            "effective_to",
            "cap_amount",
            "version",
        )

    @app.put("/v1/entitlement-rates/{rate_id}")
    def update_entitlement_rate(
        rate_id: UUID,
        payload: RateUpdate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(EntitlementRateRow, str(rate_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Entitlement rate not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The rate was modified by another user.")
        if payload.effective_to is not None and payload.effective_to < payload.effective_from:
            raise DomainError("invalid_date_range", "Effective-to cannot precede effective-from.")
        item.amount = payload.amount
        item.effective_from = payload.effective_from
        item.effective_to = payload.effective_to
        item.cap_amount = payload.cap_amount
        item.version += 1
        session.flush()
        return _row(
            item,
            "id",
            "scope_type",
            "scope_id",
            "amount",
            "effective_from",
            "effective_to",
            "cap_amount",
            "version",
        )

    @app.delete("/v1/entitlement-rates/{rate_id}", status_code=204)
    def delete_entitlement_rate(
        rate_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = session.get(EntitlementRateRow, str(rate_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Entitlement rate not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The rate was modified by another user.")
        item.deleted_at = datetime.now(UTC)
        item.version += 1
        return Response(status_code=204)

    @app.post("/v1/loans/preview")
    def loan_preview(
        payload: LoanPreviewRequest,
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        terms = resolve_loan_terms(
            payload.principal,
            payload.annual_rate,
            installments=payload.installments,
            fixed_payment=payload.emi_amount,
        )
        return {
            "monthly_installment": terms.payment,
            "installments": terms.installments,
            "last_installment": terms.last_payment,
            "total_payable": terms.total_payable,
            "total_interest": terms.total_interest,
            "repayment_basis": terms.basis,
        }

    @app.post("/v1/loans/run-emi")
    def run_emi(
        payload: RunEmiRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        employee = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == payload.employee_id, EmployeeRow.deleted_at.is_(None)
            )
        )
        if employee is None:
            raise DomainError("not_found", "Employee not found.")
        loans = list(
            session.scalars(
                select(LoanRow)
                .where(
                    LoanRow.employee_id == payload.employee_id,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.status.in_(("active", "deferred")),
                )
                .order_by(LoanRow.created_at.desc(), LoanRow.id)
            )
        )
        if not loans:
            return {
                "employee_id": str(payload.employee_id),
                "employee_code": employee.code,
                "employee_name": employee.full_name,
                "loans": [],
                "message": (
                    "No active loan exists for this employee. Create a loan from the Airfare "
                    "Allocation Engine by choosing Make loan when the ticket amount exceeds "
                    "entitlement."
                ),
            }
        repo = LoanRepository(session)
        results: list[dict[str, Any]] = []
        for loan in loans:
            plan = _loan_plan(session, loan)
            fresh = [part for part in plan if isinstance(part, LoanInstallment)]
            if fresh:
                repo.replace_schedule(loan.id, fresh)
            results.append(
                {
                    "loan_id": loan.id,
                    "loan_number": loan.loan_number,
                    "loan_code": loan.loan_code,
                    "principal": loan.principal,
                    "annual_rate": loan.annual_rate,
                    "installments": loan.installments,
                    "monthly_installment": loan.monthly_installment,
                    "outstanding": loan.outstanding,
                    "status": loan.status,
                    "first_due_date": loan.first_due_date,
                    **_loan_terms_payload(loan, plan),
                    "schedule": _loan_schedule_payload(loan, plan),
                }
            )
        return {
            "employee_id": str(payload.employee_id),
            "employee_code": employee.code,
            "employee_name": employee.full_name,
            "loans": results,
            "message": None,
        }

    @app.get("/v1/loans")
    def loans(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        search: Annotated[str, Query(max_length=100)] = "",
        status: Literal["active", "settled", "deferred"] | None = None,
        employee_id: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort_by: Literal["created_at", "principal", "outstanding", "status"] = "created_at",
        sort_order: Literal["asc", "desc"] = "desc",
    ) -> list[dict[str, Any]]:
        query = select(LoanRow).where(LoanRow.deleted_at.is_(None))
        scope = scoped_employee_id(session, claims)
        joined_employee = False
        if scope is not None:
            query = query.where(LoanRow.employee_id == scope)
        elif employee_id is not None:
            query = query.where(LoanRow.employee_id == employee_id)
        else:
            company_scope = scoped_company_id(
                session, roles=claims.roles, user_id=str(claims.subject)
            )
            if company_scope is not None:
                query = query.join(EmployeeRow, LoanRow.employee_id == EmployeeRow.id).where(
                    EmployeeRow.company_id == company_scope
                )
                joined_employee = True
        if search:
            term = f"%{search}%"
            if not joined_employee:
                query = query.join(EmployeeRow, LoanRow.employee_id == EmployeeRow.id)
            query = query.where(
                EmployeeRow.code.ilike(term) | EmployeeRow.full_name.ilike(term)
            )
        if status is not None:
            query = query.where(LoanRow.status == status)
        sort_column = {
            "created_at": LoanRow.created_at,
            "principal": LoanRow.principal,
            "outstanding": LoanRow.outstanding,
            "status": LoanRow.status,
        }[sort_by]
        ordering = sort_column.desc() if sort_order == "desc" else sort_column.asc()
        items = list(
            session.scalars(query.order_by(ordering, LoanRow.id).limit(limit).offset(offset))
        )
        paid_by_loan = {
            loan_id: (total, last_paid)
            for loan_id, total, last_paid in session.execute(
                select(
                    LoanPaymentRow.loan_id,
                    func.coalesce(func.sum(LoanPaymentRow.amount), 0),
                    func.max(LoanPaymentRow.paid_on),
                )
                .where(
                    LoanPaymentRow.loan_id.in_([item.id for item in items] or ["__none__"]),
                    LoanPaymentRow.deleted_at.is_(None),
                )
                .group_by(LoanPaymentRow.loan_id)
            ).all()
        }
        entries_by_loan = dict(
            session.execute(
                select(LoanPaymentRow.loan_id, func.count())
                .where(LoanPaymentRow.loan_id.in_([item.id for item in items] or ["__none__"]))
                .group_by(LoanPaymentRow.loan_id)
            ).all()
        )
        stored_plans = LoanRepository(session).schedules([item.id for item in items])
        return _attach_employees(
            session,
            [
                {
                    **_row(
                        item,
                        "id",
                        "employee_id",
                        "source_ticket_id",
                        "principal",
                        "annual_rate",
                        "installments",
                        "monthly_installment",
                        "outstanding",
                        "status",
                        "deferred_until",
                        "first_due_date",
                        "version",
                    ),
                    **_loan_terms_payload(
                        item, _plan_from(item, stored_plans.get(item.id, ()))
                    ),
                    "loan_number": item.loan_number,
                    "loan_code": item.loan_code,
                    "paid_amount": quantize_money(
                        Decimal(str(paid_by_loan.get(item.id, (0, None))[0]))
                    ),
                    "last_paid_on": paid_by_loan.get(item.id, (0, None))[1],
                    "payment_entries": int(entries_by_loan.get(item.id, 0)),
                    "format": conditional_format(status=item.status, amount=item.outstanding),
                }
                for item in items
            ],
        )

    @app.post("/v1/loans", status_code=201)
    def create_loan(
        payload: LoanCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        terms = resolve_loan_terms(
            payload.principal,
            payload.annual_rate,
            installments=payload.installments,
            fixed_payment=payload.emi_amount,
        )
        _require_active_employee(session, payload.employee_id)
        item = LoanRow(
            **payload.model_dump(exclude={"installments", "emi_amount"}),
            installments=terms.installments,
            monthly_installment=terms.payment,
            repayment_basis=terms.basis,
            outstanding=payload.principal,
        )
        session.add(item)
        session.flush()
        LoanRepository(session).replace_schedule(
            item.id,
            build_amortization_schedule(
                item.principal,
                item.annual_rate,
                item.installments,
                item.first_due_date,
                payment=terms.payment,
            ),
        )
        if not item.source_ticket_id:
            from airfare_management.infrastructure import finance_ledger as finance_gl

            employee_row = session.scalar(
                select(EmployeeRow).where(
                    EmployeeRow.id == payload.employee_id,
                    EmployeeRow.deleted_at.is_(None),
                )
            )
            if employee_row is not None:
                finance_gl.safe_post(
                    session,
                    finance_gl.post_loan_disbursement,
                    company_id=employee_row.company_id,
                    employee_id=payload.employee_id,
                    loan_id=item.id,
                    entry_date=payload.first_due_date,
                    principal=payload.principal,
                    actor="system",
                )
        return {
            **_row(
                item,
                "id",
                "employee_id",
                "principal",
                "installments",
                "monthly_installment",
                "outstanding",
                "status",
                "first_due_date",
                "version",
            ),
            "repayment_basis": terms.basis,
            "last_installment": terms.last_payment,
            "loan_number": item.loan_number,
            "loan_code": item.loan_code,
        }

    @app.post("/v1/loans/opening", status_code=201)
    def create_opening_loan_route(
        payload: OpeningLoanCreate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        """Bring a part-paid loan forward. Posts the balance to opening equity, not to cash."""
        from airfare_management.application.opening_loans import create_opening_loan

        return create_opening_loan(
            session,
            employee_id=payload.employee_id,
            principal=payload.principal,
            already_paid=payload.already_paid,
            annual_rate=payload.annual_rate,
            installments=payload.installments,
            emi_amount=payload.emi_amount,
            first_due_date=payload.first_due_date,
            as_of=payload.as_of or date.today(),
            actor=str(claims.subject),
        )

    @app.get("/v1/loans/{loan_id}/schedule")
    def loan_schedule(
        loan_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> list[dict[str, Any]]:
        item = session.get(LoanRow, loan_id)
        if item is None:
            raise HTTPException(404, "Loan not found.")
        return _loan_schedule_payload(item, _loan_plan(session, item))

    @app.get("/v1/loans/{loan_id}/payments")
    def loan_payments(
        loan_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        include_reversed: bool = False,
    ) -> list[dict[str, Any]]:
        from airfare_management.application.loan_payments import payment_ledger

        item = session.get(LoanRow, loan_id)
        scope = scoped_employee_id(session, claims)
        if (
            item is None
            or item.deleted_at is not None
            or (scope is not None and str(item.employee_id) != str(scope))
        ):
            raise DomainError("not_found", "Loan not found.")
        if scope is not None:
            return [{**row, "history": []} for row in payment_ledger(session, item)]
        return payment_ledger(session, item, include_reversed=include_reversed)

    @app.post("/v1/loans/{loan_id}/payments", status_code=201)
    def post_payment(
        loan_id: str,
        payload: PaymentCreate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
    ) -> dict[str, Any]:
        item = session.get(LoanRow, loan_id)
        if item is None:
            raise HTTPException(404, "Loan not found.")
        if payload.amount > item.outstanding:
            raise DomainError("overpayment", "Payment cannot exceed outstanding principal.")
        payment = LoanPaymentRow(loan_id=loan_id, **payload.model_dump())
        item.outstanding -= payload.amount
        item.version += 1
        if item.outstanding == 0:
            item.status = "settled"
        session.add(payment)
        session.flush()
        from airfare_management.infrastructure import finance_ledger as finance_gl

        employee_row = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == item.employee_id,
                EmployeeRow.deleted_at.is_(None),
            )
        )
        if employee_row is not None:
            finance_gl.safe_post(
                session,
                finance_gl.post_loan_recovery,
                company_id=employee_row.company_id,
                employee_id=item.employee_id,
                loan_id=loan_id,
                payment_id=payment.id,
                entry_date=payload.paid_on,
                amount=payload.amount,
                actor="system",
            )
        return {
            "payment_id": payment.id,
            "outstanding": item.outstanding,
            "status": item.status,
            "version": item.version,
        }

    def _locked_payment_guard(session: Session, payment_id: str) -> None:
        payment = session.get(LoanPaymentRow, payment_id)
        if payment is not None:
            _assert_unlocked(session, payment.created_at, "Loan payments")

    @app.put("/v1/loans/{loan_id}/payments/{payment_id}")
    def edit_payment(
        loan_id: UUID,
        payment_id: UUID,
        payload: LoanPaymentEdit,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
    ) -> dict[str, Any]:
        """Correct a paid EMI (amount / date / reference) and rebalance the loan."""
        from airfare_management.application.loan_payments import edit_loan_payment

        _locked_payment_guard(session, str(payment_id))
        return edit_loan_payment(
            session,
            str(loan_id),
            str(payment_id),
            amount=payload.amount,
            paid_on=payload.paid_on,
            reference=payload.reference,
            reason=payload.reason,
            version=payload.version,
            today=date.today(),
        )

    @app.delete("/v1/loans/{loan_id}/payments/{payment_id}")
    def delete_payment(
        loan_id: UUID,
        payment_id: UUID,
        payload: LoanPaymentDelete,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
    ) -> dict[str, Any]:
        """Remove a paid EMI: balance restored, ledger reversed, reason audited."""
        from airfare_management.application.loan_payments import delete_loan_payment

        _locked_payment_guard(session, str(payment_id))
        return delete_loan_payment(
            session,
            str(loan_id),
            str(payment_id),
            reason=payload.reason,
            version=payload.version,
        )

    @app.post("/v1/loans/{loan_id}/defer")
    def defer_loan(
        loan_id: UUID,
        payload: LoanDeferRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(LoanRow, str(loan_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Loan not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The loan was modified by another user.")
        if item.status != "active" or payload.deferred_until <= date.today():
            raise DomainError(
                "invalid_deferment", "Only active loans may be deferred to a future date."
            )
        item.deferred_until = payload.deferred_until
        item.status = "deferred"
        item.first_due_date = payload.deferred_until
        item.version += 1
        LoanRepository(session).replace_schedule(
            item.id, rebuild_loan_plan(item, item.outstanding, item.first_due_date)
        )
        return _row(item, "id", "status", "deferred_until", "version")

    @app.post("/v1/loans/{loan_id}/return")
    def return_loan(
        loan_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        """Resume deferred recovery, or reopen a settled loan by reversing payments.

        Pattern (Frappe/ERPNext): cancel repayment entries, then reopen the loan
        schedule — do not silently mutate settled balances without an explicit return.
        """
        item = session.get(LoanRow, str(loan_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Loan not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The loan was modified by another user.")
        if item.status not in {"deferred", "settled"}:
            raise DomainError(
                "invalid_return",
                "Only deferred or settled loans can be returned to active recovery.",
            )
        reversed_payments = 0
        if item.status == "settled":
            reversed_payments = _reverse_loan_payments(session, item.id)
            item.outstanding = quantize_money(item.principal)
            resume_from = date.today()
        else:
            resume_from = max(date.today(), item.deferred_until or date.today())
        item.status = "active"
        item.deferred_until = None
        item.first_due_date = resume_from
        item.version += 1
        LoanRepository(session).replace_schedule(
            item.id, rebuild_loan_plan(item, item.outstanding, item.first_due_date)
        )
        return {
            **_row(item, "id", "status", "deferred_until", "first_due_date", "outstanding", "version"),
            "reversed_payments": reversed_payments,
        }

    @app.post("/v1/loans/{loan_id}/restructure")
    def restructure_loan(
        loan_id: UUID,
        payload: LoanRestructureRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(LoanRow, str(loan_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Loan not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The loan was modified by another user.")
        if item.status == "settled":
            raise DomainError("invalid_restructure", "A settled loan cannot be restructured.")
        terms = resolve_loan_terms(
            item.outstanding,
            payload.annual_rate,
            installments=payload.installments,
            fixed_payment=payload.emi_amount,
        )
        item.annual_rate = payload.annual_rate
        item.installments = terms.installments
        item.first_due_date = payload.first_due_date
        item.monthly_installment = terms.payment
        item.repayment_basis = terms.basis
        item.status = "active"
        item.deferred_until = None
        item.version += 1
        LoanRepository(session).replace_schedule(
            item.id,
            build_amortization_schedule(
                item.outstanding,
                item.annual_rate,
                item.installments,
                item.first_due_date,
                payment=terms.payment,
            ),
        )
        return {
            **_row(
                item,
                "id",
                "outstanding",
                "annual_rate",
                "installments",
                "monthly_installment",
                "first_due_date",
                "status",
                "version",
            ),
            "repayment_basis": terms.basis,
            "last_installment": terms.last_payment,
        }

    @app.post("/v1/loans/bulk-settle")
    def bulk_settle_loans(
        payload: BulkSettlementRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
    ) -> dict[str, Any]:
        if len({item.loan_id for item in payload.items}) != len(payload.items):
            raise DomainError("duplicate_loan", "A settlement batch cannot repeat a loan.")
        prepared: list[tuple[LoanRow, BulkSettlementItem]] = []
        for settlement in payload.items:
            loan = session.get(LoanRow, str(settlement.loan_id))
            if loan is None or loan.deleted_at is not None:
                raise DomainError("not_found", f"Loan {settlement.loan_id} was not found.")
            if settlement.amount != loan.outstanding:
                raise DomainError(
                    "settlement_mismatch",
                    f"Loan {settlement.loan_id} must be settled for its exact outstanding amount.",
                )
            prepared.append((loan, settlement))
        payment_ids: list[str] = []
        for loan, settlement in prepared:
            payment = LoanPaymentRow(
                loan_id=loan.id,
                amount=settlement.amount,
                paid_on=settlement.paid_on,
                reference=settlement.reference,
            )
            session.add(payment)
            loan.outstanding = Decimal("0")
            loan.status = "settled"
            loan.version += 1
            session.flush()
            payment_ids.append(payment.id)
        return {"settled": len(prepared), "payment_ids": payment_ids}

    @app.delete("/v1/loans/{loan_id}", status_code=204)
    def delete_loan(
        loan_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        item = session.get(LoanRow, str(loan_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Loan not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The loan was modified by another user.")
        _assert_unlocked(session, item.created_at, "Loans")
        from airfare_management.application.opening_loans import OPENING_REFERENCE
        from airfare_management.infrastructure import finance_ledger as finance_gl

        payments = list(
            session.scalars(
                select(LoanPaymentRow).where(
                    LoanPaymentRow.loan_id == item.id,
                    LoanPaymentRow.deleted_at.is_(None),
                )
            )
        )
        if any((payment.reference or "") != OPENING_REFERENCE for payment in payments):
            raise DomainError("loan_has_payments", "A loan with payments cannot be deleted.")
        now = datetime.now(UTC)
        for payment in payments:
            payment.deleted_at = now
            payment.version += 1
        employee = session.get(EmployeeRow, item.employee_id)
        if employee is not None and item.outstanding > 0:
            finance_gl.safe_post(
                session,
                finance_gl.post_loan_opening_reversal,
                company_id=employee.company_id,
                employee_id=item.employee_id,
                loan_id=item.id,
                entry_date=date.today(),
                outstanding=item.outstanding,
                actor="system",
            )
        item.deleted_at = now
        item.version += 1
        return Response(status_code=204)

    @app.put("/v1/preferences")
    def upsert_preference(
        payload: PreferenceUpsert,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        item = session.scalar(
            select(PreferenceRow).where(
                PreferenceRow.scope_type == payload.scope_type,
                PreferenceRow.scope_id == payload.scope_id,
                PreferenceRow.preference_key == payload.preference_key,
                PreferenceRow.deleted_at.is_(None),
            )
        )
        if item is None:
            item = PreferenceRow(**payload.model_dump())
            session.add(item)
        else:
            item.value = payload.value
            item.is_locked = payload.is_locked
            item.version += 1
        session.flush()
        preference_cache.clear()
        return _row(
            item, "id", "scope_type", "scope_id", "preference_key", "value", "is_locked", "version"
        )

    @app.put("/v1/preferences/me")
    def upsert_my_preference(
        payload: MyPreferenceUpsert,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """Self-service appearance preference; ``value=None`` falls back to the company default."""
        item = session.scalar(
            select(PreferenceRow).where(
                PreferenceRow.scope_type == "user",
                PreferenceRow.scope_id == str(claims.subject),
                PreferenceRow.preference_key == payload.preference_key,
                PreferenceRow.deleted_at.is_(None),
            )
        )
        if payload.value is None:
            if item is not None:
                item.deleted_at = datetime.now(UTC)
        elif item is None:
            item = PreferenceRow(
                scope_type="user",
                scope_id=str(claims.subject),
                preference_key=payload.preference_key,
                value=payload.value,
                is_locked=False,
            )
            session.add(item)
        elif item.value != payload.value:
            item.value = payload.value
            item.version += 1
        session.flush()
        preference_cache.clear()
        return {"preference_key": payload.preference_key, "value": payload.value}

    help_ask_last: dict[str, float] = {}

    @app.get("/v1/help/guide")
    def help_guide(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """User guide sections from the MSSQL help library, for the in-app Help page."""
        from airfare_management.application.help_knowledge import help_guide_sections, help_stats

        return {"sections": help_guide_sections(session), "library": help_stats(session)}

    @app.post("/v1/help/ask")
    def help_ask(
        payload: HelpQuestion,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """Any user: answer from the help library + product knowledge; live web search if not found."""
        from airfare_management.ai_agent.grounded import answer_help_question

        user = str(claims.subject)
        now = time.monotonic()
        if now - help_ask_last.get(user, 0.0) < HELP_ASK_COOLDOWN_SECONDS:
            raise HTTPException(status_code=429, detail="Please wait a moment before asking again.")
        help_ask_last[user] = now
        account = session.get(UserRow, user)
        return answer_help_question(
            session,
            payload.question.strip(),
            actor=getattr(claims, "username", None),
            actor_id=user,
            style=payload.style,
            history=[turn.model_dump() for turn in payload.history],
            roles=set(claims.roles),
            hidden=set(hidden_screens(claims.deny)),
            own_employee_id=account.employee_id if account else None,
        )

    @app.post("/v1/help/feedback")
    def help_feedback(
        payload: HelpFeedback,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """The asker rates an answer; the help assistant learns from it (stored in MSSQL)."""
        from airfare_management.ai_agent.grounded import rate_answer

        result = rate_answer(
            session,
            payload.answer_id,
            helpful=payload.helpful,
            note=payload.note.strip(),
            actor_id=str(claims.subject),
            actor=getattr(claims, "username", None),
        )
        if not result["recorded"]:
            raise DomainError("not_found", "That answer is no longer available to rate.")
        return result

    @app.get("/v1/preferences/effective")
    def effective_preferences(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        company_id: str = "",
        branch: str = "",
        department: str = "",
        pay_group: str = "",
        repair_center: str = "",
    ) -> dict[str, Any]:
        cache_key = (
            str(claims.subject),
            company_id,
            branch,
            department,
            pay_group,
            repair_center,
        )
        epoch = preference_cache.begin()
        cached = preference_cache.read(cache_key)
        if cached is not None:
            return cached
        scopes = [
            ("global", ""),
            ("default", ""),
            ("company", company_id),
            ("branch", branch),
            ("department", department),
            ("repair_center", repair_center),
            ("pay_group", pay_group),
            ("user", str(claims.subject)),
        ]
        # Merge layers from least -> most specific, while enforcing `is_locked`.
        # If a key is locked in any earlier (less specific) layer, later layers cannot override it.
        effective: dict[str, Any] = {}
        locked: set[str] = set()
        for scope_type, scope_id in scopes:
            for item in session.scalars(
                select(PreferenceRow).where(
                    PreferenceRow.scope_type == scope_type,
                    PreferenceRow.scope_id == scope_id,
                    PreferenceRow.deleted_at.is_(None),
                )
            ):
                key = item.preference_key
                if key in locked:
                    continue
                if (
                    key in effective
                    and isinstance(effective[key], Mapping)
                    and isinstance(item.value, Mapping)
                ):
                    effective[key] = resolve_preferences((effective[key], item.value))
                else:
                    effective[key] = item.value
                if item.is_locked:
                    locked.add(key)
        # Approver WhatsApp numbers are for HR/admin forms — not every signed-in employee.
        wa_staff = {"admin", "SYSTEM_ADMIN", "HR_MANAGER", "hr", "manager"}
        if not claims.roles.intersection(wa_staff):
            for key in list(effective):
                low = str(key).casefold()
                if "whatsapp" in low and "recipient" in low:
                    effective.pop(key, None)
        preference_cache.store(
            cache_key,
            effective,
            ttl=config.preference_cache_seconds,
            epoch=epoch,
        )
        return effective

    @app.get("/v1/settings")
    def settings_catalog(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        """Return the enterprise settings catalog with current values."""
        return {"groups": catalog_with_values(session)}

    @app.put("/v1/settings")
    def settings_batch_update(
        payload: SettingsBatchUpdate,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        """Persist one or more global rule-engine settings."""
        updated: list[str] = []
        for setting_key, raw in payload.settings.items():
            try:
                value = validate_setting(setting_key, raw)
            except ValueError as exc:
                raise DomainError("invalid_setting", str(exc)) from exc
            for key in (setting_key, *SETTING_MIRRORS.get(setting_key, ())):
                item = session.scalar(
                    select(PreferenceRow).where(
                        PreferenceRow.scope_type == "global",
                        PreferenceRow.scope_id == "",
                        PreferenceRow.preference_key == key,
                        PreferenceRow.deleted_at.is_(None),
                    )
                )
                if item is None:
                    session.add(
                        PreferenceRow(
                            scope_type="global",
                            scope_id="",
                            preference_key=key,
                            value=value if not isinstance(value, Decimal) else str(value),
                            is_locked=False,
                        )
                    )
                else:
                    item.value = value if not isinstance(value, Decimal) else str(value)
                    item.version += 1
            updated.append(setting_key)
        session.flush()
        preference_cache.clear()
        return {"updated": updated, "groups": catalog_with_values(session)}

    def _assert_attachment_entity_access(
        session: Session, claims: Claims, entity_id: UUID | str
    ) -> None:
        """Caller may only touch attachments whose ticket exists and is in scope.

        Every attachment entity (A4 slip, ticket document, leave settlement) is
        keyed by its ticket id, so ticket visibility is the access rule — the
        same ``scoped_employee_id`` pattern as ``GET /v1/tickets/{id}``, plus
        company-scope for multi-tenant HR/manager callers.
        """
        ticket = session.get(TicketRow, str(entity_id))
        if ticket is None or ticket.deleted_at is not None:
            raise DomainError("not_found", "The ticket for this attachment was not found.")
        scope = scoped_employee_id(session, claims)
        if scope is not None and str(ticket.employee_id) != str(scope):
            raise DomainError(
                "forbidden", "You may only access attachments for your own tickets."
            )
        employee = session.get(EmployeeRow, ticket.employee_id)
        if employee is not None and getattr(employee, "company_id", None):
            enforce_company_scope(
                session,
                roles=claims.roles,
                user_id=str(claims.subject),
                company_id=str(employee.company_id),
            )

    @app.post("/v1/attachments", status_code=201)
    async def upload_attachment(
        entity_type: str,
        entity_id: UUID,
        file: Annotated[UploadFile, File()],
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> dict[str, Any]:
        kind = (entity_type or "").strip().lower()
        if kind not in UPLOADABLE_ATTACHMENT_TYPES:
            raise DomainError(
                "invalid_entity_type",
                "Upload Ticket document or Leave settlement only. "
                "System A4 slips are created automatically on issue.",
            )
        mime = (file.content_type or "").split(";")[0].strip().lower()
        if mime not in ALLOWED_ATTACHMENT_TYPES:
            raise DomainError("invalid_content_type", "Unsupported attachment type.")
        _assert_attachment_entity_access(session, claims, entity_id)
        content = await file.read(config.max_attachment_bytes + 1)
        if not content or len(content) > config.max_attachment_bytes:
            raise DomainError(
                "invalid_attachment_size", "Attachment is empty or exceeds the size limit."
            )
        if not content.startswith(ATTACHMENT_SIGNATURES[mime]):
            raise DomainError(
                "invalid_content_type",
                "The file content does not match its type. Upload a real PDF, JPG or PNG.",
            )
        digest = hashlib.sha256(content).hexdigest()
        # Same file re-picked on edit → keep one active row (no duplicate attach).
        existing = _active_attachment_by_hash(
            session,
            entity_id=str(entity_id),
            entity_type=kind,
            digest=digest,
        )
        if existing is not None:
            superseded = _supersede_active_attachments(
                session,
                entity_id=str(entity_id),
                entity_type=kind,
                keep_id=str(existing.id),
            )
            return {
                **_row(
                    existing,
                    "id",
                    "entity_type",
                    "entity_id",
                    "original_name",
                    "content_type",
                    "size_bytes",
                    "sha256",
                    "scan_status",
                ),
                "stored_in_mssql": bool(existing.content),
                "storage_key": existing.storage_key,
                "superseded": superseded,
                "reused": True,
            }

        storage_key = _write_attachment_blob(attachment_root, digest, content)
        # Different file: soft-delete prior active rows of this type, then insert one.
        superseded = _supersede_active_attachments(
            session, entity_id=str(entity_id), entity_type=kind
        )
        item = AttachmentRow(
            entity_type=kind[:50],
            entity_id=str(entity_id),
            original_name=Path(file.filename or "attachment").name[:255],
            content_type=mime[:100],
            size_bytes=len(content),
            sha256=digest,
            storage_key=storage_key,
            content=content,
            scan_status="pending",
        )
        # Savepoint: never session.rollback() (that would revive soft-deleted priors).
        try:
            with session.begin_nested():
                session.add(item)
                session.flush()
        except IntegrityError:
            item.storage_key = _write_attachment_blob(attachment_root, digest, content)
            try:
                with session.begin_nested():
                    session.add(item)
                    session.flush()
            except IntegrityError as exc2:
                raise DomainError(
                    "duplicate_or_invalid_reference",
                    "Could not store attachment (unique key conflict). Retry upload.",
                ) from exc2
        return {
            **_row(
                item,
                "id",
                "entity_type",
                "entity_id",
                "original_name",
                "content_type",
                "size_bytes",
                "sha256",
                "scan_status",
            ),
            "stored_in_mssql": bool(item.content),
            "storage_key": item.storage_key,
            "superseded": superseded,
            "reused": False,
        }

    @app.get("/v1/attachments")
    def list_attachments(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance", "auditor"))],
        entity_id: Annotated[UUID, Query()],
        entity_type: Annotated[str | None, Query(max_length=50)] = None,
    ) -> list[dict[str, Any]]:
        """List MSSQL attachments for an entity (ticket receipt, leave settlement, A4 PDF)."""
        _assert_attachment_entity_access(session, claims, entity_id)
        # Writers heal historical stacks (A4 used to append on every edit WA) — one active per type.
        # Auditors only see the collapsed view without mutating.
        active = list(
            session.scalars(
                select(AttachmentRow)
                .where(
                    AttachmentRow.entity_id == str(entity_id),
                    AttachmentRow.deleted_at.is_(None),
                )
                .order_by(AttachmentRow.created_at.desc(), AttachmentRow.id.desc())
            )
        )
        keep_types: set[str] = set()
        can_heal = bool({"admin", "hr", "manager", "finance"} & set(claims.roles or ()))
        now = datetime.now(UTC)
        collapsed: list[AttachmentRow] = []
        for row in active:
            if row.entity_type in keep_types:
                if can_heal:
                    row.deleted_at = now
                    row.version = int(row.version or 1) + 1
                continue
            keep_types.add(row.entity_type)
            collapsed.append(row)
        rows = (
            [r for r in collapsed if r.entity_type == entity_type[:50]]
            if entity_type
            else collapsed
        )
        return [
            {
                **_row(
                    item,
                    "id",
                    "entity_type",
                    "entity_id",
                    "original_name",
                    "content_type",
                    "size_bytes",
                    "sha256",
                    "scan_status",
                    "created_at",
                ),
                "stored_in_mssql": bool(item.content),
                "storage_key": item.storage_key,
            }
            for item in rows
        ]

    @app.get("/v1/attachments/{attachment_id}")
    def get_attachment_meta(
        attachment_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance", "auditor"))],
    ) -> dict[str, Any]:
        item = session.get(AttachmentRow, str(attachment_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Attachment not found.")
        _assert_attachment_entity_access(session, claims, item.entity_id)
        return {
            **_row(
                item,
                "id",
                "entity_type",
                "entity_id",
                "original_name",
                "content_type",
                "size_bytes",
                "sha256",
                "scan_status",
                "created_at",
            ),
            "stored_in_mssql": bool(item.content),
        }

    @app.get("/v1/attachments/{attachment_id}/content")
    def download_attachment_content(
        attachment_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance", "auditor"))],
    ) -> Response:
        item = session.get(AttachmentRow, str(attachment_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Attachment not found.")
        _assert_attachment_entity_access(session, claims, item.entity_id)
        payload = _attachment_payload_bytes(item, attachment_root)
        if not payload:
            raise DomainError("not_found", "Attachment bytes are missing from MSSQL and disk.")
        media = sniff_content_type(payload, item.content_type)
        safe_name = (
            Path(str(item.original_name or "attachment")).name.replace('"', "")
            .replace("\r", "")
            .replace("\n", "")
            or "attachment"
        )
        headers = {
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        }
        return Response(content=payload, media_type=media, headers=headers)

    @app.delete("/v1/attachments/{attachment_id}", status_code=204)
    def delete_attachment(
        attachment_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager", "finance"))],
    ) -> Response:
        """Remove a wrongly uploaded document (soft delete; bytes stay for audit).

        Auth matches POST /attachments so anyone who can upload a Ticket/Leave
        file can remove a bad upload. System A4 slips stay protected.
        """
        item = session.get(AttachmentRow, str(attachment_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "Attachment not found.")
        if item.entity_type not in REMOVABLE_ATTACHMENT_TYPES:
            raise DomainError(
                "attachment_protected",
                "System-generated documents (A4 allocation slip) cannot be removed.",
            )
        _assert_attachment_entity_access(session, claims, item.entity_id)
        item.deleted_at = datetime.now(UTC)
        item.version = int(item.version or 1) + 1
        item.updated_by = str(claims.subject) if claims.subject else claims.username
        return Response(status_code=204)

    @app.get("/v1/ess/dashboard")
    def ess_dashboard(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        employee_id: Annotated[UUID | None, Query()] = None,
    ) -> dict[str, Any]:
        scope = scoped_employee_id(session, claims)
        target = scope or employee_id
        if target is None:
            return {
                "employee_id": None,
                "requests": 0,
                "open_requests": 0,
                "last_ticket_date": None,
                "active_loans": [],
                "opening_balance_amount": "0",
                "opening_balance_days": "0",
            }
        if scope is not None and employee_id is not None and employee_id != scope:
            raise DomainError("forbidden", "Employees may only view their own ESS dashboard.")
        base = (
            select(func.count())
            .select_from(EssRequestRow)
            .where(
                EssRequestRow.employee_id == target,
                EssRequestRow.deleted_at.is_(None),
            )
        )
        last_ticket = session.scalar(
            select(TicketRow.travel_date)
            .where(
                TicketRow.employee_id == target,
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(["submitted", "approved", "paid"]),
            )
            .order_by(TicketRow.travel_date.desc())
            .limit(1)
        )
        loans = [
            {
                "id": str(loan.id),
                "loan_code": getattr(loan, "loan_number", None),
                "outstanding": str(loan.outstanding),
                "monthly_installment": str(loan.monthly_installment),
                "status": loan.status,
            }
            for loan in session.scalars(
                select(LoanRow).where(
                    LoanRow.employee_id == target,
                    LoanRow.deleted_at.is_(None),
                    LoanRow.status.in_(["active", "deferred"]),
                )
            )
        ]
        opening = session.scalar(
            select(OpeningBalanceRow)
            .where(
                OpeningBalanceRow.employee_id == target,
                OpeningBalanceRow.deleted_at.is_(None),
                OpeningBalanceRow.balance_year == date.today().year,
            )
            .limit(1)
        )
        return {
            "employee_id": str(target),
            "requests": session.scalar(base) or 0,
            "open_requests": session.scalar(
                base.where(EssRequestRow.status.in_(["submitted", "approved"]))
            )
            or 0,
            "last_ticket_date": last_ticket.isoformat() if last_ticket else None,
            "active_loans": loans,
            "opening_balance_amount": str(opening.opening_amount if opening else Decimal("0")),
            "opening_balance_days": str(opening.opening_days if opening else Decimal("0")),
            **_ess_balance(session, target),
        }

    def _ess_balance(session: Session, employee_id: UUID) -> dict[str, Any]:
        """Today's available balance from the same builder as allocation preview."""
        try:
            entitlement = AllocationQueryHandler().handle(
                build_allocation_query(session, employee_id=employee_id, as_of_date=date.today())
            ).entitlement
        except (DomainError, ValidationError):
            return {}
        return {
            "entitlement_method": entitlement.entitlement_method,
            "available_days": _decimal_text(entitlement.total_entitlement_days),
            "available_amount": _decimal_text(entitlement.final_entitlement_amount),
        }

    @app.get("/v1/report-templates")
    def list_report_templates(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance", "auditor"))],
    ) -> list[dict[str, Any]]:
        from airfare_management.application import report_templates as rt

        return rt.list_templates(session)

    @app.post("/v1/report-templates", status_code=201)
    def create_report_template(
        payload: ReportTemplateCreate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        from airfare_management.application import report_templates as rt

        definition = payload.definition or {
            "title": payload.title,
            "dataset": payload.dataset,
            "bands": {"header": {"title": payload.title}, "detail": {"columns": []}, "footer": {}},
            "parameters": {},
            "filters": {},
            "group_by": [],
        }
        item = rt.create_template(
            session,
            code=payload.code,
            title=payload.title,
            dataset=payload.dataset,
            definition=definition,
            actor=claims.username,
        )
        return {
            "id": item.id,
            "code": item.code,
            "title": item.title,
            "dataset": item.dataset,
            "definition": item.definition,
            "is_system": item.is_system,
            "version": item.version,
        }

    @app.put("/v1/report-templates/{template_id}")
    def update_report_template(
        template_id: UUID,
        payload: ReportTemplateUpdate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        from airfare_management.application import report_templates as rt

        item = rt.get_template(session, str(template_id))
        if item is None:
            raise DomainError("not_found", "Report template not found.")
        try:
            item = rt.update_template(
                session,
                item,
                title=payload.title,
                definition=payload.definition,
                version=if_match,
                actor=claims.username,
            )
        except ValueError as exc:
            if str(exc) == "stale_version":
                raise DomainError("stale_version", "The template was modified by another user.") from exc
            raise
        return {
            "id": item.id,
            "code": item.code,
            "title": item.title,
            "dataset": item.dataset,
            "definition": item.definition,
            "is_system": item.is_system,
            "version": item.version,
        }

    @app.get("/v1/report-templates/{template_id}/run")
    @app.post("/v1/report-templates/{template_id}/run")
    def run_report_template(
        template_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance", "auditor"))],
        format: Annotated[Literal["json", "xlsx", "pdf"], Query()] = "json",
    ) -> Any:
        from airfare_management.application import report_templates as rt

        item = rt.get_template(session, str(template_id))
        if item is None:
            raise DomainError("not_found", "Report template not found.")
        columns, rows, meta = rt.run_template(session, item)
        if format == "json":
            return {
                **meta,
                "columns": columns,
                "rows": [list(row) for row in rows],
                "count": len(rows),
            }
        if format == "xlsx":
            records = [dict(zip(columns, row, strict=True)) for row in rows]
            workbook = export_workbook(item.title, columns, records)
            return Response(
                workbook,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{item.code}.xlsx"'},
            )
        pdf = build_pdf_report(item.title, columns, rows)
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{item.code}.pdf"'},
        )

    @app.get("/v1/crystal/status")
    def crystal_status(
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance", "auditor"))],
    ) -> dict[str, Any]:
        from airfare_management.infrastructure.crystal_bridge import crystal_status as status

        return status(config)

    @app.get("/v1/crystal/opendocument")
    def crystal_opendocument(
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance", "auditor"))],
        cuid: Annotated[str | None, Query(max_length=120)] = None,
        doc_id: Annotated[str | None, Query(max_length=120)] = None,
    ) -> dict[str, Any]:
        from airfare_management.infrastructure.crystal_bridge import (
            crystal_configured,
            opendocument_url,
        )

        if not crystal_configured(config):
            raise DomainError("crystal_not_configured", "SAP Crystal BIP is not configured.")
        return {"url": opendocument_url(config, cuid=cuid, doc_id=doc_id)}

    @app.post("/v1/crystal/export.pdf")
    def crystal_export_pdf(
        payload: CrystalExportRequest,
        _: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> Response:
        from airfare_management.infrastructure.crystal_bridge import (
            crystal_configured,
            export_report_pdf,
        )

        if not crystal_configured(config):
            raise DomainError("crystal_not_configured", "SAP Crystal BIP is not configured.")
        try:
            pdf = export_report_pdf(config, report_id=payload.report_id)
        except RuntimeError as exc:
            raise DomainError("crystal_export_failed", str(exc)) from exc
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="crystal-report.pdf"'},
        )

    @app.get("/v1/ess/requests")
    def ess_requests(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> list[dict[str, Any]]:
        query = select(EssRequestRow).where(EssRequestRow.deleted_at.is_(None))
        scope = scoped_employee_id(session, claims)
        if scope is not None:
            query = query.where(EssRequestRow.employee_id == scope)
        return _ess_request_rows(
            session, list(session.scalars(query.order_by(EssRequestRow.created_at.desc())))
        )

    @app.get("/v1/ess/requests/{request_id}")
    def ess_request_detail(
        request_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        item = session.get(EssRequestRow, str(request_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "ESS request not found.")
        scope = scoped_employee_id(session, claims)
        if scope is not None and scope != item.employee_id:
            raise DomainError("forbidden", "Employees may view only their own requests.")
        return _ess_request_rows(session, [item])[0]

    @app.post("/v1/ess/requests", status_code=201)
    def create_ess_request(
        payload: EssRequestCreate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        scope = ess_change_scope(session, claims)
        if scope is not None and scope != payload.employee_id:
            raise DomainError("forbidden", "Employees may submit only their own requests.")
        if payload.origin_code.upper() == payload.destination_code.upper():
            raise DomainError("invalid_route", "Origin and destination must differ.")
        _require_active_employee(session, payload.employee_id)
        _assert_no_ess_overlap(
            session, payload.employee_id, payload.leave_start_date, payload.leave_end_date
        )
        values = payload.model_dump(
            exclude={"origin_code", "destination_code", "return_date", "notify_whatsapp", "notes"}
        )
        item = EssRequestRow(
            **values,
            notes=_ess_typed_notes(payload.notes),
            origin_code=payload.origin_code.upper(),
            destination_code=payload.destination_code.upper(),
            return_date=payload.return_date if payload.trip_type == "ROUND_TRIP" else None,
        )
        session.add(item)
        session.flush()
        body = _ess_request_rows(session, [item])[0]
        if payload.notify_whatsapp:
            body["whatsapp"] = _notify_ess_whatsapp(session, item, "submitted")
        return body

    @app.patch("/v1/ess/requests/{request_id}/status")
    def change_ess_status(
        request_id: UUID,
        payload: EssStatusChange,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        item = session.get(EssRequestRow, str(request_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "ESS request not found.")
        if item.version != if_match:
            raise DomainError("stale_version", "The request was modified by another user.")
        travel = item.request_type in {"airfare", "ticket"}
        if item.status == "approved" and payload.status == "paid" and travel:
            raise DomainError(
                "allocation_required",
                "Allocate the ticket in Airfare Allocation first. The request is marked "
                "paid automatically when its ticket is paid.",
            )
        allowed = {
            "submitted": {"approved", "rejected"},
            "approved": {"rejected"} if travel else {"paid", "rejected"},
            "allocated": set(),
            "rejected": set(),
            "paid": set(),
        }
        if payload.status not in allowed.get(item.status, set()):
            raise DomainError("invalid_transition", "The requested status transition is invalid.")
        if payload.status in {"approved", "rejected", "paid"}:
            forbid_self_approval(
                session,
                actor_user_id=claims.subject,
                subject_employee_id=item.employee_id,
                action=payload.status,
            )
        reason = _ess_one_line(payload.reason)
        decided = (
            f"{payload.status.title()} by {claims.username or 'HR'} "
            f"on {_ess_dmy(datetime.now(UTC).date())}" + (f": {reason}" if reason else "")
        )
        _ess_claim_version(session, item, if_match)
        _ess_append_note(item, decided)
        item.status = payload.status
        # On ESS airfare/ticket approve: write tt_absence immediately so attendance
        # shows On Leave (do not wait until Mark paid / ticket allocation).
        if (
            payload.status == "approved"
            and item.request_type in {"airfare", "ticket"}
            and item.leave_start_date is not None
            and item.leave_end_date is not None
        ):
            emp = session.get(EmployeeRow, item.employee_id)
            if emp is not None and emp.company_id:
                from airfare_management.application.tt_workplace import apply_leave_to_attendance

                apply_leave_to_attendance(
                    session,
                    company_id=str(emp.company_id),
                    employee_id=str(item.employee_id),
                    date_from=item.leave_start_date,
                    date_to=item.leave_end_date,
                    absence_type="airfare_leave",
                    note=f"ESS {item.request_type} {item.id}",
                    actor=claims.username or str(claims.subject),
                )
        body = _ess_request_rows(session, [item])[0]
        if payload.notify_whatsapp:
            body["whatsapp"] = _notify_ess_whatsapp(session, item, payload.status, reason=reason)
        return body

    @app.post("/v1/ess/requests/{request_id}/whatsapp-notify")
    def resend_ess_whatsapp(
        request_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr", "manager"))],
    ) -> dict[str, Any]:
        """Resend the notice for the current step (approver while submitted, else employee)."""
        item = session.get(EssRequestRow, str(request_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "ESS request not found.")
        ticket = session.get(TicketRow, item.ticket_id) if item.ticket_id else None
        return _notify_ess_whatsapp(session, item, item.status, ticket=ticket)

    @app.put("/v1/ess/requests/{request_id}")
    def update_ess_request(
        request_id: UUID,
        payload: EssRequestUpdate,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        """Edit while pending; editing an approved request sends it back for approval."""
        item = session.get(EssRequestRow, str(request_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "ESS request not found.")
        scope = ess_change_scope(session, claims)
        if scope is not None and scope != item.employee_id:
            raise DomainError("forbidden", "Employees may edit only their own requests.")
        if item.version != if_match:
            raise DomainError("stale_version", "The request was modified by another user.")
        if payload.employee_id != item.employee_id:
            raise DomainError(
                "ess_employee_locked",
                "The employee cannot be changed. Delete this request and create a new one.",
            )
        notes_only = bool(item.ticket_id) or item.status not in {"submitted", "approved"}
        if scope is not None and item.status != "submitted":
            raise DomainError(
                "forbidden", "After a decision only HR can change this request. Ask HR."
            )
        if payload.origin_code.upper() == payload.destination_code.upper():
            raise DomainError("invalid_route", "Origin and destination must differ.")
        new = {
            "request_type": payload.request_type,
            "trip_type": payload.trip_type,
            "leave_start_date": payload.leave_start_date,
            "leave_end_date": payload.leave_end_date,
            "travel_date": payload.travel_date,
            "return_date": payload.return_date if payload.trip_type == "ROUND_TRIP" else None,
            "origin_code": payload.origin_code.upper(),
            "destination_code": payload.destination_code.upper(),
        }
        changes = _ess_change_summary(item, new)
        if notes_only and changes:
            raise DomainError(
                "ess_locked",
                (
                    "Paid requests are closed: only the notes can be changed."
                    if item.status == "paid"
                    else "Rejected requests: only the notes can be changed. Create a new request "
                    "for new dates."
                    if item.status == "rejected"
                    else "A ticket is already issued. Change the travel details on the ticket in "
                    "Airfare Allocation; only the notes can be changed here."
                ),
            )
        typed, history = _ess_split_notes(item.notes)
        new_typed = _ess_typed_notes(payload.notes)
        if not changes and new_typed == typed:
            body = _ess_request_rows(session, [item])[0]
            return {**body, "changed": False, "reapproval_required": False}
        if changes:
            _assert_no_ess_overlap(
                session,
                item.employee_id,
                payload.leave_start_date,
                payload.leave_end_date,
                exclude_id=item.id,
            )
        was_approved = item.status == "approved" and bool(changes)
        _ess_claim_version(session, item, if_match)
        for key, value in new.items():
            setattr(item, key, value)
        item.notes = "\n".join(part for part in [new_typed, *history] if part)
        stamp = f"by {claims.username or 'HR'} on {_ess_dmy(datetime.now(UTC).date())}"
        if not changes:
            _ess_append_note(item, f"Notes edited {stamp}.")
        elif was_approved:
            item.status = "submitted"
            _ess_append_note(item, f"Edited after approval {stamp}, sent back for approval ({changes}).")
        else:
            _ess_append_note(item, f"Edited {stamp} ({changes}).")
        body = _ess_request_rows(session, [item])[0]
        body["changed"] = True
        body["reapproval_required"] = was_approved
        if changes and payload.notify_whatsapp:
            body["whatsapp"] = _notify_ess_whatsapp(session, item, "updated", changes=changes)
            if scope is None:
                body["whatsapp_employee"] = _notify_ess_whatsapp(
                    session, item, "employee_updated", changes=changes
                )
        return body

    @app.delete("/v1/ess/requests/{request_id}", status_code=204)
    def delete_ess_request(
        request_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authenticated)],
        if_match: Annotated[int, Header(alias="If-Match")],
        reason: Annotated[str, Query(max_length=500)] = "",
        notify_whatsapp: bool = True,
    ) -> Response:
        """Soft delete (row kept for audit). Approved requests need a reason."""
        item = session.get(EssRequestRow, str(request_id))
        if item is None or item.deleted_at is not None:
            raise DomainError("not_found", "ESS request not found.")
        scope = ess_change_scope(session, claims)
        if scope is not None and scope != item.employee_id:
            raise DomainError("forbidden", "Employees may delete only their own requests.")
        if item.version != if_match:
            raise DomainError("stale_version", "The request was modified by another user.")
        if scope is not None and item.status != "submitted":
            raise DomainError(
                "forbidden", "Only HR can delete a request after it has been decided."
            )
        reason = _ess_one_line(reason)
        if item.status == "paid":
            if not claims.roles.intersection({"admin", "SYSTEM_ADMIN"}):
                raise DomainError(
                    "ess_locked",
                    "Paid requests are closed. Only a System Admin can delete one, with a reason.",
                )
            if not reason:
                raise DomainError(
                    "reason_required", "Give a reason when deleting a paid request."
                )
        elif item.ticket_id:
            raise DomainError(
                "ess_has_ticket",
                "A ticket is already issued. Delete the ticket in Airfare Allocation first; "
                "that sends this request back to Approved.",
            )
        if item.status == "approved" and not reason:
            raise DomainError(
                "reason_required", "Give a reason when deleting an approved request."
            )
        _ess_claim_version(session, item, if_match)
        _ess_append_note(
            item,
            f"Deleted by {claims.username or 'HR'} on {_ess_dmy(datetime.now(UTC).date())}"
            + (f": {reason}" if reason else "")
            + (" (was paid; the ticket and finance records are unchanged)" if item.status == "paid" else ""),
        )
        if notify_whatsapp and item.status in {"submitted", "approved"}:
            _notify_ess_whatsapp(session, item, "withdrawn", reason=reason)
            if scope is None:
                _notify_ess_whatsapp(session, item, "cancelled", reason=reason)
        item.deleted_at = datetime.now(UTC)
        return Response(status_code=204)

    @app.get("/v1/documents/templates")
    def document_templates(
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        return {"templates": list_document_templates()}

    @app.get("/v1/documents")
    def documents(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
        kind: str | None = None,
        employee_id: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        return {
            "documents": list_documents(
                session, kind=kind, employee_id=employee_id, limit=limit, offset=offset
            )
        }

    @app.post("/v1/documents/preview")
    def preview_document_html(
        payload: DocumentRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> Response:
        html = preview_document(
            session,
            branding_root=branding_root,
            kind=payload.kind,
            template_key=payload.template_key,
            employee_id=payload.employee_id,
            company_id=payload.company_id,
            raw_params=payload.params,
        )
        return Response(html, media_type="text/html")

    @app.post("/v1/documents", status_code=201)
    def generate_document(
        payload: DocumentRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        wa_recipients = _parse_whatsapp_recipients(
            payload.manager_whatsapp_numbers,
            payload.manager_whatsapp,
        )
        if payload.notify_whatsapp:
            settings = get_settings()
            if settings.evolution_enabled and not wa_recipients:
                raise DomainError(
                    "manager_whatsapp_required",
                    "Enter at least one valid WhatsApp number when Send WhatsApp with PDF is enabled.",
                )
        row = create_document(
            session,
            document_root=config.document_root,
            branding_root=branding_root,
            kind=payload.kind,
            template_key=payload.template_key,
            employee_id=payload.employee_id,
            company_id=payload.company_id,
            raw_params=payload.params,
            actor=claims.username,
        )
        body: dict[str, Any] = {
            "id": row.id,
            "document_number": row.document_number,
            "voucher_no": row.voucher_no,
            "kind": row.kind,
            "template_key": row.template_key,
            "title": row.title,
            "status": row.status,
            "employee_id": str(row.employee_id) if row.employee_id else None,
            "company_id": getattr(row, "company_id", None),
            "issued_at": row.issued_at.isoformat() if row.issued_at else None,
            "has_pdf": bool(row.pdf_key),
            "version": row.version,
        }
        if payload.notify_whatsapp:
            body["whatsapp"] = _notify_document_whatsapp(
                session,
                document_id=row.id,
                document_root=config.document_root,
                numbers=wa_recipients,
                prepared_by=claims.username or "",
            )
        return body

    @app.get("/v1/documents/defaults/{employee_id}")
    def document_defaults_for_employee(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        employee = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
            )
        )
        if employee is None:
            raise DomainError("not_found", "Employee not found.")
        return {
            "employee_id": str(employee.id),
            "employee_name": employee.full_name,
            "employee_code": employee.code,
            "department": employee.department,
            "nationality": employee.nationality,
            "passport_no": employee.passport_no,
            "params": employee_defaults(employee),
        }

    @app.get("/v1/documents/{document_id}")
    def get_document_detail(
        document_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        return document_detail(session, document_id)

    @app.put("/v1/documents/{document_id}")
    def edit_document(
        document_id: str,
        payload: DocumentUpdateRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        wa_recipients = _parse_whatsapp_recipients(
            payload.manager_whatsapp_numbers,
            payload.manager_whatsapp,
        )
        if payload.notify_whatsapp:
            settings = get_settings()
            if settings.evolution_enabled and not wa_recipients:
                raise DomainError(
                    "manager_whatsapp_required",
                    "Enter at least one valid WhatsApp number when Send WhatsApp with PDF is enabled.",
                )
        row = update_document(
            session,
            document_id=document_id,
            document_root=config.document_root,
            branding_root=branding_root,
            raw_params=payload.params,
            actor=claims.username,
            if_match=if_match,
            employee_id=payload.employee_id,
            company_id=payload.company_id,
            template_key=payload.template_key,
        )
        body: dict[str, Any] = {
            "id": row.id,
            "document_number": row.document_number,
            "voucher_no": row.voucher_no,
            "kind": row.kind,
            "template_key": row.template_key,
            "title": row.title,
            "status": row.status,
            "employee_id": str(row.employee_id) if row.employee_id else None,
            "company_id": getattr(row, "company_id", None),
            "issued_at": row.issued_at.isoformat() if row.issued_at else None,
            "has_pdf": bool(row.pdf_key),
            "version": row.version,
        }
        if payload.notify_whatsapp:
            body["whatsapp"] = _notify_document_whatsapp(
                session,
                document_id=row.id,
                document_root=config.document_root,
                numbers=wa_recipients,
                prepared_by=claims.username or "",
            )
        return body

    @app.post("/v1/documents/{document_id}/whatsapp")
    def send_document_whatsapp(
        document_id: str,
        payload: DocumentWhatsAppRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        wa_recipients = _parse_whatsapp_recipients(
            payload.manager_whatsapp_numbers,
            payload.manager_whatsapp,
        )
        settings = get_settings()
        if settings.evolution_enabled and not wa_recipients:
            raise DomainError(
                "manager_whatsapp_required",
                "Enter at least one valid WhatsApp number (8–15 digits).",
            )
        # Ensure document exists and has PDF before notify
        get_document(session, document_id)
        wa = _notify_document_whatsapp(
            session,
            document_id=document_id,
            document_root=config.document_root,
            numbers=wa_recipients,
            prepared_by=claims.username or "",
        )
        return {"ok": True, "document_id": document_id, "whatsapp": wa}

    @app.get("/v1/documents/{document_id}/pdf")
    def download_document_pdf(
        document_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> FileResponse:
        row = get_document(session, document_id)
        path = document_pdf_path(config.document_root, row)
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=f"{(row.voucher_no or row.title).replace(' ', '_')}.pdf",
        )

    @app.delete("/v1/documents/{document_id}", status_code=204)
    def delete_document(
        document_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> Response:
        row = get_document(session, document_id)
        if row.version != if_match:
            raise DomainError("stale_version", "The document was modified by another user.")
        row.deleted_at = datetime.now(UTC)
        row.version += 1
        if row.pdf_key:
            path = Path(config.document_root) / row.pdf_key
            path.unlink(missing_ok=True)
            row.pdf_key = None
        session.flush()
        return Response(status_code=204)

    # ---- HR Document Lifecycle (warning / increment / certificates / forms) ----

    @app.get("/v1/hr-lifecycle/kinds")
    def hr_lifecycle_kinds(_: Annotated[Claims, Depends(authenticated)]) -> dict[str, Any]:
        return {
            "kinds": list(LIFECYCLE_KINDS),
            "form_kinds": list(HR_FORM_KINDS),
            "titles": dict(KIND_TITLES),
        }

    @app.get("/v1/hr-lifecycle/templates")
    def hr_lifecycle_templates(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
    ) -> dict[str, Any]:
        return {"templates": list_lifecycle_templates(session)}

    @app.put("/v1/hr-lifecycle/templates")
    def hr_lifecycle_upsert_template(
        payload: HrTemplateUpsertRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        return upsert_db_template(
            session,
            key=payload.key,
            kind=payload.kind,
            label=payload.label,
            body_html=payload.body_html,
            description=payload.description,
            required_params=payload.required_params,
            optional_params=payload.optional_params,
            request_signature=payload.request_signature,
            actor=claims.username,
        )

    @app.get("/v1/hr-lifecycle/forms")
    def hr_lifecycle_forms(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
        kind: HrFormKind | None = None,
    ) -> dict[str, Any]:
        catalog = print_options_catalog()
        return {
            "forms": list_form_definitions(session, kind=kind),
            **catalog,
        }

    @app.get("/v1/hr-lifecycle/forms/{form_id}")
    def hr_lifecycle_form_detail(
        form_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authenticated)],
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        return get_form_definition(session, form_id, include_deleted=include_deleted)

    @app.post("/v1/hr-lifecycle/forms", status_code=201)
    def hr_lifecycle_create_form(
        payload: HrFormCreateRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        return create_form_definition(
            session,
            kind=payload.kind,
            name=payload.name,
            description=payload.description,
            fields=[f.model_dump() for f in payload.fields],
            actor=claims.username,
        )

    @app.put("/v1/hr-lifecycle/forms/{form_id}")
    def hr_lifecycle_update_form(
        form_id: str,
        payload: HrFormUpdateRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        return update_form_definition(
            session,
            form_id,
            name=payload.name,
            description=payload.description,
            fields=[f.model_dump() for f in payload.fields] if payload.fields is not None else None,
            actor=claims.username,
        )

    @app.delete("/v1/hr-lifecycle/forms/{form_id}/fields/{field_key}")
    def hr_lifecycle_soft_delete_field(
        form_id: str,
        field_key: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        return soft_delete_form_field(session, form_id, field_key, actor=claims.username)

    @app.delete("/v1/hr-lifecycle/forms/{form_id}", status_code=204)
    def hr_lifecycle_delete_form(
        form_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> Response:
        soft_delete_form_definition(session, form_id, actor=claims.username)
        return Response(status_code=204)

    @app.post("/v1/hr-lifecycle/forms/seed")
    def hr_lifecycle_seed_forms(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        n = seed_default_form_definitions(session)
        return {"seeded": n, "forms": list_form_definitions(session)}

    @app.get("/v1/hr-lifecycle/defaults/{employee_id}")
    def hr_lifecycle_defaults(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        employee = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
            )
        )
        if employee is None:
            raise DomainError("not_found", "Employee not found.")
        return {
            "employee_id": str(employee.id),
            "employee_name": employee.full_name,
            "params": lifecycle_employee_defaults(employee),
        }

    @app.post("/v1/hr-lifecycle/preview")
    def hr_lifecycle_preview(
        payload: LifecycleDocumentRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> Response:
        html = preview_lifecycle_document(
            session,
            branding_root=branding_root,
            kind=payload.kind,
            template_key=payload.template_key,
            employee_id=payload.employee_id,
            company_id=payload.company_id,
            raw_params=payload.params,
        )
        return Response(html, media_type="text/html")

    @app.post("/v1/hr-lifecycle/documents", status_code=201)
    def hr_lifecycle_create_document(
        payload: LifecycleDocumentRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        wa_recipients = _parse_whatsapp_recipients(
            payload.manager_whatsapp_numbers,
            payload.manager_whatsapp,
        )
        if payload.notify_whatsapp:
            settings = get_settings()
            if settings.evolution_enabled and not wa_recipients:
                raise DomainError(
                    "manager_whatsapp_required",
                    "Enter at least one valid WhatsApp number when Send WhatsApp with PDF is enabled.",
                )
        row = create_lifecycle_document(
            session,
            document_root=config.document_root,
            branding_root=branding_root,
            kind=payload.kind,
            template_key=payload.template_key,
            employee_id=payload.employee_id,
            company_id=payload.company_id,
            raw_params=payload.params,
            actor=claims.username,
            status=payload.status,
        )
        body: dict[str, Any] = {
            "id": row.id,
            "document_number": row.document_number,
            "voucher_no": row.voucher_no,
            "kind": row.kind,
            "template_key": row.template_key,
            "title": row.title,
            "status": row.status,
            "employee_id": str(row.employee_id) if row.employee_id else None,
            "has_pdf": bool(row.pdf_key),
            "version": row.version,
        }
        params = row.params if isinstance(row.params, dict) else {}
        if params.get("loan_id"):
            body["loan_id"] = params.get("loan_id")
            body["loan_code"] = params.get("loan_code")
        if payload.notify_whatsapp:
            body["whatsapp"] = _notify_document_whatsapp(
                session,
                document_id=row.id,
                document_root=config.document_root,
                numbers=wa_recipients,
                prepared_by=claims.username or "",
            )
        return body

    @app.put("/v1/hr-lifecycle/documents/{document_id}")
    def hr_lifecycle_update_document(
        document_id: str,
        payload: LifecycleDocumentUpdateRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
        if_match: Annotated[int, Header(alias="If-Match")],
    ) -> dict[str, Any]:
        wa_recipients = _parse_whatsapp_recipients(
            payload.manager_whatsapp_numbers,
            payload.manager_whatsapp,
        )
        if payload.notify_whatsapp:
            settings = get_settings()
            if settings.evolution_enabled and not wa_recipients:
                raise DomainError(
                    "manager_whatsapp_required",
                    "Enter at least one valid WhatsApp number when Send WhatsApp with PDF is enabled.",
                )
        row = update_lifecycle_document(
            session,
            document_id=document_id,
            document_root=config.document_root,
            branding_root=branding_root,
            raw_params=payload.params,
            actor=claims.username,
            if_match=if_match,
            employee_id=payload.employee_id,
            company_id=payload.company_id,
            template_key=payload.template_key,
            status=payload.status,
        )
        body: dict[str, Any] = {
            "id": row.id,
            "document_number": row.document_number,
            "voucher_no": row.voucher_no,
            "kind": row.kind,
            "template_key": row.template_key,
            "title": row.title,
            "status": row.status,
            "employee_id": str(row.employee_id) if row.employee_id else None,
            "has_pdf": bool(row.pdf_key),
            "version": row.version,
        }
        params = row.params if isinstance(row.params, dict) else {}
        if params.get("loan_id"):
            body["loan_id"] = params.get("loan_id")
            body["loan_code"] = params.get("loan_code")
        if payload.notify_whatsapp:
            body["whatsapp"] = _notify_document_whatsapp(
                session,
                document_id=row.id,
                document_root=config.document_root,
                numbers=wa_recipients,
                prepared_by=claims.username or "",
            )
        return body

    @app.post("/v1/hr-lifecycle/documents/{document_id}/signature")
    def hr_lifecycle_signature(
        document_id: str,
        payload: SignatureStatusRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr"))],
    ) -> dict[str, Any]:
        row = update_signature_status(
            session,
            document_id,
            status=payload.status,
            signature_data=payload.signature_data,
            actor=claims.username,
        )
        return {
            "id": row.id,
            "status": row.status,
            "version": row.version,
            "signature_present": bool((row.params or {}).get("signature_present")),
        }

    @app.post("/v1/hr-lifecycle/documents/{document_id}/convert-to-loan", status_code=201)
    def hr_lifecycle_convert_fine_to_loan(
        document_id: str,
        payload: ConvertFineToLoanRequest,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(authorized("admin", "hr", "finance"))],
    ) -> dict[str, Any]:
        """Convert Mistake with Fine → interest-free recovery loan (PDF regenerated)."""
        row, loan, warnings = convert_mistake_fine_to_loan(
            session,
            document_id=document_id,
            document_root=config.document_root,
            branding_root=branding_root,
            actor=claims.username,
            tenure_months=payload.tenure_months,
            annual_rate=payload.annual_rate,
            consent_acknowledged=payload.consent_acknowledged,
        )
        plan = plan_mistake_fine_recovery(
            fine_amount=Decimal(str((row.params or {}).get("fine_amount") or loan.principal)),
            recovery_method="convert_to_loan",
            tenure_months=loan.installments,
            monthly_salary=(
                Decimal(str((row.params or {}).get("monthly_salary_reference")))
                if (row.params or {}).get("monthly_salary_reference")
                else None
            ),
            annual_rate=loan.annual_rate,
        )
        return {
            "ok": True,
            "document_id": row.id,
            "voucher_no": row.voucher_no,
            "version": row.version,
            "has_pdf": bool(row.pdf_key),
            "loan": {
                "id": loan.id,
                "loan_code": loan.loan_code,
                "loan_number": loan.loan_number,
                "principal": str(loan.principal),
                "monthly_installment": str(loan.monthly_installment),
                "installments": loan.installments,
                "annual_rate": str(loan.annual_rate),
                "outstanding": str(loan.outstanding),
                "first_due_date": loan.first_due_date.isoformat(),
                "status": loan.status,
            },
            "plan": plan,
            "warnings": warnings,
        }

    redis_client = None
    if config.environment != "test":
        try:
            from redis import Redis

            redis_client = Redis.from_url(
                config.redis_url, socket_connect_timeout=1, socket_timeout=1
            )
        except Exception:  # noqa: BLE001
            redis_client = None
    register_health_routes(app, config, redis_client, database)

    # Explicit tombstones: removed admin utilities must not soft-200 via SPA index.
    _REMOVED_SPA_PATHS = frozenset(
        {
            "tools/merge-files",
        }
    )

    @app.api_route(
        "/v1/admin/merge-dedupe",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    @app.api_route(
        "/v1/admin/merge-dedupe/{rest:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    def merge_dedupe_removed(rest: str = "") -> None:
        """Merge & dedupe was removed from the product — always 404 (never 405)."""
        raise HTTPException(404, "Not found.")

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa_fallback(full_path: str, request: Request) -> Response:
        """Client-side routes resolve to the SPA; API paths still 404 normally."""
        from fastapi.responses import RedirectResponse

        if full_path.split("/", 1)[0] in {
            "v1",
            "assets",
            "_next",
            "health",
            "metrics",
            "docs",
            "redoc",
            "openapi.json",
            "ready",
            "favicon.ico",
            "mcp",
        }:
            raise HTTPException(404, "Not found.")
        cleaned = full_path.strip("/")
        for removed in _REMOVED_SPA_PATHS:
            if cleaned == removed or cleaned.startswith(removed + "/"):
                raise HTTPException(404, "Not found.")
        root_resolved = web_root.resolve()
        if cleaned:
            # Next.js client navigation fetches exported RSC payloads (index.txt,
            # __next.*.txt); answering those with HTML forces a full page reload.
            asset = (web_root / cleaned).resolve()
            if asset.is_file() and asset.is_relative_to(root_resolved):
                return FileResponse(asset, headers={"Cache-Control": "no-store"})
        if cleaned and not full_path.endswith("/") and "." not in cleaned.split("/")[-1]:
            candidate = (web_root / cleaned / "index.html").resolve()
            if candidate.is_file() and candidate.is_relative_to(root_resolved):
                query = request.url.query
                return RedirectResponse(url=f"/{cleaned}/" + (f"?{query}" if query else ""), status_code=307)
        if cleaned:
            candidate = (web_root / cleaned / "index.html").resolve()
            if candidate.is_file() and candidate.is_relative_to(root_resolved):
                return FileResponse(candidate, headers={"Cache-Control": "no-store"})
        return _spa_index()

    return app


app = create_app()


def run() -> None:
    """Run the HTTP service on the configured port (3389 by default)."""
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "airfare_management.api.main:app",
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
    )
