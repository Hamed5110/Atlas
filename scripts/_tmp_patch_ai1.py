from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "airfare_management"


def patch(rel: str, edits: list[tuple[str, str]]) -> None:
    path = ROOT / rel
    src = path.read_text(encoding="utf-8")
    for old, new in edits:
        if new in src:
            print(f"{rel}: already applied: {new[:50]!r}")
            continue
        assert src.count(old) == 1, f"{rel}: anchor count {src.count(old)} for {old[:60]!r}"
        src = src.replace(old, new)
    path.write_text(src, encoding="utf-8")
    print(f"{rel}: ok")


patch(
    "ai_agent/knowledge_brain.py",
    [
        (
            '_LIVE_BOOST = {"help_guide": 1.25, "system": 2.0}\n',
            '_LIVE_BOOST = {"help_guide": 1.25, "system": 2.0, "screen": 1.1, "api": 0.4, "schema": 0.5}\n'
            "# Reciprocal Rank Fusion constant (Cormack et al. 2009): fuses by rank, so keyword and\n"
            "# embedding scores need no calibration against each other.\n"
            "_RRF_K = 60\n",
        ),
        (
            "    text: str\n    score: float\n\n    def as_dict(self) -> dict[str, Any]:\n"
            '        return {\n            "id": self.id,\n',
            '    text: str\n    score: float\n    route: str = ""\n\n    def as_dict(self) -> dict[str, Any]:\n'
            '        return {\n            "id": self.id,\n            "route": self.route,\n',
        ),
        (
            '                    score=score * boost.get(doc["source"], 1.0),\n                )\n',
            '                    score=score * boost.get(doc["source"], 1.0),\n'
            '                    route=doc.get("route", ""),\n                )\n',
        ),
        (
            "def recall(\n    query: str,\n    *,\n    session: Session | None = None,\n    limit: int = 8,\n"
            ") -> dict[str, Any]:\n"
            '    """Retrieve local knowledge for a query (product + schema + help library + learning memory)."""\n'
            "    from airfare_management.application.help_knowledge import help_docs\n\n"
            "    docs = list(_STATIC_DOCS) + _with_tokens(help_docs(session)) + _learning_docs(session)\n"
            '    topical = " ".join(t for t in _tokens(query) if t not in _QUERY_STOPWORDS)\n'
            "    hits: list[KnowledgeHit] = []\n"
            "    seen: set[tuple[str, str]] = set()\n"
            "    boost = _LIVE_BOOST if _LIVE_VALUE.search(query) else _SOURCE_BOOST\n"
            "    for hit in _bm25_rank(topical or query, docs, boost=boost):\n",
            "def _semantic_rank(query: str, docs: list[dict[str, Any]]) -> list[KnowledgeHit]:\n"
            "    from airfare_management.ai_agent.semantic_index import get_index\n\n"
            "    index = get_index()\n"
            "    if index is None:\n"
            "        return []\n"
            "    try:\n"
            "        found = index.search(query, docs)\n"
            "    except Exception:  # noqa: BLE001\n"
            "        return []\n"
            "    return [\n"
            "        KnowledgeHit(\n"
            '            id=doc["id"],\n'
            '            source=doc["source"],\n'
            '            title=doc["title"],\n'
            '            text=doc["text"][: _HIT_CHARS.get(doc["source"], 600)],\n'
            "            score=score,\n"
            '            route=doc.get("route", ""),\n'
            "        )\n"
            "        for doc, score in found\n"
            "    ]\n\n\n"
            "def _fuse(rankings: list[list[KnowledgeHit]], boost: dict[str, float]) -> list[KnowledgeHit]:\n"
            '    """Reciprocal Rank Fusion of several rankings, then the source boost."""\n'
            "    scores: dict[str, float] = {}\n"
            "    by_id: dict[str, KnowledgeHit] = {}\n"
            "    for ranking in rankings:\n"
            "        for rank, hit in enumerate(ranking):\n"
            "            scores[hit.id] = scores.get(hit.id, 0.0) + 1.0 / (_RRF_K + rank + 1)\n"
            "            by_id.setdefault(hit.id, hit)\n"
            "    fused = [\n"
            "        KnowledgeHit(\n"
            "            id=hit.id,\n"
            "            source=hit.source,\n"
            "            title=hit.title,\n"
            "            text=hit.text,\n"
            "            score=scores[doc_id] * 100 * boost.get(hit.source, 1.0),\n"
            "            route=hit.route,\n"
            "        )\n"
            "        for doc_id, hit in by_id.items()\n"
            "    ]\n"
            "    fused.sort(key=lambda h: h.score, reverse=True)\n"
            "    return fused\n\n\n"
            "def recall(\n    query: str,\n    *,\n    session: Session | None = None,\n    limit: int = 8,\n"
            "    semantic_query: str | None = None,\n"
            ") -> dict[str, Any]:\n"
            '    """Retrieve local knowledge: keyword (BM25) and meaning (embedding) rankings fused by rank."""\n'
            "    from airfare_management.application.help_knowledge import help_docs\n\n"
            "    docs = list(_STATIC_DOCS) + _with_tokens(help_docs(session)) + _learning_docs(session)\n"
            '    topical = " ".join(t for t in _tokens(query) if t not in _QUERY_STOPWORDS)\n'
            "    hits: list[KnowledgeHit] = []\n"
            "    seen: set[tuple[str, str]] = set()\n"
            "    boost = _LIVE_BOOST if _LIVE_VALUE.search(query) else _SOURCE_BOOST\n"
            "    keyword = _bm25_rank(topical or query, docs, boost=boost)[:40]\n"
            "    meaning = _semantic_rank(semantic_query or query, docs)\n"
            "    ranked = _fuse([keyword, meaning], boost) if meaning else keyword\n"
            "    for hit in ranked:\n",
        ),
        (
            '        "corpus_size": len(docs),\n',
            '        "corpus_size": len(docs),\n        "retrieval": "hybrid" if meaning else "keyword",\n',
        ),
    ],
)

patch(
    "application/help_knowledge.py",
    [
        (
            "def help_docs(session: Session | None) -> list[dict[str, str]]:\n",
            "def help_source_kind(source: str) -> str:\n"
            '    if source.startswith("system/screens/"):\n'
            '        return "screen"\n'
            '    if source.startswith("system/api/"):\n'
            '        return "api"\n'
            '    if source.startswith("system/"):\n'
            '        return "system"\n'
            '    return "help_guide" if "/help/" in f"/{source}" else "help_doc"\n\n\n'
            "def help_docs(session: Session | None) -> list[dict[str, str]]:\n",
        ),
        (
            '            "source": (\n'
            '                "system"\n'
            '                if source.startswith("system/")\n'
            '                else "help_guide" if "/help/" in f"/{source}" else "help_doc"\n'
            "            ),\n"
            '            "title": title,\n'
            '            "text": f"{title}. {body}",\n',
            '            "source": help_source_kind(source),\n'
            '            "title": title,\n'
            '            "text": f"{title}. {body}",\n'
            '            "route": source[len("system/screens") :] if source.startswith("system/screens/") else "",\n',
        ),
    ],
)

patch(
    "ai_agent/local_llm.py",
    [
        (
            '    model: str = "llama3.2",\n    timeout: float = 45.0,\n    system_prompt: str | None = None,\n'
            ") -> dict[str, Any]:\n"
            '    """Ask local Ollama to reason over tool results and support the operator."""\n',
            '    model: str = "llama3.2",\n    timeout: float = 45.0,\n    system_prompt: str | None = None,\n'
            "    options: dict[str, Any] | None = None,\n"
            '    keep_alive: str = "10m",\n'
            ") -> dict[str, Any]:\n"
            '    """Ask local Ollama to reason over tool results and support the operator."""\n',
        ),
        (
            '        "keep_alive": "10m",\n        "options": {\n            "temperature": 0.2,\n'
            '            "num_predict": 700,\n        },\n',
            '        "keep_alive": keep_alive,\n        "options": {\n            "temperature": 0.2,\n'
            '            "num_predict": 700,\n            **(options or {}),\n        },\n',
        ),
        (
            "    timeout: float = 60.0,\n    system_prompt: str | None = None,\n) -> dict[str, Any]:\n"
            '    """Route synthesis: TRUE MODE guard',
            "    timeout: float = 60.0,\n    system_prompt: str | None = None,\n"
            "    ollama_options: dict[str, Any] | None = None,\n"
            '    ollama_keep_alive: str = "10m",\n'
            ") -> dict[str, Any]:\n"
            '    """Route synthesis: TRUE MODE guard',
        ),
        (
            "            model=ollama_model,\n            timeout=timeout,\n            system_prompt=system_prompt,\n"
            "        )\n    if chosen == \"openai_compat\":",
            "            model=ollama_model,\n            timeout=timeout,\n            system_prompt=system_prompt,\n"
            "            options=ollama_options,\n            keep_alive=ollama_keep_alive,\n"
            "        )\n    if chosen == \"openai_compat\":",
        ),
    ],
)
