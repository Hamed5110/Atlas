"""Help library for the local AI: help documents chunked by heading into MSSQL ai_help_chunks.

Files are re-read only when their SHA-256 changes. Readers get a process cache keyed on the
table's row count and newest updated_at, so recall never re-parses or re-queries chunk bodies
unless a sync actually changed something.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import threading
import zipfile
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from airfare_management.infrastructure.ops_store_schema import AiHelpChunkRow

LOGGER = logging.getLogger(__name__)

APP_ROOT = Path(__file__).resolve().parents[3]
SUPPORTED_SUFFIXES = frozenset({".md", ".txt", ".docx"})
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CHUNK_CHARS = 1800
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_cache_lock = threading.Lock()
_cache: dict[str, Any] = {"key": None, "docs": []}


def _resolve_roots(doc_paths: str) -> list[Path]:
    roots: list[Path] = []
    for raw in doc_paths.split(";"):
        raw = raw.strip()
        if not raw:
            continue
        path = Path(raw)
        if not path.is_absolute():
            path = APP_ROOT / path
        path = path.resolve()
        if path.exists() and path not in roots:
            roots.append(path)
    return roots


def discover_help_files(doc_paths: str, exclude: str) -> list[tuple[str, Path]]:
    """Return (label, path) for every help file under the configured roots."""
    pattern = re.compile(exclude) if exclude else None
    found: dict[str, Path] = {}
    for root in _resolve_roots(doc_paths):
        candidates: Iterable[Path] = [root] if root.is_file() else sorted(root.rglob("*"))
        for path in candidates:
            if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            base = root.parent if root.is_file() else root
            relative = path.relative_to(base).as_posix()
            if pattern is not None and pattern.search(relative):
                continue
            label = f"{base.parent.name}/{base.name}/{relative}"
            found.setdefault(label, path)
    return sorted(found.items())


def _docx_markdown(data: bytes) -> str:
    """Flatten a .docx body to markdown-style text, mapping Heading N styles to #."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    lines: list[str] = []
    for para in root.iter(f"{_W}p"):
        text = "".join(node.text or "" for node in para.iter(f"{_W}t")).strip()
        if not text:
            continue
        style = para.find(f"{_W}pPr/{_W}pStyle")
        style_name = (style.get(f"{_W}val") if style is not None else "") or ""
        level = re.search(r"(?i)heading\s*([1-4])", style_name) or re.search(r"(?i)^title$", style_name)
        if level is not None:
            depth = int(level.group(1)) if level.groups() else 1
            lines.append(f"{'#' * depth} {text}")
        else:
            lines.append(text)
    return "\n".join(lines)


def file_text(path: Path, data: bytes) -> str:
    if path.suffix.lower() == ".docx":
        return _docx_markdown(data)
    return data.decode("utf-8", errors="replace")


def chunk_markdown(text: str, doc_title: str) -> list[tuple[str, str]]:
    """Split markdown into (title, body) sections at headings, capped at MAX_CHUNK_CHARS."""
    sections: list[tuple[str, list[str]]] = []
    trail: list[str] = []
    current_title = doc_title
    current: list[str] = []
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        match = None if in_code else _HEADING.match(line)
        if match:
            if any(part.strip() for part in current):
                sections.append((current_title, current))
            depth = len(match.group(1))
            heading = match.group(2).strip()
            trail = [*trail[: depth - 1], heading]
            current_title = " › ".join([doc_title, *trail]) if trail[0] != doc_title else " › ".join(trail)
            current = []
        else:
            current.append(line)
    if any(part.strip() for part in current):
        sections.append((current_title, current))

    chunks: list[tuple[str, str]] = []
    for title, lines in sections:
        body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        paragraphs = body.split("\n\n")
        piece = ""
        for para in paragraphs:
            if piece and len(piece) + len(para) + 2 > MAX_CHUNK_CHARS:
                chunks.append((title[:300], piece))
                piece = ""
            piece = f"{piece}\n\n{para}" if piece else para
            while len(piece) > MAX_CHUNK_CHARS:
                chunks.append((title[:300], piece[:MAX_CHUNK_CHARS]))
                piece = piece[MAX_CHUNK_CHARS:]
        if piece.strip():
            chunks.append((title[:300], piece))
    return chunks


def _doc_title(path: Path, text: str) -> str:
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match and len(match.group(1)) == 1:
            return match.group(2).strip()
    return path.stem.replace("_", " ").replace("-", " ").strip()


SystemSourceProvider = Callable[[Session], list[tuple[str, str]]]
_system_provider: SystemSourceProvider | None = None


def configure_system_sources(provider: SystemSourceProvider | None) -> None:
    """Register live system facts (screens, API, settings…) synced alongside the help files."""
    global _system_provider
    _system_provider = provider


def sync_help_library(session: Session, *, doc_paths: str, exclude: str) -> dict[str, Any]:
    """Bring ai_help_chunks in line with the help files and live system sources. Caller commits."""
    stored = dict(
        session.execute(
            select(AiHelpChunkRow.source_path, func.max(AiHelpChunkRow.source_sha)).group_by(
                AiHelpChunkRow.source_path
            )
        ).all()
    )
    seen: set[str] = set()
    counts = {"added": 0, "updated": 0, "unchanged": 0, "failed": 0, "chunks_written": 0}
    now = datetime.now(UTC)

    def store(label: str, sha: str, text: str, title: str) -> None:
        chunks = chunk_markdown(text, title)
        session.execute(delete(AiHelpChunkRow).where(AiHelpChunkRow.source_path == label))
        for index, (chunk_title, body) in enumerate(chunks):
            session.add(
                AiHelpChunkRow(
                    source_path=label,
                    source_sha=sha,
                    chunk_index=index,
                    title=chunk_title,
                    body=body,
                    updated_at=now,
                )
            )
        counts["chunks_written"] += len(chunks)
        counts["updated" if label in stored else "added"] += 1

    for label, path in discover_help_files(doc_paths, exclude):
        seen.add(label)
        try:
            data = path.read_bytes()
        except OSError:
            counts["failed"] += 1
            continue
        sha = hashlib.sha256(data).hexdigest()
        if stored.get(label) == sha:
            counts["unchanged"] += 1
            continue
        try:
            text = file_text(path, data)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
            LOGGER.warning("help_doc_unreadable", extra={"source": label})
            counts["failed"] += 1
            continue
        store(label, sha, text, _doc_title(path, text))

    system_sources: list[tuple[str, str]] = []
    if _system_provider is not None:
        try:
            system_sources = _system_provider(session)
        except Exception:  # noqa: BLE001
            LOGGER.exception("system_knowledge_failed")
            counts["failed"] += 1
    for label, text in system_sources:
        seen.add(label)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if stored.get(label) == sha:
            counts["unchanged"] += 1
            continue
        store(label, sha, text, _doc_title(Path(label), text))

    removed = [label for label in stored if label not in seen]
    if removed:
        session.execute(delete(AiHelpChunkRow).where(AiHelpChunkRow.source_path.in_(removed)))
    session.flush()
    return {
        "files": len(seen) - len(system_sources),
        "system_sources": len(system_sources),
        **counts,
        "removed": len(removed),
    }


def sync_help_library_background(sessions: sessionmaker[Session], *, doc_paths: str, exclude: str) -> None:
    """Startup sync in a daemon thread so a large library never delays the API."""

    def run() -> None:
        try:
            with sessions.begin() as session:
                result = sync_help_library(session, doc_paths=doc_paths, exclude=exclude)
            LOGGER.info("help_library_synced", extra=result)
        except Exception:  # noqa: BLE001
            LOGGER.exception("help_library_sync_failed")

    threading.Thread(target=run, name="help-library-sync", daemon=True).start()


def help_source_kind(source: str) -> str:
    if source.startswith("system/screens/"):
        return "screen"
    if source.startswith("system/api/"):
        return "api"
    if source.startswith("system/"):
        return "system"
    return "help_guide" if "/help/" in f"/{source}" else "help_doc"


def help_docs(session: Session | None) -> list[dict[str, str]]:
    """All help chunks as knowledge-brain docs, cached until the table changes."""
    if session is None:
        return []
    try:
        count, newest = session.execute(
            select(func.count(), func.max(AiHelpChunkRow.updated_at)).select_from(AiHelpChunkRow)
        ).one()
    except Exception:  # noqa: BLE001
        return []
    key = (int(count or 0), str(newest))
    with _cache_lock:
        if _cache["key"] == key:
            return _cache["docs"]
    rows = session.execute(
        select(
            AiHelpChunkRow.source_path,
            AiHelpChunkRow.chunk_index,
            AiHelpChunkRow.title,
            AiHelpChunkRow.body,
        ).order_by(AiHelpChunkRow.source_path, AiHelpChunkRow.chunk_index)
    ).all()
    docs = [
        {
            "id": f"help:{source}#{index}",
            "source": help_source_kind(source),
            "title": title,
            "text": f"{title}. {body}",
            "route": source[len("system/screens") :] if source.startswith("system/screens/") else "",
        }
        for source, index, title, body in rows
    ]
    with _cache_lock:
        _cache["key"] = key
        _cache["docs"] = docs
    return docs


def help_stats(session: Session | None) -> dict[str, Any]:
    if session is None:
        return {"documents": 0, "chunks": 0, "last_synced_at": None}
    try:
        documents, chunks, newest = session.execute(
            select(
                func.count(func.distinct(AiHelpChunkRow.source_path)),
                func.count(),
                func.max(AiHelpChunkRow.updated_at),
            ).select_from(AiHelpChunkRow)
        ).one()
    except Exception:  # noqa: BLE001
        return {"documents": 0, "chunks": 0, "last_synced_at": None}
    return {
        "documents": int(documents or 0),
        "chunks": int(chunks or 0),
        "last_synced_at": newest.isoformat() if newest else None,
    }


def help_guide_sections(session: Session) -> list[dict[str, Any]]:
    """User-guide sections (files under a help/ folder) in reading order."""
    rows = session.execute(
        select(AiHelpChunkRow.source_path, AiHelpChunkRow.chunk_index, AiHelpChunkRow.title, AiHelpChunkRow.body)
        .where(AiHelpChunkRow.source_path.like("%/help/%"))
        .order_by(AiHelpChunkRow.source_path, AiHelpChunkRow.chunk_index)
    ).all()
    return [
        {"id": f"{source}#{index}", "title": title, "body": body}
        for source, index, title, body in rows
    ]


def help_sources(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            AiHelpChunkRow.source_path,
            func.count(),
            func.max(AiHelpChunkRow.updated_at),
        )
        .group_by(AiHelpChunkRow.source_path)
        .order_by(AiHelpChunkRow.source_path)
    ).all()
    return [
        {"source": source, "chunks": int(n), "synced_at": newest.isoformat() if newest else None}
        for source, n, newest in rows
    ]
