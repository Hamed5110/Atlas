"""Enterprise employee leave-travel airfare management platform."""

from __future__ import annotations

from pathlib import Path

__version__ = "3.0.23"


def _version_from_file() -> str:
    """Prefer staged VERSION next to the package (installer build), else __version__."""
    for candidate in (
        Path(__file__).resolve().parents[1] / "VERSION",
        Path(__file__).resolve().parent / "VERSION",
    ):
        try:
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError:
            continue
    return __version__


APP_VERSION = _version_from_file()
