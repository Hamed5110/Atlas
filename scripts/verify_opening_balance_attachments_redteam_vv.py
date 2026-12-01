"""Thin wrapper — implementation in scripts/suites/verify_opening_balance_attachments_redteam_vv.py

Prefer the master harness: py -3 scripts/verify_master_redteam_vv.py
"""
from __future__ import annotations

import runpy
from pathlib import Path

_SUITE = Path(__file__).resolve().parent / "suites" / "verify_opening_balance_attachments_redteam_vv.py"
runpy.run_path(str(_SUITE), run_name="__main__")
