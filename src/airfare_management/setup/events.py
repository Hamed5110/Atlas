"""install_repair.log (human) and install_repair.jsonl (machine) writer with secret redaction."""

from __future__ import annotations

import json
import re
import traceback as tb
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

LOG_NAME = "install_repair.log"
JSONL_NAME = "install_repair.jsonl"
MAX_LOG_BYTES = 10 * 1024 * 1024

_URL_CREDENTIALS = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)([^:/@\s]+):([^@\s]+)@")
_KEY_VALUE = re.compile(
    r"(?i)\b(password|pwd|secret|api[_-]?key|token|superpassword|jwt_secret)(\s*[=:]\s*)([^\s;&\"']+)"
)
_ODBC_PWD = re.compile(r"(?i)(PWD=)(\{[^}]*\}|[^;]*)")


def redact(text: str) -> str:
    """Mask credentials in URLs, key=value pairs and ODBC connection strings."""
    text = _URL_CREDENTIALS.sub(r"\1\2:***@", text)
    text = _ODBC_PWD.sub(r"\1***", text)
    return _KEY_VALUE.sub(r"\1\2***", text)


class SetupError(Exception):
    """Installer failure carrying a catalog code (E101..E599) and an optional sub-log path."""

    def __init__(self, code: str, message: str, *, sublog: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.sublog = sublog

    @property
    def exit_code(self) -> int:
        return int(self.code[1:])


@dataclass
class EventLog:
    """Appends one line per event to both log files; never raises."""

    log_dir: Path
    run_id: str = "manual"
    version: str = ""
    mode: str = ""
    step: str = "-"
    _ready: bool = field(default=False, init=False)

    def _prepare(self) -> None:
        if self._ready:
            return
        self.log_dir.mkdir(parents=True, exist_ok=True)
        for name in (LOG_NAME, JSONL_NAME):
            path = self.log_dir / name
            if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                path.rename(path.with_name(f"{path.stem}-{stamp}{path.suffix}"))
        self._ready = True

    def write(
        self,
        level: str,
        message: str,
        *,
        code: str | None = None,
        exit_code: int | None = None,
        sublog: str | None = None,
        exc: BaseException | None = None,
        attempt: int | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        try:
            self._prepare()
            now = datetime.now().astimezone()
            message = redact(message)
            trace = redact("".join(tb.format_exception(exc))) if exc is not None else None
            parts = [
                now.isoformat(timespec="milliseconds"),
                level.upper(),
                f"run={self.run_id}",
                self.step,
                code or "-",
                message,
            ]
            if exit_code is not None:
                parts.append(f"exit={exit_code}")
            if attempt is not None:
                parts.append(f"attempt={attempt}")
            if sublog:
                parts.append(f"log={sublog}")
            line = " | ".join(parts)
            if trace:
                line += "\n" + "\n".join("    " + row for row in trace.rstrip().splitlines())
            with (self.log_dir / LOG_NAME).open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            record = {
                "ts": now.isoformat(timespec="milliseconds"),
                "run_id": self.run_id,
                "version": self.version,
                "mode": self.mode,
                "step": self.step,
                "level": level.upper(),
                "code": code,
                "message": message,
                "exit_code": exit_code,
                "sublog": sublog,
                "traceback": trace,
                "attempt": attempt,
                "source": "python",
            }
            if data:
                record["data"] = json.loads(redact(json.dumps(data, default=str)))
            with (self.log_dir / JSONL_NAME).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def info(self, message: str, **kwargs: Any) -> None:
        self.write("INFO", message, **kwargs)

    def warn(self, message: str, **kwargs: Any) -> None:
        self.write("WARN", message, **kwargs)

    def error(self, message: str, **kwargs: Any) -> None:
        self.write("ERROR", message, **kwargs)


def read_events(log_dir: Path) -> list[dict[str, Any]]:
    """All parseable events from install_repair.jsonl (oldest first)."""
    path = log_dir / JSONL_NAME
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            events.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return events


RUN_COMPLETE = "RUN COMPLETE"


def last_run_failures(log_dir: Path, exclude_run: str | None = None) -> tuple[str | None, list[dict[str, Any]]]:
    """(run_id, ERROR events) of the most recent earlier run, unless that run later completed."""
    events = [e for e in read_events(log_dir) if e.get("run_id") != exclude_run]
    if not events:
        return None, []
    run_id = events[-1].get("run_id")
    run = [e for e in events if e.get("run_id") == run_id]
    if any(str(e.get("message", "")).startswith(RUN_COMPLETE) for e in run):
        return run_id, []
    return run_id, [e for e in run if e.get("level") == "ERROR"]
