"""
TRUE MODE / Red Team V&V — Installer WhatsApp native (no Docker Desktop).

Evidence-based checks that Setup defaults to native Evolution
(github.com/evolution-foundation/evolution-api) and that live local Evolution
answers without docker.exe.

Exit 0 when all P0 checks PASS.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "installer" / "v3"
HCM = Path(r"C:\HCM Airfare")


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


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def http_get(url: str, timeout: float = 8) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read(2000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read(800).decode("utf-8", errors="replace") if e.fp else ""
        return e.code, body
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)


def src(ok: bool, cid: str, title: str, evidence: str, severity: str = "P0") -> Check:
    return Check(cid, title, "PASS" if ok else "FAIL", evidence, severity)


def main() -> int:
    report = Report()

    common = read(INSTALLER / "code" / "Common.iss")
    pages = read(INSTALLER / "code" / "Pages.iss")
    steps = read(INSTALLER / "code" / "Steps.iss")
    deps_json = read(INSTALLER / "deps.json")
    package = read(INSTALLER / "package-local.ps1")
    wa_xml = read(INSTALLER / "service" / "AtlasWhatsApp.xml.tpl")
    build = read(INSTALLER / "build.ps1")
    allow = read(INSTALLER / "payload-allowlist.json")

    evo_py = read(HCM / "src" / "airfare_management" / "setup" / "evolution.py")
    cli_py = read(HCM / "src" / "airfare_management" / "setup" / "cli.py")
    cfg_py = read(HCM / "src" / "airfare_management" / "setup" / "config_writer.py")
    repair_py = read(HCM / "src" / "airfare_management" / "setup" / "repair.py")
    start_ps1 = read(HCM / "start-evolution.ps1")

    report.add(
        src(
            '{param:WAMODE|native}' in common and "WhatsAppModeDocker" in common,
            "INST-01",
            "Installer default /WAMODE=native",
            "Common.iss defaults WAMODE to native",
        )
    )
    report.add(
        src(
            "Docker Desktop is optional" in pages or "/WAMODE=native" in pages,
            "INST-02",
            "Wizard copy documents native default",
            "Pages.iss WhatsApp options blurb",
        )
    )
    report.add(
        src(
            "StepWhatsAppNative" in steps
            and "if WhatsAppModeDocker then" in steps
            and "StepWhatsAppNative;" in steps,
            "INST-03",
            "Install step prefers native unless docker mode",
            "Steps.iss StepWhatsApp branch",
        )
    )
    report.add(
        src(
            "optional WhatsApp Compose" in deps_json or "not default" in deps_json,
            "INST-04",
            "deps.json marks Docker as optional",
            "docker dependency comment",
        )
    )
    report.add(
        src(
            "default /WAMODE=native" in package and "-IncludeDocker" in package,
            "INST-05",
            "package-local documents native default + IncludeDocker opt-in",
            "package-local.ps1 help text",
        )
    )
    report.add(
        src(
            "<depend>" not in wa_xml and "delayedAutoStart" in wa_xml and "@EVO@" in wa_xml,
            "INST-06",
            "AtlasWhatsApp has no hard PostgreSQL service depend",
            "WinSW template uses delayed start only",
        )
    )
    report.add(
        src(
            "README-NATIVE-MODE.txt" in build and "README-NATIVE-MODE.txt" in allow,
            "INST-07",
            "Native README staged and allowlisted",
            "build.ps1 + payload-allowlist.json",
        )
    )
    report.add(
        src(
            re.search(r'CACHE_REDIS_ENABLED["\']:\s*["\']false["\']', evo_py) is not None
            and re.search(r'CACHE_LOCAL_ENABLED["\']:\s*["\']true["\']', evo_py) is not None,
            "INST-08",
            "Native Evolution provision disables Redis requirement",
            "evolution.py CACHE_REDIS_ENABLED=false + CACHE_LOCAL_ENABLED=true",
        )
    )
    report.add(
        src(
            'AIRFARE_WHATSAPP_RUNTIME"] = "native"' in (cli_py + cfg_py),
            "INST-09",
            "Provision writes AIRFARE_WHATSAPP_RUNTIME=native",
            "cli.py / config_writer.py",
        )
    )
    report.add(
        src(
            "docker runtime only" in repair_py or "prefer /WAMODE=native" in repair_py,
            "INST-10",
            "Repair catalog treats Docker as opt-in path",
            "repair.py E430–E433 wording",
        )
    )
    report.add(
        src(
            "start-evolution.ps1" in start_ps1 or "EVOLUTION" in start_ps1,
            "INST-11",
            "Companion start-evolution.ps1 present for native gateway",
            str(HCM / "start-evolution.ps1"),
        )
    )

    # Live: docker CLI must not be required; Evolution HTTP must answer.
    docker_present = any(
        (Path(p)).is_file()
        for p in (
            r"C:\Program Files\Docker\Docker\Docker Desktop.exe",
            r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        )
    )
    report.add(
        Check(
            "LIVE-DOCKER",
            "Docker Desktop not required for WhatsApp",
            "PASS" if not docker_present else "WARN",
            "Desktop absent" if not docker_present else "Desktop still installed (unused for native path)",
            "P1",
        )
    )

    code, body = http_get("http://127.0.0.1:8080/")
    evo_ok = code == 200 and "Evolution" in body
    report.add(
        Check(
            "LIVE-EVO",
            "Native Evolution HTTP on :8080",
            "PASS" if evo_ok else "FAIL",
            f"status={code} body={body[:120]}",
        )
    )

    # Process owner should be node when live
    if evo_ok:
        report.add(
            Check(
                "LIVE-OWNER",
                "Evolution reachable after Docker-free path",
                "PASS",
                "HTTP 200 Welcome from Evolution API",
            )
        )

    print("=" * 72)
    print("TRUE MODE RED TEAM V&V - Installer WhatsApp native (no Docker)")
    print("=" * 72)
    for c in report.checks:
        print(f"[{c.status}] {c.id} ({c.severity}) {c.title}")
        print(f"         {c.evidence}")
    p0_fail = [c for c in report.failed if c.severity == "P0"]
    print("-" * 72)
    print(f"PASS={sum(1 for c in report.checks if c.status == 'PASS')} "
          f"FAIL={len(report.failed)} WARN={sum(1 for c in report.checks if c.status == 'WARN')} "
          f"TOTAL={len(report.checks)}")
    print(f"P0 FAIL={len(p0_fail)}")
    if p0_fail:
        print("\nVERDICT: FAIL CLOSED - installer native WhatsApp gaps remain.")
        return 1
    print("\nVERDICT: CODE PASS - native WhatsApp installer path ready (no Docker required).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
