"""Ask the help assistant real user questions and print answer, sources and timing.

Read-only: every answer/gap row it would store is rolled back.
Usage: python scripts/ai_benchmark.py [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from airfare_management.ai_agent.grounded import answer_help_question
from airfare_management.config import get_settings

QUESTIONS = [
    "what is late come rule",
    "why manager not get whatsapp late message",
    "how to add whatsapp number for reporting manager",
    "what time whatsapp late report send",
    "how i assign shift to employee",
    "what is route shift (R)",
    "how overtime calculate",
    "how to delete all shift assignments",
    "how employee airfare entitlement calculate",
    "how to give loan to employee and EMI",
    "how to approve ESS ticket request",
    "how to take backup",
    "employee not showing in time tracking attendance",
    "how many employees we have",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    parser.add_argument("--only", type=int, default=0, help="ask only the first N questions")
    args = parser.parse_args()
    engine = create_engine(get_settings().database_url)
    results = []
    questions = QUESTIONS[: args.only] if args.only else QUESTIONS
    for q in questions:
        with Session(engine) as session:
            t0 = time.perf_counter()
            try:
                r = answer_help_question(session, q, actor="benchmark", actor_id=None)
            except Exception as exc:  # noqa: BLE001
                r = {"answer": f"ERROR {exc}", "coverage": 0, "sources": [], "provider": None}
            secs = time.perf_counter() - t0
            session.rollback()
        row = {
            "q": q,
            "secs": round(secs, 1),
            "coverage": r.get("coverage"),
            "provider": r.get("provider"),
            "web": r.get("searched_web"),
            "sources": [s["title"][:60] for s in r.get("sources") or []][:3],
            "answer": str(r.get("answer") or ""),
            "route": r.get("route"),
        }
        results.append(row)
        print("=" * 90)
        print(f"Q: {q}   [{row['secs']}s cov={row['coverage']} {row['provider']} web={row['web']} route={row['route']}]")
        print("   sources:", row["sources"])
        print("   " + row["answer"][:700].replace("\n", "\n   "))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
