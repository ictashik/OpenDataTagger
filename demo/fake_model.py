#!/usr/bin/env python3
"""The stand-in model server of the demo (demo/README.md).

    uv run --locked python demo/fake_model.py [--port 48802]

It is the fake server of the tests (:mod:`odt.testing.fake_server`) with a
table of answers written for ``demo/data/letters.csv``: one entry per letter,
saying what each of the plan's columns answers for it. A letter the table does
not know gets the first valid answer of the column, which is what the fake
server's own ``honour_schema`` gives. It serves one model, ``tiny:1b``, the
tag the demo's PlanSpec asks for. Stop it with Ctrl-C.

The answers are made up for the demo. Against a real Ollama the cells get the
real model's answers, and nothing else about the demo changes.
"""

from __future__ import annotations

import argparse
import json
import threading
from typing import Any

from odt.testing.fake_server import FakeServer, serve

MODEL = "tiny:1b"
DEFAULT_PORT = 48802

#: What the stand-in answers for each letter, keyed by a phrase of the letter
#: itself. The keys are the plan's columns: topic, priority, keywords and
#: reply_this_week. Letters without a reply_this_week answer never ask for it:
#: the plan's condition skips the column unless the topic is "planning".
ANSWERS: dict[str, dict[str, Any]] = {
    "pothole at the corner": {"topic": "roads", "priority": 3, "keywords": ["safety"]},
    "bins are not being emptied": {"topic": "bins", "priority": 2, "keywords": []},
    "swings in the park": {"topic": "parks", "priority": 3, "keywords": ["safety"]},
    "loud music habit": {"topic": "noise", "priority": 2, "keywords": []},
    "tables on the pavement": {
        "topic": "planning",
        "priority": 3,
        "keywords": ["money"],
        "reply_this_week": "yes",
    },
    "cycle lane along the river": {"topic": "roads", "priority": 2, "keywords": ["access"]},
    "band plays in the park": {"topic": "noise", "priority": 1, "keywords": ["events"]},
    "bus that used to stop": {"topic": "other", "priority": 2, "keywords": ["access"]},
    "reading room at the library": {"topic": "unsure", "priority": 2, "keywords": []},
    "litter pick along the canal": {
        "topic": "parks",
        "priority": 1,
        "keywords": ["green", "events"],
    },
    "pitch fee": {"topic": "bins", "priority": 1, "keywords": ["money"]},
    "thank you for the new hedges": {"topic": "other", "priority": 1, "keywords": []},
}

#: Which question is being asked, by the phrase its prompt opens with.
QUESTIONS = {
    "What is this letter about?": "topic",
    "How quickly should the council act": "priority",
    "Which subjects does the letter raise": "keywords",
    "Does the council need to reply this week": "reply_this_week",
}

#: What the stand-in says it was thinking, per column. The plan's schema asks
#: for an explanation beside every answer; a real model gives its own.
WHY = {
    "topic": "The letter is about {value}.",
    "priority": "The letter needs acting on {why}.",
    "keywords": "The letter raises: {value}.",
}


def explain(column: str, value: Any) -> str:
    if column == "topic" and value == "unsure":
        return "The letter does not say enough to decide."
    if column == "keywords":
        said = ", ".join(value) if value else "none of them"
        return WHY[column].format(value=said)
    if column == "priority":
        anchor = {1: "that can wait", 2: "this month", 3: "this week"}[int(value)]
        return WHY[column].format(why=anchor)
    if column == "reply_this_week":
        return "A reply is needed this week." if value == "yes" else "No reply is needed yet."
    return WHY[column].format(value=value)


def answer(model: str, request_body: dict[str, Any]) -> str | None:
    """The fake server's ``script``: the answer of one completion, or None."""
    asked = "\n".join(str(m.get("content", "")) for m in request_body.get("messages", []))
    for phrase, values in ANSWERS.items():
        if phrase not in asked:
            continue
        for question, column in QUESTIONS.items():
            if question in asked and column in values:
                value = values[column]
                return json.dumps({"answer": value, "explanation": explain(column, value)})
    return None  # a letter or a question not in the table: honour_schema answers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="port on 127.0.0.1 (default %(default)s)"
    )
    args = parser.parse_args()
    server = FakeServer(mode="ollama")
    server.model_tags = [MODEL]
    server.honour_schema = True
    server.script = answer
    with serve(server, port=args.port) as base_url:
        print(f"stand-in model server: {base_url}, model {MODEL}", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
