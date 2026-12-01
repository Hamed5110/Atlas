"""STRUCTURE.md stays true, the layer gate holds, and every operator script compiles without secrets."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "STRUCTURE.md"
PACKAGE = ROOT / "src" / "airfare_management"
FILE_EXTENSIONS = (".py", ".md", ".ps1", ".toml", ".ini", ".yml", ".ts", ".bat", ".example")


def _doc_paths() -> list[str]:
    text = re.sub(r"```.*?```", "", DOC.read_text(encoding="utf-8"), flags=re.S)
    paths = []
    for token in re.findall(r"`([^`\s]+)`", text):
        if re.search(r"[<>*:=\\]", token) or token.startswith(("/", "http")):
            continue
        if "/" in token or token.endswith(FILE_EXTENSIONS):
            paths.append(token)
    return paths


def test_every_path_in_structure_doc_exists() -> None:
    paths = _doc_paths()
    assert len(paths) > 40
    missing = [p for p in paths if not (ROOT / p).exists()]
    assert missing == [], f"STRUCTURE.md names files that do not exist: {missing}"


def test_structure_doc_covers_every_package() -> None:
    text = DOC.read_text(encoding="utf-8")
    packages = [p.name for p in PACKAGE.iterdir() if p.is_dir() and not p.name.startswith("__")]
    undocumented = [name for name in packages if f"{name}/" not in text]
    assert undocumented == [], f"Add these packages to STRUCTURE.md: {undocumented}"


def test_layer_import_gate_passes() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_layer_imports.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


SCRIPTS = sorted((ROOT / "scripts").rglob("*.py")) + sorted((ROOT / "tests" / "api").glob("*.py"))
INLINE_DB_PASSWORD = re.compile(r"mssql\+pyodbc://[^:/@\s\"']+:(?!\$\{)[^@\s\"']+@")
INLINE_LOGIN_PASSWORD = re.compile(r"""["']password["']\s*[:=]\s*["']([^"'$]{6,})["']""")
DELIBERATELY_WRONG = re.compile(r"wrong|bad|invalid", re.I)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_compiles_and_holds_no_credentials(script: Path) -> None:
    source = script.read_text(encoding="utf-8")
    compile(source, str(script), "exec")
    assert not INLINE_DB_PASSWORD.search(source), "read the database URL from settings"
    literals = [m for m in INLINE_LOGIN_PASSWORD.findall(source) if not DELIBERATELY_WRONG.search(m)]
    assert literals == [], "read the password from the environment"


POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
PS_SCRIPTS = sorted(ROOT.glob("*.ps1")) + sorted((ROOT / "scripts").rglob("*.ps1"))


@pytest.mark.skipif(POWERSHELL is None, reason="PowerShell not installed")
def test_powershell_scripts_parse() -> None:
    files = ",".join(f"'{p}'" for p in PS_SCRIPTS)
    command = (
        f"$bad = foreach ($f in @({files})) {{ $e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$null, [ref]$e); "
        "if ($e) { \"${f}: $($e[0].Message)\" } }; $bad"
    )
    result = subprocess.run(
        [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", result.stdout
