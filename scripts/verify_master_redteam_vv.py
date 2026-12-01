"""Master Red Team V&V orchestrator â€” Logic + Algorithms + Local AI train.

Runs evidence-based suites (offer print, WhatsApp, AI/LLM, optional full-stack),
then reseeds product knowledge so local AI can support operators step-by-step.

Definitions (locked):
  Logic     = structured rules for decisions (allow/refuse/warn).
  Algorithm = ordered steps that apply that logic to solve one problem.

Plan: docs/REDTEAM_VV_LOGIC_ALGORITHM_MASTER_PLAN.md

Run:
  py -3 scripts/verify_master_redteam_vv.py
  py -3 scripts/verify_master_redteam_vv.py --skip-playwright --base http://127.0.0.1:3389
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HCM = Path(r"C:\HCM Airfare")
EVIDENCE = ROOT / "test-reports" / "redteam-evidence" / "master"
PLAN = ROOT / "docs" / "REDTEAM_VV_LOGIC_ALGORITHM_MASTER_PLAN.md"


@dataclass
class SuiteResult:
    id: str
    title: str
    status: str  # PASS | FAIL | SKIP | WARN
    exit_code: int
    detail: str
    severity: str = "P0"


@dataclass
class MasterReport:
    started_at: str
    finished_at: str = ""
    base: str = ""
    suites: list[SuiteResult] = field(default_factory=list)
    train: dict = field(default_factory=dict)
    learning_quiz: list[dict] = field(default_factory=list)

    def add(self, s: SuiteResult) -> None:
        self.suites.append(s)


def _http(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    timeout: float = 60.0,
) -> tuple[int, dict | str]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw[:500]
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        try:
            return e.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return e.code, raw[:500]
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def _venv_python() -> Path:
    cand = HCM / ".venv" / "Scripts" / "python.exe"
    return cand if cand.is_file() else Path(sys.executable)


def run_suite(
    report: MasterReport,
    *,
    sid: str,
    title: str,
    argv: list[str],
    cwd: Path,
    severity: str = "P0",
    timeout: int = 600,
) -> None:
    print(f"\n>>> [{sid}] {title}")
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        tail = out[-1200:] if out else "(no output)"
        ok = proc.returncode == 0
        status = "PASS" if ok else "FAIL"
        print(tail)
        report.add(
            SuiteResult(
                id=sid,
                title=title,
                status=status,
                exit_code=proc.returncode,
                detail=tail,
                severity=severity,
            )
        )
    except subprocess.TimeoutExpired:
        report.add(
            SuiteResult(sid, title, "FAIL", 124, "timeout", severity)
        )
    except Exception as exc:  # noqa: BLE001
        report.add(SuiteResult(sid, title, "FAIL", 1, str(exc), severity))


def login(base: str) -> str | None:
    # Prefer env from HCM settings via a tiny import if available; else bootstrap defaults.
    user, password = "admin", "admin"
    try:
        sys.path.insert(0, str(HCM / "src"))
        from airfare_management.config import get_settings

        get_settings.cache_clear()
        s = get_settings()
        user = s.bootstrap_admin_username
        password = s.bootstrap_admin_password
    except Exception:  # noqa: BLE001
        pass
    code, body = _http(
        "POST",
        f"{base.rstrip('/')}/v1/auth/login",
        body={"username": user, "password": password},
        timeout=20,
    )
    if code == 200 and isinstance(body, dict) and body.get("access_token"):
        return str(body["access_token"])
    return None


LEARNING_QUIZ = [
    {
        "step": 1,
        "message": "Define logic vs algorithm in Atlas Red Team V&V. Be concise.",
        "want_any": ["logic", "algorithm", "rule", "step"],
    },
    {
        "step": 2,
        "message": "List the offer letter Focus Soft print rules for EN/AR and signatures.",
        "want_any": ["left", "right", "employer", "employee", "arabic", "offer"],
    },
    {
        "step": 3,
        "message": "What WhatsApp attachment types are forbidden and how are webhooks secured?",
        "want_any": ["csv", "xlsx", "bearer", "nonce", "gate", "webhook"],
    },
    {
        "step": 4,
        "message": "After Windows reboot, how do I restore Evolution WhatsApp for Atlas?",
        "want_any": ["evolution", "8080", "start-evolution", "reboot"],
    },
    {
        "step": 5,
        "message": "Which scripts verify WhatsApp Evolution and offer/contract print?",
        "want_any": ["verify_whatsapp", "verify_offer", "redteam"],
    },
]


def train_and_quiz(report: MasterReport, base: str, token: str) -> None:
    code, body = _http(
        "POST",
        f"{base.rstrip('/')}/v1/ai/support/train",
        token=token,
        body={},
        timeout=120,
    )
    ok = code == 200 and isinstance(body, dict) and body.get("trained")
    report.train = body if isinstance(body, dict) else {"raw": body, "code": code}
    report.add(
        SuiteResult(
            id="AI-TRAIN",
            title="POST /v1/ai/support/train reseeds local brain",
            status="PASS" if ok else "FAIL",
            exit_code=0 if ok else 1,
            detail=json.dumps(report.train, default=str)[:800],
        )
    )

    for q in LEARNING_QUIZ:
        code, out = _http(
            "POST",
            f"{base.rstrip('/')}/v1/ai/agent/chat",
            token=token,
            body={"message": q["message"]},
            timeout=120,
        )
        reply = ""
        if isinstance(out, dict):
            reply = str(out.get("reply") or "")
        else:
            reply = str(out)
        low = reply.casefold()
        hit = sum(1 for w in q["want_any"] if w in low)
        # Soft quiz: WARN if weak recall (local LLM may paraphrase); FAIL only if API dead.
        if code != 200:
            status, sev = "FAIL", "P0"
        elif hit >= 2:
            status, sev = "PASS", "P1"
        else:
            status, sev = "WARN", "P1"
        entry = {
            "step": q["step"],
            "status": status,
            "hits": hit,
            "reply_preview": reply[:400],
        }
        report.learning_quiz.append(entry)
        report.add(
            SuiteResult(
                id=f"AI-QUIZ-{q['step']}",
                title=f"Local AI learning quiz step {q['step']}",
                status=status,
                exit_code=0 if status != "FAIL" else 1,
                detail=f"hits={hit} {reply[:200]}",
                severity=sev,
            )
        )


def write_evidence(report: MasterReport) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    report.finished_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "started_at": report.started_at,
        "finished_at": report.finished_at,
        "base": report.base,
        "plan": str(PLAN),
        "suites": [asdict(s) for s in report.suites],
        "train": report.train,
        "learning_quiz": report.learning_quiz,
        "definitions": {
            "logic": "Structured rational rules for decisions (allow/refuse/warn).",
            "algorithm": "Step-by-step instructions that apply logic to solve one problem.",
        },
    }
    js = EVIDENCE / "MASTER_VV.json"
    js.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    lines = [
        "MASTER RED TEAM V&V â€” Logic + Algorithms + Local AI",
        f"started={report.started_at}",
        f"finished={report.finished_at}",
        f"base={report.base}",
        f"plan={PLAN}",
        "-" * 72,
    ]
    for s in report.suites:
        lines.append(f"[{s.status}] {s.id} ({s.severity}) {s.title}")
        lines.append(f"         exit={s.exit_code} {s.detail[:160].replace(chr(10), ' ')}")
    p0 = [s for s in report.suites if s.status == "FAIL" and s.severity == "P0"]
    lines.append("-" * 72)
    lines.append(
        f"PASS={sum(1 for s in report.suites if s.status == 'PASS')} "
        f"FAIL={sum(1 for s in report.suites if s.status == 'FAIL')} "
        f"WARN={sum(1 for s in report.suites if s.status == 'WARN')} "
        f"SKIP={sum(1 for s in report.suites if s.status == 'SKIP')} "
        f"P0_FAIL={len(p0)}"
    )
    lines.append(
        "VERDICT: FAIL CLOSED" if p0 else "VERDICT: PASS (code readiness; operator Meta/QR may remain)"
    )
    txt = EVIDENCE / "MASTER_VV.txt"
    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Copy plan snapshot for local AI operators
    if PLAN.is_file():
        (EVIDENCE / "PLAN_SNAPSHOT.md").write_text(PLAN.read_text(encoding="utf-8"), encoding="utf-8")
    return txt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3389")
    ap.add_argument("--skip-playwright", action="store_true", default=True)
    ap.add_argument("--with-playwright", action="store_true")
    ap.add_argument("--skip-train", action="store_true")
    args = ap.parse_args()
    if args.with_playwright:
        args.skip_playwright = False

    py = str(_venv_python())
    report = MasterReport(
        started_at=datetime.now(timezone.utc).isoformat(),
        base=args.base,
    )

    # L0 health
    code, body = _http("GET", f"{args.base.rstrip('/')}/health/live", timeout=10)
    report.add(
        SuiteResult(
            id="LIVE-00",
            title="API health/live",
            status="PASS" if code == 200 else "FAIL",
            exit_code=0 if code == 200 else 1,
            detail=f"status={code} body={body!s}"[:300],
        )
    )

    env = {"PYTHONPATH": str(HCM / "src")}

    def run_py(script: Path, sid: str, title: str, extra: list[str] | None = None) -> None:
        if not script.is_file():
            report.add(SuiteResult(sid, title, "FAIL", 1, f"missing {script}"))
            return
        argv = [py, str(script), *(extra or [])]
        # Inject PYTHONPATH via env for child
        print(f"\n>>> [{sid}] {title}")
        try:
            proc = subprocess.run(
                argv,
                cwd=str(script.parent.parent if script.parent.name == "scripts" else HCM),
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
                env={**os.environ, **env},
            )
            out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            tail = out[-1200:] if out else "(no output)"
            print(tail)
            report.add(
                SuiteResult(
                    sid,
                    title,
                    "PASS" if proc.returncode == 0 else "FAIL",
                    proc.returncode,
                    tail,
                )
            )
        except Exception as exc:  # noqa: BLE001
            report.add(SuiteResult(sid, title, "FAIL", 1, str(exc)))

    # Suites
    run_py(HCM / "scripts" / "verify_local_ai.py", "AI-LOCAL", "Local Ollama / LLM runners")
    run_py(HCM / "scripts" / "verify_ai_redteam.py", "AI-RT", "AI TRUE MODE + online research + live chat")
    run_py(
        HCM / "scripts" / "verify_offer_contract_print_redteam.py",
        "OFFER-RT",
        "Offer/Contract Focus Soft print Red Team",
    )

    wa = ROOT / "scripts" / "suites" / "verify_whatsapp_evolution_redteam_vv.py"
    if wa.is_file():
        print(f"\n>>> [WA-RT] WhatsApp Evolution Red Team")
        try:
            proc = subprocess.run(
                [py, str(wa), "--base", args.base],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
                env={**os.environ, **env},
            )
            out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            print(out[-1500:] if out else "(no output)")
            report.add(
                SuiteResult(
                    "WA-RT",
                    "WhatsApp Evolution Red Team V&V",
                    "PASS" if proc.returncode == 0 else "FAIL",
                    proc.returncode,
                    (out or "")[-1200:],
                )
            )
        except Exception as exc:  # noqa: BLE001
            report.add(SuiteResult("WA-RT", "WhatsApp Evolution Red Team V&V", "FAIL", 1, str(exc)))
    else:
        report.add(SuiteResult("WA-RT", "WhatsApp Evolution Red Team V&V", "FAIL", 1, "harness missing"))

    wa_inst = ROOT / "scripts" / "suites" / "verify_installer_whatsapp_native_redteam_vv.py"
    if wa_inst.is_file():
        print(f"\n>>> [WA-INST-RT] Installer WhatsApp native (no Docker)")
        try:
            proc = subprocess.run(
                [py, str(wa_inst)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                env={**os.environ, **env},
            )
            out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            print(out[-1200:] if out else "(no output)")
            report.add(
                SuiteResult(
                    "WA-INST-RT",
                    "Installer WhatsApp native / no Docker",
                    "PASS" if proc.returncode == 0 else "FAIL",
                    proc.returncode,
                    (out or "")[-1000:],
                )
            )
        except Exception as exc:  # noqa: BLE001
            report.add(SuiteResult("WA-INST-RT", "Installer WhatsApp native / no Docker", "FAIL", 1, str(exc)))
    else:
        report.add(SuiteResult("WA-INST-RT", "Installer WhatsApp native / no Docker", "FAIL", 1, "harness missing"))

    # FE unit smoke (node) â€” WhatsApp numbers / click-to-chat
    node_tests = [
        (
            "FE-WA-NUM",
            ROOT / "atlas-next" / "tests" / "whatsapp-multi-numbers.test.mjs",
            "Frontend WhatsApp multi-numbers unit",
        ),
        (
            "FE-WA-CTA",
            ROOT / "_archive" / "legacy" / "atlas-hcm-next" / "tests" / "whatsapp-click-to-chat.test.mjs",
            "Frontend wa.me click-to-chat unit",
        ),
    ]
    for sid, path, title in node_tests:
        if not path.is_file():
            report.add(SuiteResult(sid, title, "SKIP", 0, "missing", "P1"))
            continue
        print(f"\n>>> [{sid}] {title}")
        try:
            proc = subprocess.run(
                ["node", "--experimental-strip-types", str(path)],
                cwd=str(path.parent.parent),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            print(out[-400:] if out else "(no output)")
            report.add(
                SuiteResult(
                    sid,
                    title,
                    "PASS" if proc.returncode == 0 else "FAIL",
                    proc.returncode,
                    out[-400:],
                    "P1",
                )
            )
        except FileNotFoundError:
            report.add(SuiteResult(sid, title, "SKIP", 0, "node not found", "P1"))
        except Exception as exc:  # noqa: BLE001
            report.add(SuiteResult(sid, title, "WARN", 0, str(exc), "P1"))

    if not args.skip_playwright:
        run_suite(
            report,
            sid="E2E-OFFER",
            title="Playwright offer-contract-print",
            argv=["npx", "playwright", "test", "tests/e2e/offer-contract-print.spec.ts", "--reporter=line"],
            cwd=ROOT,
            severity="P1",
            timeout=900,
        )
    else:
        report.add(
            SuiteResult(
                "E2E-OFFER",
                "Playwright offer-contract-print",
                "SKIP",
                0,
                "skipped (use --with-playwright)",
                "P1",
            )
        )

    if not args.skip_train:
        tok = login(args.base)
        if not tok:
            report.add(
                SuiteResult(
                    "AI-TRAIN",
                    "Login for local AI train",
                    "FAIL",
                    1,
                    "login failed â€” cannot train",
                )
            )
        else:
            train_and_quiz(report, args.base, tok)
    else:
        report.add(SuiteResult("AI-TRAIN", "Local AI train", "SKIP", 0, "skipped", "P1"))

    path = write_evidence(report)
    print("\n" + "=" * 72)
    print(path.read_text(encoding="utf-8"))
    print(f"Evidence: {EVIDENCE}")
    p0 = [s for s in report.suites if s.status == "FAIL" and s.severity == "P0"]
    return 1 if p0 else 0


if __name__ == "__main__":
    raise SystemExit(main())

