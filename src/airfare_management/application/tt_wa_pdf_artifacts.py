"""Register WhatsApp attendance PDF artifacts in MSSQL (layout version + path)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from sqlalchemy.orm import Session

from airfare_management.infrastructure.documents import PDF_CREATOR, PDF_LAYOUT_VERSION
from airfare_management.infrastructure.schema import new_id
from airfare_management.infrastructure.time_tracking_schema import TtWaPdfArtifactRow

_V3_MARKER = PDF_CREATOR.encode("ascii")


class PdfLayoutError(RuntimeError):
    """PDF missing V3 fingerprint — refuse WhatsApp send."""


def assert_v3_pdf(pdf_bytes: bytes) -> None:
    if not pdf_bytes.startswith(b"%PDF"):
        raise PdfLayoutError("Not a PDF")
    if _V3_MARKER not in pdf_bytes:
        raise PdfLayoutError(
            f"PDF missing {PDF_CREATOR} fingerprint (zombie/old renderer). "
            "Refuse send — Date would wrap."
        )


def render_late_alert_pdf_fresh(
    *,
    title: str,
    company_name: str,
    rows: Sequence[Sequence[Any]],
    work_date: date,
    timeout_seconds: float = 60.0,
) -> bytes:
    """Render late PDF in a **new** Python process so disk V3 code always loads.

    Escapes uvicorn zombies that keep old Paragraph/hyphen modules in RAM.
    """
    payload = {
        "title": title,
        "company_name": company_name,
        "work_date": work_date.isoformat(),
        "rows": [list(r) for r in rows],
    }
    env = os.environ.copy()
    # airfare_management package lives under .../src
    src_root = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = src_root + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "airfare_management.tools.render_late_pdf"],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        timeout=timeout_seconds,
        env=env,
        cwd=str(Path(src_root).parent),
    )
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace")[:400]
        raise PdfLayoutError(f"subprocess render failed ({proc.returncode}): {err}")
    pdf = proc.stdout or b""
    assert_v3_pdf(pdf)
    return pdf


def register_wa_pdf_artifact(
    session: Session,
    *,
    company_id: str,
    work_date: date,
    role: str,
    alert_type: str,
    file_path: Path | str,
    pdf_bytes: bytes,
    layout_version: str = PDF_LAYOUT_VERSION,
) -> dict[str, Any]:
    """Persist artifact metadata; returns dict for API/test-send responses."""
    assert_v3_pdf(pdf_bytes)
    path = Path(file_path)
    digest = hashlib.sha256(pdf_bytes).hexdigest()
    row = TtWaPdfArtifactRow(
        id=new_id(),
        company_id=company_id,
        work_date=work_date,
        role=(role or "").strip().lower() or "hr",
        alert_type=(alert_type or "test").strip()[:40],
        layout_version=(layout_version or PDF_LAYOUT_VERSION)[:40],
        file_path=str(path)[:500],
        sha256=digest,
        byte_size=len(pdf_bytes),
    )
    session.add(row)
    return {
        "id": row.id,
        "layout_version": row.layout_version,
        "sha256": digest,
        "byte_size": row.byte_size,
        "file_path": row.file_path,
    }


def purge_non_v3_wa_pdfs(root: Path) -> int:
    """Delete on-disk WA PDFs that lack the V3 creator fingerprint."""
    if not root.exists():
        return 0
    removed = 0
    for pdf in root.rglob("*.pdf"):
        try:
            data = pdf.read_bytes()
        except OSError:
            continue
        if _V3_MARKER not in data:
            try:
                pdf.unlink()
                removed += 1
            except OSError:
                pass
    return removed
