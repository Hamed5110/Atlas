"""SQLAlchemy 2 persistence, repositories, auditing, and unit of work."""

import os
from collections.abc import Sequence
from contextvars import ContextVar
from datetime import UTC, date, datetime
from decimal import Decimal
from sqlite3 import Connection as SQLiteConnection
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Uuid,
    create_engine,
    event,
    select,
)
from sqlalchemy import (
    inspect as sa_inspect,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from airfare_management.application.contracts import Repository
from airfare_management.company_ids import coerce_company_id
from airfare_management.config import Settings
from airfare_management.domain.models import Employee

actor_context: ContextVar[str | None] = ContextVar("actor_context", default=None)
correlation_context: ContextVar[str | None] = ContextVar("correlation_context", default=None)
ip_context: ContextVar[str | None] = ContextVar("ip_context", default=None)
session_context: ContextVar[str | None] = ContextVar("session_context", default=None)


class Base(DeclarativeBase):
    """Declarative model base."""


class EmployeeRow(Base):
    """Relational employee record with soft-delete and row version."""

    __tablename__ = "employees"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("companies.id", ondelete="NO ACTION", onupdate="CASCADE"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    join_date: Mapped[date] = mapped_column(Date, nullable=False)
    department: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    # Focus Soft "Emp Department" org/transfer unit — first-class, lookup-backed.
    emp_department: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    branch: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    pay_group: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    repair_center: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    designation: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    nationality: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    passport_no: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    arabic_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    cpr_no: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    passport_expiry: Mapped[date | None] = mapped_column(Date)
    visa_no: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    visa_expiry: Mapped[date | None] = mapped_column(Date)
    airline_sector: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    travel_class: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    last_airticket_date: Mapped[date | None] = mapped_column(Date)
    sub_section: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    reporting_officer_id: Mapped[str | None] = mapped_column(String(200))
    whatsapp_mobile: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    custom_airfare_rate: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    max_entitlement_cap_rate: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    grade: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    contract_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    origin_country: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    employment_status: Mapped[str] = mapped_column(String(40), default="active", nullable=False)
    # Pay components (Focus Soft / Centra HCM). monthly_salary = Basic + HRA + Special Duty.
    basic_salary: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    hra: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    special_duty_allowance: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    monthly_salary: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    probation_end_date: Mapped[date | None] = mapped_column(Date)
    position_id: Mapped[str | None] = mapped_column(String(36))
    sio_number: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    bank_iban: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(36))
    updated_by: Mapped[str | None] = mapped_column(String(36))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Versioning is application-managed via If-Match + explicit ``version += 1``.
    # Do NOT set SQLAlchemy ``version_id_col`` here — it auto-bumps on flush and
    # conflicts with the manual increment (StaleDataError → silent edit/delete fail).


class AuditRow(Base):
    """Append-only application audit event."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(36))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    session_id: Mapped[str | None] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False)
    changes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


def create_session_factory(settings: Settings) -> sessionmaker[Session]:
    """Create the configured SQLAlchemy session factory.

    Production / true-mode: MSSQL only (`HCM_Airfare_Management`).
    In-memory SQLite is allowed solely when ``AIRFARE_ALLOW_SQLITE_MEMORY=1``
    for isolated pytest unit fixtures — never as a second persistent database.
    """
    url = str(settings.database_url or "")
    using_sqlite = url.lower().startswith("sqlite")
    allow_mem = os.environ.get("AIRFARE_ALLOW_SQLITE_MEMORY", "").strip() == "1"
    if using_sqlite and not (
        allow_mem and (":memory:" in url or url.rstrip("/").endswith("sqlite://"))
    ):
        raise RuntimeError(
            "ONE database policy: only mssql+pyodbc://…/HCM_Airfare_Management is allowed. "
            "Persistent SQLite and alternate DB files are forbidden. "
            "Set AIRFARE_ALLOW_SQLITE_MEMORY=1 only for ephemeral :memory: pytest fixtures."
        )

    options: dict[str, Any] = {"pool_pre_ping": True}
    if using_sqlite:
        options.update(
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    engine: Engine = create_engine(settings.database_url, **options)
    if using_sqlite:

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(
            dbapi_connection: SQLiteConnection, _connection_record: object
        ) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    factory: sessionmaker[Session] = sessionmaker(engine, expire_on_commit=False)
    factory.bind_engine = engine  # type: ignore[attr-defined]
    return factory


class EmployeeRepository(Repository[Employee]):
    """SQLAlchemy implementation of the employee repository."""

    def __init__(self, session: Session) -> None:
        """Initialize with an active session."""
        self._session = session

    def get(self, entity_id: UUID) -> Employee | None:
        """Find an active employee by identifier."""
        row = self._session.scalar(
            select(EmployeeRow).where(EmployeeRow.id == entity_id, EmployeeRow.deleted_at.is_(None))
        )
        return self._to_domain(row) if row else None

    def list(self, *, limit: int = 100, offset: int = 0) -> Sequence[Employee]:
        """List active employees using bounded pagination."""
        rows = self._session.scalars(
            select(EmployeeRow)
            .where(EmployeeRow.deleted_at.is_(None))
            .order_by(EmployeeRow.code)
            .limit(min(limit, 500))
            .offset(max(offset, 0))
        )
        return tuple(self._to_domain(row) for row in rows)

    def add(self, entity: Employee) -> None:
        """Stage a new employee."""
        self._session.add(
            EmployeeRow(
                id=entity.id,
                company_id=str(entity.company_id),
                code=entity.code,
                full_name=entity.full_name,
                join_date=entity.join_date,
                department=entity.department,
                emp_department=entity.emp_department,
                branch=entity.branch,
                pay_group=entity.pay_group,
                repair_center=entity.repair_center,
                designation=entity.designation,
                nationality=entity.nationality,
                passport_no=entity.passport_no,
                arabic_name=entity.arabic_name,
                cpr_no=entity.cpr_no,
                date_of_birth=entity.date_of_birth,
                gender=entity.gender,
                passport_expiry=entity.passport_expiry,
                visa_no=entity.visa_no,
                visa_expiry=entity.visa_expiry,
                airline_sector=entity.airline_sector,
                travel_class=entity.travel_class,
                last_airticket_date=entity.last_airticket_date,
                sub_section=entity.sub_section,
                reporting_officer_id=str(entity.reporting_officer_id)
                if entity.reporting_officer_id
                else None,
                email=entity.email,
                custom_airfare_rate=entity.custom_airfare_rate,
                max_entitlement_cap_rate=entity.max_entitlement_cap_rate,
                grade=entity.grade,
                contract_type=entity.contract_type,
                origin_country=entity.origin_country,
                employment_status=entity.employment_status,
                basic_salary=entity.basic_salary,
                hra=entity.hra,
                special_duty_allowance=entity.special_duty_allowance,
                monthly_salary=entity.monthly_salary,
                probation_end_date=entity.probation_end_date,
                active=entity.active,
                version=entity.version,
                created_at=entity.created_at,
                updated_at=entity.updated_at,
                deleted_at=entity.deleted_at,
            )
        )

    @staticmethod
    def _to_domain(row: EmployeeRow) -> Employee:
        return Employee(
            id=row.id,
            company_id=coerce_company_id(row.company_id),
            code=row.code,
            full_name=row.full_name,
            join_date=row.join_date,
            department=row.department,
            emp_department=row.emp_department,
            branch=row.branch,
            pay_group=row.pay_group,
            repair_center=row.repair_center,
            designation=row.designation,
            nationality=row.nationality,
            passport_no=row.passport_no,
            arabic_name=row.arabic_name,
            cpr_no=row.cpr_no,
            date_of_birth=row.date_of_birth,
            gender=row.gender,
            passport_expiry=row.passport_expiry,
            visa_no=row.visa_no,
            visa_expiry=row.visa_expiry,
            airline_sector=row.airline_sector,
            travel_class=row.travel_class,
            last_airticket_date=row.last_airticket_date,
            sub_section=row.sub_section,
            reporting_officer_id=str(row.reporting_officer_id).strip()
            if row.reporting_officer_id
            else None,
            email=row.email,
            custom_airfare_rate=row.custom_airfare_rate,
            max_entitlement_cap_rate=row.max_entitlement_cap_rate,
            grade=row.grade,
            contract_type=row.contract_type,
            origin_country=row.origin_country,
            employment_status=row.employment_status,
            basic_salary=getattr(row, "basic_salary", None),
            hra=getattr(row, "hra", None),
            special_duty_allowance=getattr(row, "special_duty_allowance", None),
            monthly_salary=row.monthly_salary,
            probation_end_date=row.probation_end_date,
            active=row.active,
            version=row.version,
            created_at=row.created_at.replace(tzinfo=UTC)
            if row.created_at.tzinfo is None
            else row.created_at,
            updated_at=row.updated_at.replace(tzinfo=UTC)
            if row.updated_at.tzinfo is None
            else row.updated_at,
            deleted_at=row.deleted_at,
        )


_AUDIT_SKIP = frozenset({"version", "created_at", "updated_at", "created_by", "updated_by"})
_AUDIT_SECRET = ("password", "secret", "token", "logo")
_AUDIT_INSERT = frozenset({"code", "full_name", "name", "username", "email"})
_AUDIT_MAX_FIELDS = 30
_AUDIT_MAX_LEN = 180


def _audit_text(value: object) -> str | None:
    """JSON-safe cell. Secrets and file bytes never reach the log."""
    if value is None or isinstance(value, (bytes, memoryview)):
        return None
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value).strip()
    if not text:
        return None
    if len(text) > _AUDIT_MAX_LEN:
        return text[:_AUDIT_MAX_LEN] + "…"
    return text


def _previous_value(session: Session, record: object, key: str, history: object) -> object:
    """Value before this flush. A loaded object already has it; an expired one is read back."""
    deleted = getattr(history, "deleted", ())
    if deleted:
        return deleted[0]
    state = sa_inspect(record)
    if state.identity is None or not getattr(history, "added", ()):
        return None
    column = state.mapper.columns[key]
    pairs = zip(state.mapper.primary_key, state.identity, strict=True)
    match = [column == value for column, value in pairs]
    with session.no_autoflush:
        return session.scalar(select(column).where(*match))


def field_changes(
    session: Session, record: object, action: str
) -> dict[str, dict[str, str | None]]:
    """Old and new values for columns that actually changed.

    BambooHR and greytHR show this on the person. Bookkeeping columns (version,
    timestamps) and anything that looks like a password, token or file are left out.
    """
    inspected = sa_inspect(record)
    changes: dict[str, dict[str, str | None]] = {}
    for column in inspected.mapper.column_attrs:
        key = column.key
        if key in _AUDIT_SKIP or any(part in key.lower() for part in _AUDIT_SECRET):
            continue
        history = inspected.attrs[key].history
        if action == "insert":
            if key not in _AUDIT_INSERT or not history.added:
                continue
            new = _audit_text(history.added[0])
            if new is None:
                continue
            changes[key] = {"old": None, "new": new}
        elif action == "delete":
            if key not in _AUDIT_INSERT:
                continue
            old = _audit_text(getattr(record, key, None))
            if old is not None:
                changes[key] = {"old": old, "new": None}
        elif history.has_changes():
            new = history.added[0] if history.added else getattr(record, key, None)
            before = _audit_text(_previous_value(session, record, key, history))
            after = _audit_text(new)
            if before == after:
                continue
            changes[key] = {"old": before, "new": after}
        if len(changes) >= _AUDIT_MAX_FIELDS:
            break
    return changes


@event.listens_for(Session, "before_flush")
def append_audit_rows(session: Session, flush_context: object, instances: object) -> None:
    """Append an audit row for each changed record, including the fields that moved."""
    for action, records in (
        ("insert", session.new),
        ("update", session.dirty),
        ("delete", session.deleted),
    ):
        for record in tuple(records):
            if isinstance(record, (AuditRow,)) or getattr(record, "__audit__", True) is False:
                continue
            # session.dirty is optimistic: re-assigning an unchanged value (e.g. the
            # biometric sync re-saving attendance days) lands here with no net change.
            if action == "update" and not session.is_modified(record, include_collections=False):
                continue
            changes = field_changes(session, record, action)
            if action == "update" and not changes:
                continue
            identity: Any = getattr(record, "id", "")
            if hasattr(record, "updated_by"):
                record.__dict__["updated_by"] = actor_context.get()
            if action == "insert" and hasattr(record, "created_by"):
                record.__dict__["created_by"] = actor_context.get()
            session.add(
                AuditRow(
                    occurred_at=datetime.now(UTC),
                    actor_id=actor_context.get(),
                    correlation_id=correlation_context.get(),
                    ip_address=ip_context.get(),
                    session_id=session_context.get(),
                    action=action,
                    entity_type=type(record).__name__,
                    entity_id=str(identity),
                    changes=changes,
                )
            )
