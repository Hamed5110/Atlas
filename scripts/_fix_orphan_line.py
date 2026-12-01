"""One-off: soft-delete the orphan commission line (voucher_id IS NULL) found by truth-mode V&V."""
from sqlalchemy import create_engine, text

from airfare_management.config import get_settings

# Same database as the app; the connection string lives only in .env (AIRFARE_DATABASE_URL).
DB_URL = get_settings().database_url

engine = create_engine(DB_URL)
with engine.connect() as conn:
    res = conn.execute(
        text(
            "UPDATE commission_lines "
            "SET deleted_at = SYSUTCDATETIME(), updated_at = SYSUTCDATETIME(), "
            "    updated_by = 'truth-mode-remediation' "
            "WHERE id = 'c2f08303-d3b3-45b1-a845-46208ca68a21' "
            "  AND voucher_id IS NULL AND deleted_at IS NULL"
        )
    )
    conn.commit()
    print("rows updated:", res.rowcount)
    print(
        "live lines now:",
        conn.execute(
            text("SELECT COUNT(*), SUM(amount) FROM commission_lines WHERE deleted_at IS NULL")
        ).fetchone(),
    )
