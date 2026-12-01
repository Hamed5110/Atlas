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
    "config.py",
    [
        (
            '    ai_ollama_model: str = "qwen2.5:3b-instruct"\n',
            '    ai_ollama_model: str = "qwen2.5:3b-instruct"\n'
            "    # Help assistant meaning search (Ollama embeddings); falls back to keywords when off/offline\n"
            "    ai_semantic_enabled: bool = True\n"
            '    ai_embed_model: str = "nomic-embed-text"\n',
        ),
        (
            'r"redesign|^architecture|locked_decisions|cleanup|bulk_delete|adoption)"',
            'r"redesign|^architecture|locked_decisions|cleanup|bulk_delete|adoption|wa_pdf_alert)"',
        ),
    ],
)

patch(
    "api/main.py",
    [
        (
            'class HelpQuestion(ApiModel):\n    """Help-assistant question from any signed-in user."""\n\n'
            "    question: str = Field(min_length=3, max_length=500)\n",
            "class HelpTurn(ApiModel):\n"
            '    """One earlier question/answer of the same help conversation (for follow-ups)."""\n\n'
            "    question: str = Field(min_length=1, max_length=500)\n"
            '    answer: str = Field(default="", max_length=2000)\n\n\n'
            'class HelpQuestion(ApiModel):\n    """Help-assistant question from any signed-in user."""\n\n'
            "    question: str = Field(min_length=2, max_length=500)\n"
            '    style: Literal["simple", "steps", "detailed", "example"] | None = None\n'
            "    history: list[HelpTurn] = Field(default_factory=list, max_length=3)\n",
        ),
        (
            "        return answer_help_question(\n"
            '            session, payload.question.strip(), actor=getattr(claims, "username", None), actor_id=user\n'
            "        )\n",
            "        return answer_help_question(\n"
            "            session,\n"
            "            payload.question.strip(),\n"
            '            actor=getattr(claims, "username", None),\n'
            "            actor_id=user,\n"
            "            style=payload.style,\n"
            "            history=[turn.model_dump() for turn in payload.history],\n"
            "            roles=set(claims.roles),\n"
            "        )\n",
        ),
        (
            "            sync_help_library_background(\n"
            "                sessions, doc_paths=config.ai_help_doc_paths, exclude=config.ai_help_exclude\n"
            "            )\n",
            "            sync_help_library_background(\n"
            "                sessions, doc_paths=config.ai_help_doc_paths, exclude=config.ai_help_exclude\n"
            "            )\n"
            "            if config.ai_semantic_enabled and config.ai_ollama_enabled:\n"
            "                from airfare_management.ai_agent.help_ai_runtime import start_help_ai\n\n"
            "                start_help_ai(\n"
            "                    sessions,\n"
            "                    base_url=config.ai_ollama_base_url,\n"
            "                    chat_model=config.ai_ollama_model,\n"
            "                    embed_model=config.ai_embed_model,\n"
            '                    cache_dir=Path(config.attachment_root) / "ai-index",\n'
            "                )\n",
        ),
    ],
)
