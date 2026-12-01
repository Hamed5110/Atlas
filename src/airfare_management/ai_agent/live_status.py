"""Live checks for the help assistant: is the application healthy, and today's numbers.

Everything here is read-only and reuses the dashboard's own role-scoped functions
(``compute_insights`` and ``work_inbox``), so the assistant can never quote a figure the asker's
dashboard would hide. Facts are written as plain sentences under a ``LIVE CHECK`` heading.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Set
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

LOGGER = logging.getLogger(__name__)

_SUBJECT = r"(app|application|system|server|database|db|atlas|ai|assistant|local\s+ai|ollama)"
# "ticket status" or "drop down" are not health questions, so a subject is always required.
_STATUS_WORDS = re.compile(
    rf"\b{_SUBJECT}\s+(status|health\w*)\b|\bhealth\s*check\b|\bup\s+and\s+running\b"
    rf"|\b(is|are|does)\s+(the\s+)?{_SUBJECT}\b[^?]*"
    r"\b(work\w*|run\w*|up|ok|okay|fine|connected|ready|alive|online|offline|down)\b"
    rf"|\b{_SUBJECT}\s+(is\s+)?(not\s+)?(working|running|down|slow|offline|online)\b"
    r"|حالة\s+(النظام|التطبيق|البرنامج)|(النظام|التطبيق|البرنامج)\s+(لا\s+)?يعمل"
    r"|هل\s+(النظام|التطبيق)",
    re.IGNORECASE,
)
_NUMBER_WORDS = re.compile(
    r"\b(how\s+many|count|number\s+of|total|right\s+now|currently|today|this\s+(week|month|year)"
    r"|open\s+loans?|outstanding|pending|waiting|overdue|expired|expiring|upcoming"
    r"|needs?\s+(my\s+)?attention|inbox|headcount|active\s+employees?|spend|spent)\b"
    r"|(?:^|\s)كم(?:\s|$)|عدد|اليوم|الآن|معلق|متأخر",
    re.IGNORECASE,
)
# WhatsApp / Evolution: check the gateway even when the intent is "troubleshoot".
_WA_SUBJECT = re.compile(
    r"\bwhats?\s*app\b|\bevolution\b|\bwa\b(?=\s|$)|واتس(?:اب)?|الواتساب",
    re.IGNORECASE,
)
_WA_PROBLEM = re.compile(
    r"\b(not\s+)?(work\w*|reach\w*|send\w*|connect\w*|online|offline|down|timeout|"
    r"timed\s*out|refus\w*|fail\w*|error|queued|status|health|unreachable)\b"
    r"|لا\s+تصل|متوقف|لا\s+يعمل|غير\s+متصل|لماذا",
    re.IGNORECASE,
)


# "How do I approve a pending request?" wants guide steps, not today's figures.
_GUIDE_INTENTS = frozenset({"how_to", "troubleshoot", "where"})


def wants_status(question: str) -> bool:
    """Is the user asking whether the application itself is working?"""
    return bool(_STATUS_WORDS.search(question))


def wants_whatsapp(question: str, intent: str = "") -> bool:
    """Is the user asking whether WhatsApp / Evolution is reachable or sending?"""
    if not _WA_SUBJECT.search(question):
        return False
    if intent == "troubleshoot":
        return True
    return bool(_WA_PROBLEM.search(question))


def wants_numbers(question: str, intent: str = "") -> bool:
    """Is the user asking for current figures (counts, totals, what is waiting)?"""
    return intent == "live_data" or (
        intent not in _GUIDE_INTENTS and bool(_NUMBER_WORDS.search(question))
    )


def wants_live_check(question: str, intent: str = "") -> bool:
    """True when the question asks about the application's state or current figures."""
    return wants_status(question) or wants_whatsapp(question, intent) or wants_numbers(
        question, intent
    )


def _evolution_endpoint(base_url: str) -> tuple[str, str, int]:
    """Return (label, host, port) for Evolution — never credentials."""
    from urllib.parse import urlparse

    parsed = urlparse(base_url if "://" in base_url else f"http://{base_url}")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return f"{host}:{port}", host, port


def _tcp_open(host: str, port: int, timeout: float = 1.0) -> bool:
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _evolution_welcome(base_url: str) -> bool:
    """True when Evolution's unauthenticated welcome page answers (no key required)."""
    import httpx

    try:
        response = httpx.get(base_url.rstrip("/") + "/", timeout=2.0)
    except httpx.HTTPError:
        return False
    body = (response.text or "").casefold()
    return response.status_code < 500 and "evolution" in body


def _evolution_down_advice(host_label: str, *, postgres_up: bool) -> list[str]:
    lines = [
        f"WhatsApp is configured in ATLAS, but Evolution is not reachable at {host_label}. "
        "This is common after a machine restart.",
    ]
    if not postgres_up:
        lines.append(
            "PostgreSQL for WhatsApp is not listening on port 5432. On the ATLAS server, start "
            "the PostgreSQL Windows service first, then use Settings → WhatsApp → Start Evolution "
            "on this server, or run start-evolution.ps1 / restart-service.ps1."
        )
    else:
        lines.append(
            "PostgreSQL is up. On the ATLAS server, use Settings → WhatsApp → Start Evolution on "
            "this server, or run start-evolution.ps1 / restart-service.ps1. If Evolution lives on "
            "another machine, set AIRFARE_EVOLUTION_BASE_URL to that host. Wait until Settings → "
            "WhatsApp shows Connected, then resend."
        )
    lines.append(
        "Recipient numbers can still be changed on the ticket or letter while you wait. "
        "If Evolution answers but the phone is offline, open Settings → WhatsApp and scan the "
        "QR code with the company phone."
    )
    return lines


def evolution_status() -> list[str]:
    """Plain-language WhatsApp gateway check. Never prints keys or connection strings."""
    from airfare_management.config import get_settings
    from airfare_management.whatsapp.client import EvolutionClient, EvolutionError

    settings = get_settings()
    if not settings.evolution_enabled:
        return [
            "WhatsApp (Evolution) is switched off in the configuration, so ATLAS will not send "
            "messages until an administrator turns it on."
        ]
    if not settings.evolution_api_key:
        return [
            "WhatsApp is marked on, but the Evolution key is not set. Ask an administrator to "
            "finish WhatsApp setup in Settings."
        ]
    label, host, port = _evolution_endpoint(settings.evolution_base_url)
    postgres_up = _tcp_open("127.0.0.1", 5432)
    if not _tcp_open(host, port):
        return _evolution_down_advice(label, postgres_up=postgres_up)
    if not _evolution_welcome(settings.evolution_base_url):
        return _evolution_down_advice(label, postgres_up=postgres_up)
    try:
        client = EvolutionClient(
            settings.evolution_base_url, settings.evolution_api_key, timeout=2.0
        )
        client.fetch_instances()
    except EvolutionError as exc:
        detail = str(exc).casefold()
        status = getattr(exc, "status_code", None)
        if status == 401 or "401" in detail or "unauthorized" in detail:
            return [
                f"WhatsApp Evolution is running at {label}, but ATLAS's key does not match. "
                "Ask an administrator to align the Evolution authentication key with ATLAS "
                "(never paste keys into chat)."
            ]
        refused = "10061" in detail or "refused" in detail
        timed_out = "timeout" in detail or "timed out" in detail
        if refused or timed_out:
            return _evolution_down_advice(label, postgres_up=postgres_up)
        return [
            f"WhatsApp Evolution answered at {label}, but listing instances failed. "
            "Open Settings → WhatsApp: if the phone is offline, scan the QR code; if the panel "
            "still says Evolution offline, run start-evolution.ps1 -ForceRestart on the server."
        ]
    except Exception:  # noqa: BLE001
        LOGGER.exception("live_status_evolution_check_failed")
        return [
            f"WhatsApp is configured, but Evolution could not be checked at {label}. "
            "Ask IT to run start-evolution.ps1 on the ATLAS server and confirm Settings → "
            "WhatsApp shows Connected."
        ]
    return [
        f"WhatsApp Evolution is answering at {label}. If a message still fails, open Settings → "
        "WhatsApp and confirm the company phone shows Connected, then resend. A stale Connected "
        "badge is fixed with start-evolution.ps1 -ForceRestart on the server."
    ]


def app_status(session: Session) -> list[str]:
    """Plain-language health lines: database, local AI model, help library, meaning search."""
    from airfare_management.ai_agent.local_llm import ollama_available
    from airfare_management.ai_agent.semantic_index import get_index
    from airfare_management.application.help_knowledge import help_stats
    from airfare_management.config import get_settings

    settings = get_settings()
    lines = ["The ATLAS application server is running (it answered this question)."]
    try:
        with session.begin_nested():
            session.execute(text("SELECT 1"))
        lines.append("The database is connected and answering.")
    except Exception:  # noqa: BLE001
        LOGGER.exception("live_status_db_check_failed")
        lines.append("The database is NOT answering, so pages may not load or save. Tell IT.")

    if not settings.ai_ollama_enabled:
        lines.append(
            "The local AI model is switched off in the configuration; "
            "answers show the help text instead."
        )
    elif ollama_available(settings.ai_ollama_base_url, timeout=1.5):
        lines.append(f"The company's local AI model ({settings.ai_ollama_model}) is running.")
    else:
        lines.append(
            "The local AI model is not reachable right now. Everything else works; "
            "the assistant shows the matching help text instead of a written answer."
        )

    stats = help_stats(session)
    synced = str(stats.get("last_synced_at") or "")[:10]
    lines.append(
        f"The help library holds {stats['documents']} documents in {stats['chunks']} sections"
        + (f", last updated {synced}." if synced else ".")
    )
    index = get_index()
    if index is None or not settings.ai_semantic_enabled:
        lines.append("Meaning search is off, so questions are matched by keywords.")
    else:
        info = index.stats()
        if info.get("building"):
            lines.append(
                "Meaning search is still building; keyword search answers in the meantime."
            )
        elif info.get("vectors"):
            lines.append(f"Meaning search is ready ({info['vectors']} sections understood).")
        else:
            lines.append(
                "Meaning search has not been built yet; keyword search answers in the meantime."
            )
    lines.append(
        "Web search for unknown questions is "
        + ("on (only the question text is sent)." if settings.ai_research_enabled else "off.")
    )
    lines += evolution_status()
    return lines


def _money_label(session: Session) -> Callable[[object], str]:
    """'BHD 921.250' when all companies share a currency; a bare 921.250 is misread as 921,250."""
    from sqlalchemy import select

    from airfare_management.infrastructure.schema import CompanyRow

    try:
        with session.begin_nested():
            codes = set(session.scalars(select(CompanyRow.currency).distinct()).all())
    except Exception:  # noqa: BLE001
        codes = set()
    code = next(iter(codes)) if len(codes) == 1 else ""
    return lambda amount: f"{code} {amount}" if code else f"{amount} (company currency)"


def _status_counts(rows: list[dict[str, Any]]) -> str:
    return ", ".join(
        f"{row['count']} {str(row['status'] or 'draft').replace('_', ' ')}" for row in rows
    )


def live_numbers(
    session: Session,
    *,
    roles: Set[str],
    hidden: Set[str],
    own_employee_id: UUID | None,
) -> list[str]:
    """Current figures from this user's own dashboard; hidden sections are left out."""
    from airfare_management.application.dashboard_insights import compute_insights
    from airfare_management.application.work_inbox import work_inbox

    lines: list[str] = []
    try:
        with session.begin_nested():
            insights = compute_insights(session, roles=roles, hidden=hidden)
    except Exception:  # noqa: BLE001
        LOGGER.exception("live_numbers_insights_failed")
        insights = {}
    money = _money_label(session) if insights.get("airfare") or insights.get("loans") else str
    people = insights.get("people")
    if people:
        docs = people.get("documents") or {}
        lines.append(
            f"Employees: {people['active']} active, {people['inactive']} inactive, "
            f"{people['new_joiners']} joined in the last 90 days."
        )
        lines.append(
            f"Passports and visas: {docs.get('expired', 0)} already expired, "
            f"{docs.get('due', 0)} expire within {docs.get('window_days', 60)} days."
        )
    airfare = insights.get("airfare")
    if airfare:
        if airfare.get("by_status"):
            lines.append(f"Air tickets by status: {_status_counts(airfare['by_status'])}.")
        lines.append(
            f"Trips in the next 30 days: {airfare.get('upcoming_count', 0)}. "
            f"Company-paid airfare this year: {money(airfare.get('spend_ytd', '0'))}."
        )
    loans = insights.get("loans")
    if loans:
        lines.append(
            f"Open loans: {loans['open']}, with {money(loans['outstanding'])} still to recover "
            f"({money(loans['recovered'])} already recovered)."
        )
    attendance = insights.get("attendance")
    if attendance:
        latest = attendance["latest"]
        rate = f", attendance rate {latest['rate']}%" if latest.get("rate") is not None else ""
        lines.append(
            f"Attendance on {latest['date']}: {latest['present']} present, {latest['late']} late, "
            f"{latest['absent']} absent, {latest['missing_punch']} missing a punch{rate}."
        )
    ess = insights.get("ess")
    if ess and ess.get("total"):
        lines.append(f"ESS requests: {_status_counts(ess['by_status'])}.")

    try:
        with session.begin_nested():
            work = work_inbox(session, roles=roles, hidden=hidden, own_employee_id=own_employee_id)
    except Exception:  # noqa: BLE001
        LOGGER.exception("live_numbers_work_failed")
        work = None
    if work is not None:
        counts = work.get("counts") or {}
        if work.get("total"):
            more = (
                " (the list shows the most urgent first; there are more)"
                if work.get("truncated")
                else ""
            )
            lines.append(
                f"Needs attention on your dashboard: {work['total']} items — "
                f"{counts.get('danger', 0)} overdue, {counts.get('warning', 0)} due soon{more}."
            )
        else:
            lines.append("Needs attention on your dashboard: nothing is waiting on you.")
    return lines


def live_facts(
    session: Session,
    question: str,
    *,
    roles: Set[str],
    hidden: Set[str],
    own_employee_id: UUID | None,
    intent: str = "",
    now: datetime | None = None,
) -> str:
    """A ``LIVE CHECK`` facts block for the answer, or "" when nothing could be checked."""
    lines: list[str] = []
    wa_only = wants_whatsapp(question, intent) and not wants_status(question)
    if wants_status(question):
        lines += app_status(session)
    elif wa_only:
        lines += evolution_status()
    if wants_numbers(question, intent) or not lines:
        lines += live_numbers(session, roles=roles, hidden=hidden, own_employee_id=own_employee_id)
    if not lines:
        return ""
    stamp = (now or datetime.now()).strftime("%d %b %Y %H:%M")
    return f"LIVE CHECK (measured in this application just now, {stamp}):\n" + "\n".join(
        f"- {line}" for line in lines
    )
