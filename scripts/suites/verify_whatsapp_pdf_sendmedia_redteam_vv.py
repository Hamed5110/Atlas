"""Red Team V&V â€” WhatsApp PDF sendMedia 400 (data-URI vs raw base64).

Logic:
  L1 Evolution sendMedia accepts URL or class-validator isBase64 only.
  L2 data:application/pdf;base64,â€¦ fails isBase64 â†’ HTTP 400.
  L3 fileName required for document base64.
  L4 ATLAS must POST raw base64 + fileName + mediatype=document.

Algorithm:
  normalize media â†’ strip data-URI â†’ whitespace collapse â†’ sendMedia â†’ audit.

Run:
  & 'C:\\HCM Airfare\\.venv\\Scripts\\python.exe' `
    C:\\Airfare_Allowance\\scripts\\verify_whatsapp_pdf_sendmedia_redteam_vv.py
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HCM = Path(r"C:\HCM Airfare")
sys.path.insert(0, str(HCM / "src"))

BASE = "http://127.0.0.1:3389"
EVO = "http://127.0.0.1:8080"
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "whatsapp_pdf_sendmedia"

MIN_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@dataclass
class Check:
    id: str
    title: str
    status: str
    evidence: str
    severity: str = "P0"


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, c: Check) -> None:
        self.checks.append(c)

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "FAIL"]


def evo_post(path: str, body: dict, api_key: str, timeout: float = 60.0):
    req = urllib.request.Request(
        EVO.rstrip("/") + path,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "apikey": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            parsed = raw.decode("utf-8", errors="replace")[:300]
        return e.code, parsed
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def evo_get(path: str, api_key: str):
    req = urllib.request.Request(
        EVO.rstrip("/") + path,
        method="GET",
        headers={"apikey": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        try:
            return e.code, json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, raw.decode("utf-8", errors="replace")[:200]
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def http_api(method: str, path: str, *, token: str | None = None, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE.rstrip("/") + path, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        try:
            return e.code, json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, raw.decode("utf-8", errors="replace")[:300]
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    report = Report()

    from airfare_management.whatsapp.client import EvolutionClient

    raw = base64.b64encode(MIN_PDF).decode("ascii")
    data_uri = f"data:application/pdf;base64,{raw}"
    norm = EvolutionClient._normalize_media_base64(data_uri, "application/pdf")
    report.add(
        Check(
            "L1",
            "Client strips data-URI to raw base64",
            "PASS" if norm == raw and not norm.startswith("data:") else "FAIL",
            f"norm_prefix={norm[:24]}",
        )
    )

    prev = os.getcwd()
    try:
        os.chdir(HCM)
        from airfare_management.config import get_settings

        get_settings.cache_clear()
        s = get_settings()
        api_key = s.evolution_api_key
        instance = (s.whatsapp_default_instance or "atlas-smoke-test").strip()
        user = s.bootstrap_admin_username
        pwd = s.bootstrap_admin_password
    finally:
        os.chdir(prev)

    if not api_key:
        report.add(Check("E0", "Evolution API key configured", "FAIL", "missing"))
        _write(report)
        return 1
    report.add(Check("E0", "Evolution API key configured", "PASS", instance))

    st, state = evo_get(f"/instance/connectionState/{instance}", api_key)
    conn = ""
    if isinstance(state, dict):
        conn = str(
            (state.get("instance") or {}).get("state")
            or state.get("state")
            or state
        )
    report.add(
        Check(
            "E1",
            f"Instance {instance} connection state",
            "PASS" if st == 200 else "FAIL",
            f"status={st} state={conn}",
            severity="P1",
        )
    )

    # Prove data-URI is rejected by Evolution (root cause of toast).
    st_bad, body_bad = evo_post(
        f"/message/sendMedia/{instance}",
        {
            "number": "97335000001",
            "mediatype": "document",
            "mimetype": "application/pdf",
            "media": data_uri,
            "fileName": "redteam-bad.pdf",
            "caption": "should-fail",
        },
        api_key,
    )
    bad_msg = str(body_bad)[:220]
    report.add(
        Check(
            "E2",
            "data-URI sendMedia rejected (expected 400)",
            "PASS" if st_bad == 400 else "FAIL",
            f"status={st_bad} {bad_msg}",
        )
    )

    # Raw base64 must pass the controller gate (may still fail if number invalid / offline).
    st_ok, body_ok = evo_post(
        f"/message/sendMedia/{instance}",
        {
            "number": "97333501077",
            "mediatype": "document",
            "mimetype": "application/pdf",
            "media": raw,
            "fileName": "redteam-ok.pdf",
            "caption": "ATLAS Red Team PDF",
        },
        api_key,
        timeout=120,
    )
    # 201/200 = delivered; 400 with "Owned media" = still broken; other 400 = number/session
    owned = "owned media" in str(body_ok).lower() or "url or base64" in str(body_ok).lower()
    gate_ok = st_ok in (200, 201) or (st_ok == 400 and not owned)
    report.add(
        Check(
            "E3",
            "raw base64 passes Evolution isBase64 gate",
            "PASS" if gate_ok else "FAIL",
            f"status={st_ok} {str(body_ok)[:220]}",
        )
    )
    if st_ok in (200, 201):
        report.add(
            Check(
                "E4",
                "Live PDF delivered to 97333501077",
                "PASS",
                f"status={st_ok}",
                severity="P1",
            )
        )
    else:
        report.add(
            Check(
                "E4",
                "Live PDF delivered to 97333501077",
                "WARN" if gate_ok else "FAIL",
                f"gate cleared; delivery status={st_ok} {str(body_ok)[:160]}",
                severity="P1",
            )
        )

    # Unit file markers in client
    client_src = (HCM / "src" / "airfare_management" / "whatsapp" / "client.py").read_text(
        encoding="utf-8"
    )
    report.add(
        Check(
            "C1",
            "client uses _normalize_media_base64 (not data-URI prefix)",
            "PASS"
            if "_normalize_media_base64" in client_src
            and 'f"data:{mime};base64,{raw}"' not in client_src
            else "FAIL",
            "whatsapp/client.py",
        )
    )

    st_login, login = http_api(
        "POST", "/v1/auth/login", body={"username": user, "password": pwd}
    )
    token = login.get("access_token") if isinstance(login, dict) else None
    report.add(
        Check(
            "A0",
            "API login",
            "PASS" if st_login == 200 and token else "FAIL",
            f"status={st_login}",
        )
    )

    _write(report)
    # WARN counts as pass for exit code
    hard = [c for c in report.checks if c.status == "FAIL"]
    print(f"PASS {len(report.checks) - len(hard)} / {len(report.checks)} (FAIL={len(hard)})")
    for c in report.checks:
        print(f"  [{c.status}] {c.id} {c.title} â€” {c.evidence[:140]}")
    return 1 if hard else 0


def _write(report: Report) -> None:
    lines = ["# WhatsApp PDF sendMedia Red Team V&V", ""]
    for c in report.checks:
        lines.append(f"- [{c.status}] **{c.id}** {c.title}: {c.evidence}")
    (EVIDENCE / "WHATSAPP_PDF_SENDMEDIA_VV.txt").write_text("\n".join(lines), encoding="utf-8")
    (EVIDENCE / "WHATSAPP_PDF_SENDMEDIA_VV.json").write_text(
        json.dumps([c.__dict__ for c in report.checks], indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    raise SystemExit(main())

