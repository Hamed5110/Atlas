"""One-shot MSSQL remap: companies.id UUID to 4-digit (0001) + all company_id FKs.

Run:
  cd "C:\\HCM Airfare"
  set PYTHONPATH=src
  python scripts/remap_company_id_short.py
"""

from __future__ import annotations

import json
import sys

from airfare_management.company_ids import (
    DEFAULT_COMPANY_ID,
    LEGACY_DEFAULT_COMPANY_ID,
    remap_legacy_default_company_id,
)
from airfare_management.config import get_settings
from airfare_management.infrastructure.database import create_session_factory


def main() -> int:
    settings = get_settings()
    sessions = create_session_factory(settings)
    with sessions.begin() as session:
        report = remap_legacy_default_company_id(session)
    print(json.dumps(report, indent=2, default=str))
    print(f"DEFAULT_COMPANY_ID={DEFAULT_COMPANY_ID}")
    print(f"LEGACY={LEGACY_DEFAULT_COMPANY_ID}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
