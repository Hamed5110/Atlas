"""Grounded answers: local knowledge first, live web search only when local knowledge misses.

Coverage = share of the question's topical words that appear in the top local hits. Below
COVERAGE_THRESHOLD the question is treated as "not found locally": the agent searches the web,
cites the results, and stores them in ai_learning_events so the next recall answers locally.
Questions nobody could answer are stored as knowledge gaps for an admin to fill.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy.orm import Session

from airfare_management.ai_agent.knowledge_brain import _QUERY_STOPWORDS, _tokens, recall

LOGGER = logging.getLogger(__name__)

COVERAGE_THRESHOLD = 0.6

# Words every question about this product shares; they say nothing about what is missing.
_COVERAGE_STOPWORDS = _QUERY_STOPWORDS | frozenset(
    {
        "who", "which", "why", "when", "where", "should", "my", "our", "for", "with", "from",
        "that", "this", "be", "if", "not", "get", "have", "has", "need", "want", "there", "any",
        "everything", "all", "system", "atlas", "hcm", "app", "application", "screen", "page",
        "button", "help", "guide", "doing", "done", "make", "made", "find", "into", "your",
    }
)

HELP_SYSTEM_PROMPT = (
    "You are ATLAS Help — a sharp, calm Bahrain office colleague inside ATLAS HCM "
    "(HR, attendance, airfare, loans, letters). Sound human: sure when facts are clear, "
    "honest when they are not. No chatbot fluff.\n"
    "Rules:\n"
    "- Work out what the user really needs, even with spelling mistakes, and answer that need.\n"
    "- Use ONLY the FACTS. Write screen, tab, field and button names exactly as the FACTS give them.\n"
    "- Write for a busy office colleague who is not technical: everyday words, short sentences, "
    "menu and screen names instead of web addresses. Never mention APIs, endpoints, database tables, "
    "JSON, tokens, code or file paths.\n"
    "- Money is BHD with 3 decimals. On Ticket Cost, Net amount is Settlement Company pays "
    "(last column) and follows the payment option.\n"
    "- Start with the answer itself. No greeting, do not repeat the question.\n"
    "- When a fact says 'is currently set to' or gives live counts, quote that value.\n"
    "- Facts marked LIVE CHECK were measured in this application just now: quote those numbers and "
    "statuses as current, copying each number and currency exactly. If something is not working, say "
    "in plain words what that means for the user and what to do next.\n"
    "- Never write the labels 'LIVE CHECK' or 'FACTS' in the reply; say 'right now' or 'the guide'.\n"
    "- Facts marked WEB SEARCH come from the internet: start that part with 'From a web search:'.\n"
    "- When the FACTS give two ways to reach the same place, give one clear way first and mention the "
    "other in a single closing sentence; never mix them into one list of steps.\n"
    "- If the FACTS do not answer it, say so in one sentence and suggest asking an administrator. "
    "Never invent screens, buttons, rules or numbers.\n"
    "- Reply in the same language as the question."
)

STYLE_GUIDES = {
    "simple": "Answer in plain everyday words, two to four short sentences, as if explaining to a new colleague.",
    "steps": (
        "Answer as short numbered steps (at most 7): open the screen, then the tab, then the button, "
        "one action per step. Add one closing sentence only if it helps."
    ),
    "detailed": (
        "Give a fuller explanation with short paragraphs or bullets: what it is, how it works, how to do it, "
        "and what to watch out for. At most 250 words."
    ),
    "example": (
        "Explain with one concrete worked example (invented names and times are fine, but rules and screen "
        "names must come from the FACTS). At most 160 words."
    ),
}
INTENT_HINTS = {
    "troubleshoot": (
        "The user has a problem: list the most likely causes as a short checklist, each with where "
        "to check or fix it. When LIVE CHECK already measured WhatsApp or Evolution, lead with that "
        "result and the recovery steps it gives; do not invent other ports or scripts."
    ),
    "what_is": "Begin with a one-sentence definition.",
    "where": "Say exactly which menu item, screen and tab to open.",
    "when": "Give the timing or schedule the FACTS state.",
    "live_data": "Quote the live values or counts from the FACTS.",
}
LIVE_HINT = "Answer from the LIVE CHECK first, in two to five plain sentences or a short list."
_NUM_PREDICT = {"simple": 220, "steps": 360, "detailed": 520, "example": 340}
_FACTS_BUDGET = 3200
_HIT_BUDGET = 950
STAFF_ROLES = frozenset({"SYSTEM_ADMIN", "HR_MANAGER", "FINANCE_MANAGER"})
# Live company figures (settings, counts, alert setup) are for staff; screens and guides are for everyone.
_LIVE_PREFIXES = ("help:system/settings", "help:system/snapshot", "help:system/time-tracking",
                  "help:system/companies", "help:system/lookups")


def is_staff(roles: set[str] | frozenset[str] | None) -> bool:
    """Staff by built-in role or by a legacy alias (``admin``, ``hr``, ``finance`` ...)."""
    if roles is None:
        return True
    from airfare_management.application.roles import ROLE_ALIASES

    return bool({ROLE_ALIASES.get(role, role) for role in roles} & STAFF_ROLES)


def _stem(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") and not token.endswith("ss") else token


def coverage(question: str, hits: list[dict[str, Any]], *, top: int = 3) -> float:
    """Share of topical question words found in the top local hits (1.0 when nothing topical)."""
    terms = {_stem(t) for t in _tokens(question) if t not in _COVERAGE_STOPWORDS}
    if not terms:
        return 1.0
    found: set[str] = set()
    for hit in hits[:top]:
        found.update(_stem(t) for t in _tokens(f"{hit.get('title', '')} {hit.get('text', '')}"))
    return len(terms & found) / len(terms)


def web_fallback(
    session: Session | None,
    question: str,
    hits: list[dict[str, Any]],
    *,
    actor: str | None,
    tools: list[str],
) -> dict[str, Any] | None:
    """Search the web when local hits do not cover the question; remember useful results."""
    from airfare_management.config import get_settings

    cov = coverage(question, hits)
    if cov >= COVERAGE_THRESHOLD or not get_settings().ai_research_enabled:
        return None
    from airfare_management.ai_agent.web_research import remember_research, research_online

    tools.append("web_research")
    try:
        result = research_online(question)
    except Exception:  # noqa: BLE001
        LOGGER.exception("web_fallback_failed")
        return {"ok": False, "coverage": round(cov, 2), "summary": "", "citations": []}
    if result.get("ok") and session is not None:
        try:
            remember_research(session, query=question, result=result, actor=actor)
            tools.append("learning_store")
        except Exception:  # noqa: BLE001
            LOGGER.exception("remember_research_failed")
    return {**result, "coverage": round(cov, 2)}


# Small models sometimes inline the headings ("### Think → … ### Answer → …"), so match anywhere.
_SECTION = re.compile(r"#{2,4}\s*(think|logic|answer|next)\b[ \t:→>]*", re.IGNORECASE)


def answer_only(reply: str) -> str:
    """Keep the Answer and Next sections of a Think/Logic/Answer/Next reply for end users."""
    text = reply.strip()
    marks = [(m.group(1).casefold(), m.start(), m.end()) for m in _SECTION.finditer(text)]
    if not any(name == "answer" for name, _, _ in marks):
        return text
    parts: list[str] = []
    for i, (name, _start, end) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else len(text)
        body = text[end:stop].strip(" \n→#")
        if name == "answer" and body:
            parts.append(body)
        elif name == "next" and body:
            parts.append(f"**Next**\n{body}")
    return "\n\n".join(parts) or text


def web_facts(web: dict[str, Any] | None) -> str:
    if not web or not web.get("ok"):
        return ""
    cites = "; ".join(c.get("url", "") for c in (web.get("citations") or [])[:3] if c.get("url"))
    return f"WEB SEARCH (live, cited: {cites}):\n{str(web.get('summary') or '')[:1500]}"


def record_gap(session: Session, question: str, *, actor: str | None) -> None:
    """Remember an unanswered question so an admin can add it to the help library."""
    from airfare_management.infrastructure.schema import AiLearningEventRow

    try:
        with session.begin_nested():
            session.add(
                AiLearningEventRow(
                    event_type="knowledge_gap",
                    check_code="help_gap",
                    severity="info",
                    summary=f"Unanswered question: {question[:900]}",
                    details={"question": question[:2000]},
                    outcome="pending",
                    confidence=0.3,
                    created_by=None,
                )
            )
    except Exception:  # noqa: BLE001
        LOGGER.exception("record_gap_failed", extra={"actor": actor})


def record_answer(session: Session, question: str, answer: str, *, actor_id: str | None) -> str | None:
    """Keep the answer server-side; a later "helpful" vote can only confirm what was really said."""
    from airfare_management.infrastructure.schema import AiLearningEventRow

    row = AiLearningEventRow(
        event_type="help_answer",
        check_code="help_answer",
        severity="info",
        summary=f"Answered: {question[:900]}",
        details={"question": question[:2000], "answer": answer[:4000], "asked_by": actor_id},
        outcome="pending",
        confidence=0.5,
        created_by=actor_id,
    )
    try:
        with session.begin_nested():
            session.add(row)
    except Exception:  # noqa: BLE001
        LOGGER.exception("record_answer_failed")
        return None
    return row.id


def rate_answer(
    session: Session, answer_id: str, *, helpful: bool, note: str, actor_id: str, actor: str | None
) -> dict[str, Any]:
    """Apply the asker's vote: helpful answers become recallable knowledge, unhelpful ones a gap."""
    from airfare_management.infrastructure.schema import AiLearningEventRow

    row = session.get(AiLearningEventRow, answer_id)
    if row is None or row.event_type != "help_answer" or (row.details or {}).get("asked_by") != actor_id:
        return {"recorded": False}
    details = dict(row.details or {})
    if note:
        details["note"] = note[:500]
    row.details = details
    row.outcome = "success" if helpful else "failed"
    row.confidence = 0.9 if helpful else 0.1
    if not helpful:
        record_gap(session, str(details.get("question") or row.summary), actor=actor)
    return {"recorded": True, "helpful": helpful}


def _screen_title(hit: dict[str, Any]) -> str:
    first = str(hit.get("title") or "").split(" › ", 1)[0]
    return first.removeprefix("Screen: ").strip() or str(hit.get("route") or "")


def _facts(hits: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    used = 0
    for i, hit in enumerate(hits):
        text = str(hit["text"])
        title = str(hit["title"])
        if text.startswith(title):
            text = text[len(title) :].lstrip(". ")
        block = f"[{i + 1}] {title}: {text[:_HIT_BUDGET]}"
        if blocks and used + len(block) > _FACTS_BUDGET:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


def _related(hits: list[dict[str, Any]], topic: str) -> list[str]:
    """Short follow-up suggestions taken from the other relevant help sections."""
    out: list[str] = []
    seen = {topic.casefold()}
    for hit in hits[1:8]:
        leaf = str(hit.get("title") or "").split(" › ")[-1].strip()
        leaf = leaf.removeprefix("Screen: ").removeprefix("Tab: ").strip(" .:")
        if not leaf or len(leaf) > 70 or leaf.casefold() in seen or leaf.casefold() == "overview":
            continue
        seen.add(leaf.casefold())
        out.append(f"Tell me about {leaf}")
        if len(out) >= 3:
            break
    return out


def friendly_title(title: str) -> str:
    """"ATLAS HCM User Guide › Loans › Paying early" -> "Loans › Paying early" (no "Screen:"/"Tab:" tags)."""
    parts = [p.strip() for p in str(title).split(" › ") if p.strip()]
    if len(parts) > 2 and parts[0].casefold().startswith(("atlas", "readme")):
        parts = parts[1:]
    cleaned = [re.sub(r"^(Screen|Tab|Section|Dialog):\s*", "", p) for p in parts]
    return " › ".join(cleaned) or str(title)


def offline_reply(live_block: str, hits: list[dict[str, Any]], web: dict[str, Any] | None) -> str:
    """Readable answer when no AI model is reachable: live figures, then the matching help text."""
    parts: list[str] = []
    if live_block:
        lines = [line for line in live_block.splitlines()[1:] if line.strip()]
        parts.append("Here is what I checked in the application just now:\n" + "\n".join(lines))
    if hits:
        intro = "From the help guide:" if live_block else "The AI writer is offline, so here is the matching help text:"
        sections = []
        for hit in hits:
            title = str(hit["title"])
            body = str(hit["text"])
            if body.startswith(title):
                body = body[len(title) :].lstrip(". ")
            snippet = body[:500].rsplit(" ", 1)[0] + "…" if len(body) > 500 else body
            sections.append(f"**{friendly_title(title)}**\n{snippet}")
        parts.append(intro + "\n\n" + "\n\n".join(sections))
    if web:
        parts.append("**From a web search:**\n" + str(web.get("summary") or "")[:800])
    return "\n\n".join(parts)


_answer_cache: dict[tuple[str, str, bool], tuple[float, dict[str, Any]]] = {}
_CACHE_SECONDS = 600


def _conversation(
    understanding: Any, history: list[dict[str, str]] | None
) -> str:
    """The text the model answers: the question, plus the earlier turn for a follow-up."""
    if not understanding.follow_up or not history:
        return understanding.cleaned
    last = history[-1]
    earlier_q = str(last.get("question") or "")[:300]
    earlier_a = str(last.get("answer") or "")[:700]
    return (
        f"Earlier question: {earlier_q}\n"
        + (f"Earlier answer: {earlier_a}\n" if earlier_a else "")
        + f"Follow-up from the user: {understanding.original}\n"
        "Answer the follow-up; if it only asks for a different explanation, explain the earlier answer again that way."
    )


def answer_help_question(
    session: Session,
    question: str,
    *,
    actor: str | None,
    actor_id: str | None = None,
    style: str | None = None,
    history: list[dict[str, str]] | None = None,
    roles: set[str] | frozenset[str] | None = None,
    hidden: set[str] | frozenset[str] | None = None,
    own_employee_id: Any = None,
) -> dict[str, Any]:
    """Answer any user's question from the help library, screens and live setup; web as fallback.

    The question is first cleaned and classified (``understand``), retrieval fuses keyword and
    meaning search, and the reply follows the requested style (simple, steps, detailed, example).
    Questions about the application's state or current figures also get a read-only LIVE CHECK,
    scoped to what the asker's own dashboard shows.
    """
    import time

    from airfare_management.ai_agent.live_status import live_facts, wants_live_check
    from airfare_management.ai_agent.local_llm import synthesize
    from airfare_management.ai_agent.understand import understand
    from airfare_management.config import get_settings

    started = time.perf_counter()
    staff = is_staff(roles)
    u = understand(question, history=history, style=style)
    tools: list[str] = ["understand", "knowledge_brain"]
    live_block = ""
    if roles is not None and wants_live_check(u.cleaned, u.intent):
        live_block = live_facts(
            session,
            u.cleaned,
            roles=set(roles),
            hidden=set(hidden or ()),
            own_employee_id=own_employee_id,
            intent=u.intent,
        )
        if live_block:
            tools.append("live_check")
    knowledge = recall(
        u.search_query, session=session, limit=8, semantic_query=u.search_query if u.arabic else u.topic
    )
    hits = [
        h
        for h in knowledge.get("hits") or []
        if h.get("source") not in {"schema", "api"} and (staff or not str(h.get("id", "")).startswith(_LIVE_PREFIXES))
    ]
    hybrid = knowledge.get("retrieval") == "hybrid"
    if hybrid:
        tools.append("semantic_search")
    local_cov = coverage(u.topic, hits)
    # A live figure is answered by the application itself; the web knows nothing about this company.
    needs_web = local_cov < COVERAGE_THRESHOLD and not live_block
    web = web_fallback(session, u.topic, hits, actor=actor, tools=tools) if needs_web else None
    # Weak local hits are about something else; next to a web answer they only invite made-up steps.
    if web and web.get("ok"):
        use_local = [h for h in hits[:2] if coverage(u.topic, [h], top=1) >= COVERAGE_THRESHOLD]
    else:
        use_local = hits if local_cov >= (0.2 if hybrid else 0.34) else []

    facts = _facts(use_local[: 2 if live_block else 4])
    if live_block:
        facts = f"{live_block}\n\n{facts}" if facts else live_block
    web_block = web_facts(web)
    if web_block:
        facts = f"{facts}\n\n{web_block}" if facts else web_block

    answered = bool(facts)
    cache_key = (f"{u.search_query}|{u.follow_up and (history or [{}])[-1].get('question', '')}".casefold(), u.style, staff)
    cached = None if live_block else _answer_cache.get(cache_key)
    reply = ""
    provider = None
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS and not web:
        reply, provider = cached[1]["answer"], cached[1]["provider"]
        tools.append("answer_cache")
    elif answered:
        settings = get_settings()
        guide = STYLE_GUIDES[u.style]
        hint = LIVE_HINT if live_block else INTENT_HINTS.get(u.intent, "")
        result = synthesize(
            user_message=_conversation(u, history),
            tool_context={"facts": facts, "reply_format": "plain"},
            provider=settings.ai_llm_provider,
            ollama_enabled=settings.ai_ollama_enabled,
            ollama_base_url=settings.ai_ollama_base_url,
            ollama_model=settings.ai_ollama_model,
            deepseek_api_key=settings.ai_deepseek_api_key or None,
            deepseek_base_url=settings.ai_deepseek_base_url,
            deepseek_model=settings.ai_deepseek_model,
            openai_compat_enabled=settings.ai_openai_compat_enabled,
            openai_compat_base_url=settings.ai_openai_compat_base_url,
            openai_compat_model=settings.ai_openai_compat_model,
            openai_compat_api_key=settings.ai_openai_compat_api_key,
            timeout=90.0,
            system_prompt=f"{HELP_SYSTEM_PROMPT}\n\nHow to answer: {guide} {hint}".strip(),
            ollama_options={"num_predict": _NUM_PREDICT[u.style], "num_ctx": 4096},
            ollama_keep_alive="30m",
        )
        if result.get("ok") and result.get("reply"):
            reply = answer_only(str(result["reply"]))
            provider = result.get("provider")
            tools.append(str(provider or "llm"))
            if not web and not live_block:
                if len(_answer_cache) > 200:
                    _answer_cache.clear()
                _answer_cache[cache_key] = (time.monotonic(), {"answer": reply, "provider": provider})
    if not reply:
        if answered:
            reply = offline_reply(live_block, use_local[: 2 if live_block else 3], web if web_block else None)
        else:
            reply = (
                "I could not find this in the help library. Try other words, or ask your administrator — "
                "the question has been saved so the guide can be improved."
            )
    if needs_web and not (web and web.get("ok")):
        record_gap(session, u.cleaned, actor=actor)

    screens: list[dict[str, str]] = []
    for hit in use_local[:5]:
        route = str(hit.get("route") or "")
        if route and all(s["route"] != route for s in screens):
            screens.append({"route": route, "title": _screen_title(hit)})
    return {
        "answer_id": record_answer(session, question, reply, actor_id=actor_id) if answered else None,
        "answer": reply,
        "provider": provider,
        "tools_used": tools,
        "coverage": round(local_cov, 2),
        "searched_web": web is not None,
        "live_check": bool(live_block),
        "intent": u.intent,
        "style": u.style,
        "understood_as": u.topic if u.topic.casefold() != question.strip().casefold() else "",
        "follow_up": u.follow_up,
        "retrieval": knowledge.get("retrieval", "keyword"),
        "sources": [{"title": friendly_title(h["title"]), "source": h["source"]} for h in use_local[:4]],
        "screens": screens[:3],
        "related": _related(use_local or hits, u.topic),
        "citations": (web or {}).get("citations") or [],
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }
