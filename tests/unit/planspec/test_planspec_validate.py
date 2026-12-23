"""``validate``: every rejected case names the right place."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from planspec_helpers import REPO, column, plan

from odt.planspec import PlanError, capabilities, compile, validate


def _pointers(value: Any, base: Path) -> list[str]:
    problems = validate(value, base)
    assert all(p.message and p.fix for p in problems)
    return [p.pointer for p in problems]


def test_the_shipped_schema_is_the_documented_one() -> None:
    shipped = REPO / "src" / "odt" / "planspec" / "planspec.schema.json"
    written = REPO / "docs" / "v2" / "planspec" / "planspec.schema.json"
    assert shipped.read_bytes() == written.read_bytes()


def test_a_good_plan_has_no_problems(tmp_path: Path) -> None:
    assert validate(plan(), tmp_path) == []


CASES: list[tuple[str, dict[str, Any], str]] = [
    ("an unknown key", plan(extra=1), "/extra"),
    ("a later feature", plan(columns=[column(votes=3)]), "/columns/0/votes"),
    ("no version", plan(planspec=None), ""),
    ("another version", plan(planspec=2), "/planspec"),
    ("a bad name", plan(name="Not A Name"), "/name"),
    ("a name ending in a line break", plan(name="toy\n"), "/name"),
    ("two sources", plan(data={"count": 1, "records": [{"a": 1}]}), "/data"),
    ("no source", plan(data={"limit": 1}), "/data"),
    ("a key with a slash", plan(data={"count": 1, "a/b": 1}), "/data/a~1b"),
    ("no rows asked", plan(data={"count": 0}), "/data/count"),
    ("a nested value", plan(data={"records": [{"a": {}}]}), "/data/records/0/a"),
    ("no columns", plan(columns=[]), "/columns"),
    ("no prompt", plan(columns=[column(prompt=None)]), "/columns/0"),
    ("an unknown type", plan(columns=[column(type="colour")]), "/columns/0/type"),
    ("braces in a name", plan(columns=[column(name="{a}")]), "/columns/0/name"),
    ("a category without options", plan(columns=[column(type="category")]), "/columns/0"),
    ("options on text", plan(columns=[column(options=["a", "b"])]), "/columns/0/options"),
    ("max_words on bool", plan(columns=[column(type="bool", max_words=3)]), "/columns/0/max_words"),
    (
        "a bad option",
        plan(columns=[column(type="category", options=["a", {"value": "b", "meens": "?"}])]),
        "/columns/0/options/1/meens",
    ),
    (
        "one option twice",
        plan(columns=[column(type="category", options=["Yes", "yes"])]),
        "/columns/0/options/1",
    ),
    (
        "unsure twice",
        plan(columns=[column(type="labels", options=["a", "Unsure"], unsure=True)]),
        "/columns/0/options/1",
    ),
    ("json without a shape", plan(columns=[column(type="json")]), "/columns/0"),
    ("list without fields", plan(columns=[column(type="json", list=True)]), "/columns/0"),
    (
        "options on a number field",
        plan(columns=[column(type="json", fields={"n": {"type": "number", "options": ["1"]}})]),
        "/columns/0/fields/n",
    ),
    (
        "not a schema",
        plan(columns=[column(type="json", json_schema={"type": "colour"})]),
        "/columns/0/json_schema",
    ),
    (
        "a schema that fetches",
        plan(columns=[column(type="json", json_schema={"$ref": "https://example.com/s"})]),
        "/columns/0/json_schema",
    ),
    (
        "minimum over maximum",
        plan(columns=[column(type="number", minimum=2, maximum=1)]),
        "/columns/0/minimum",
    ),
    (
        "an output with an input's name",
        plan(columns=[column(name="note")]),
        "/columns/0/name",
    ),
    ("one output twice", plan(columns=[column(), column()]), "/columns/1/name"),
    (
        "the place of an explanation",
        plan(columns=[column(name="a"), column(name="a_exp")]),
        "/columns/1/name",
    ),
    ("context that is no input", plan(context=["kind"]), "/context/0"),
    (
        "context on a later column",
        plan(columns=[column(name="a", context=["b"]), column(name="b")]),
        "/columns/0/context/0",
    ),
    (
        "a condition on itself",
        plan(columns=[column(condition={"field": "out", "op": "=="})]),
        "/columns/0/condition/field",
    ),
    (
        "an example that is no option",
        plan(
            columns=[
                column(
                    type="category",
                    options=["a", "b"],
                    examples=[{"input": {}, "answer": "c"}],
                )
            ]
        ),
        "/columns/0/examples/0/answer",
    ),
    (
        "an example above the maximum",
        plan(columns=[column(type="number", maximum=1, examples=[{"input": {}, "answer": 2}])]),
        "/columns/0/examples/0/answer",
    ),
    (
        "a placeholder in added text",
        plan(columns=[column(type="category", options=["a", {"value": "b", "means": "{note}"}])]),
        "/columns/0/options",
    ),
    ("machines of no form", plan(run={"models": ["m"], "machines": "all"}), "/run/machines"),
    (
        "a cloud model kept here",
        plan(run={"models": ["big:cloud"], "machines": "this_computer"}),
        "/run/models/0",
    ),
    ("no model", plan(run={"models": []}), "/run/models"),
    ("a blank model", plan(run={"models": [" "]}), "/run/models/0"),
    ("keeping no such column", plan(data={"count": 2, "keep": ["x"]}), "/data/keep/0"),
    (
        "splitting no such column",
        plan(data={"count": 2, "split": {"column": "x", "max_chars": 200}}),
        "/data/split/column",
    ),
    (
        "a window over no such column",
        plan(data={"count": 2, "window": {"column": "x", "as": "y"}}),
        "/data/window/column",
    ),
    (
        "a window onto an old column",
        plan(data={"count": 2, "window": {"column": "n", "as": "n"}}),
        "/data/window/as",
    ),
    ("not a number", plan(columns=[column(temperature=float("nan"))]), "/columns/0/temperature"),
    ("half a character", plan(description="\ud800"), "/description"),
]


@pytest.mark.parametrize(("value", "where"), [case[1:] for case in CASES], ids=[c[0] for c in CASES])
def test_rejected(value: dict[str, Any], where: str, tmp_path: Path) -> None:
    assert where in _pointers(value, tmp_path)


@pytest.mark.parametrize(
    "junk",
    [None, 3, "plan", [], {}, {"planspec": 1}, {"columns": 1}, plan(columns=[None]), {1: 2}],
)
def test_validate_never_raises(junk: Any, tmp_path: Path) -> None:
    assert validate(junk, tmp_path)


def test_something_nested_far_too_deeply_is_refused(tmp_path: Path) -> None:
    deep: Any = "x"
    for _ in range(5000):
        deep = [deep]
    assert validate(plan(description=deep), tmp_path)


def test_compile_refuses_what_the_schema_refuses() -> None:
    with pytest.raises(PlanError) as caught:
        compile(plan(extra=1))
    assert [p.pointer for p in caught.value.problems] == ["/extra"]


def test_capabilities() -> None:
    assert capabilities() == {
        "planspec": 1,
        "types": ["category", "labels", "bool", "number", "text", "json"],
        "sources": ["records", "file", "folder", "lines", "count"],
        "quality": True,
        "references": True,
        "images": True,
        "schedule": True,
        "keys": [
            "columns[].quality",
            "references",
            "columns[].retrieval",
            "columns[].image",
            "columns[].images",
            "data.images",
            "run.schedule",
        ],
    }
