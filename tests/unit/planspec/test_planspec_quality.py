"""``columns[].quality`` (PLANSPEC §3, DESIGN §25): what it compiles to, what is
refused and where, and what goes into the gold set."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from planspec_helpers import Runs, column, plan

from odt.db import repo_columns, repo_datasets, repo_gold, repo_projects
from odt.planspec import PlanError, apply, compile, preview, validate

SMALL, BIG = "qwen3:8b", "llama3.2:1b"
NOT_SURE = 'If you are not certain that your answer is right, set "sure" to false.'


def kind(**quality: Any) -> dict[str, Any]:
    """A category column with ``unsure``, with these quality settings."""
    return column(
        name="kind",
        type="category",
        prompt="Kind of {note}?",
        options=["a", "b"],
        unsure=True,
        quality=quality or None,
    )


def with_columns(*columns: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return plan(columns=list(columns), **changes)


def pointers(value: Any, base: Path) -> list[str]:
    problems = validate(value, base)
    assert all(p.message and p.fix for p in problems)
    return [p.pointer for p in problems]


def labels(*values: tuple[int, Any], source: str = "human") -> dict[str, Any]:
    return {"source": source, "labels": [{"row": row, "value": value} for row, value in values]}


# --- compiling ----------------------------------------------------------------


@pytest.mark.parametrize(
    "modes",
    [
        {"cascade": {"to": [BIG], "values": ["unsure"], "not_sure": True}},
        {"consensus": {"voters": [BIG, "same"], "min_agree": 2}},
        {"verify": {"by": [BIG]}},
        {"verify": {"by": [BIG], "think": "off", "max_tokens": 2048}},
    ],
)
def test_a_mode_compiles_to_extra_quality(modes: dict[str, Any], tmp_path: Path) -> None:
    value = with_columns(kind(**modes))

    assert validate(value, tmp_path) == []
    [spec] = compile(value).columns
    assert spec.extra == {"quality": modes}


def test_gold_is_not_part_of_the_column_and_its_rows_count_from_one() -> None:
    value = with_columns(kind(gold=labels((1, "a"), (3, "unsure"), source="agent")))

    compiled = compile(value)

    assert compiled.columns[0].extra == {}
    [gold] = compiled.gold
    assert (gold.column, gold.source, gold.data_column) == ("kind", "agent", None)
    assert gold.labels == ((0, "a"), (2, "unsure"))


def test_a_label_is_written_as_the_column_answers() -> None:
    value = with_columns(
        column(name="ok", type="bool", quality={"gold": labels((1, True), (2, "no"))}),
        column(name="score", type="number", quality={"gold": labels((1, 3), (2, 2.5))}),
        column(
            name="tags", type="labels", options=["x", "y"], quality={"gold": labels((1, ["y"]))}
        ),
    )

    found = {gold.column: [v for _, v in gold.labels or ()] for gold in compile(value).gold}

    assert found == {"ok": ["yes", "no"], "score": ["3", "2.5"], "tags": ['["y"]']}


# --- refusing -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("quality", "at"),
    [
        ({"cascade": {"to": [BIG]}, "verify": {"by": [BIG]}}, "/columns/0/quality"),
        ({"cascade": {}}, "/columns/0/quality/cascade"),
        ({"cascade": {"to": []}}, "/columns/0/quality/cascade/to"),
        ({"cascade": {"to": [" "]}}, "/columns/0/quality/cascade/to"),
        ({"cascade": {"to": [BIG], "values": ["maybe"]}}, "/columns/0/quality/cascade/values"),
        ({"consensus": {"voters": [BIG], "min_agree": 5}}, "/columns/0/quality/consensus/min_agree"),
        ({"verify": {"by": [BIG], "how": 1}}, "/columns/0/quality/verify/how"),
        ({"verify": {"by": [BIG], "think": "none"}}, "/columns/0/quality/verify/think"),
        ({"verify": {"by": [BIG], "max_tokens": 0}}, "/columns/0/quality/verify/max_tokens"),
        ({"verify": {"by": [BIG], "max_tokens": 200001}}, "/columns/0/quality/verify/max_tokens"),
        ({"vote": {}}, "/columns/0/quality/vote"),
        ({"gold": {"source": "human"}}, "/columns/0/quality/gold"),
        ({"gold": {"source": "me", "column": "note"}}, "/columns/0/quality/gold/source"),
        ({"gold": labels((0, "a"))}, "/columns/0/quality/gold/labels/0/row"),
    ],
)
def test_an_unusable_setting_names_its_place(
    quality: dict[str, Any], at: str, tmp_path: Path
) -> None:
    assert at in pointers(with_columns(kind(**quality)), tmp_path)


def test_consensus_on_free_text_is_refused(tmp_path: Path) -> None:
    value = with_columns(column(quality={"consensus": {"voters": [BIG]}}))

    assert pointers(value, tmp_path) == ["/columns/0/quality/consensus"]


def test_a_mode_beside_the_column_is_pointed_to_quality(tmp_path: Path) -> None:
    value = with_columns(column(verify={"by": [BIG]}))

    [problem] = validate(value, tmp_path)

    assert (problem.pointer, problem.fix) == (
        "/columns/0/verify",
        "put it under the column's quality",
    )


@pytest.mark.parametrize("machines", [{}, {"machines": "this_computer"}])
def test_i4_a_cloud_model_is_refused_unless_the_operator_allows_it(
    machines: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value = plan(run={"models": ["big:cloud"], **machines})

    monkeypatch.delenv("ODT_ALLOW_CLOUD_MODELS", raising=False)
    assert pointers(value, tmp_path) == ["/run/models/0"]
    monkeypatch.setenv("ODT_ALLOW_CLOUD_MODELS", "1")
    assert pointers(value, tmp_path) == (["/run/models/0"] if machines else [])


@pytest.mark.parametrize(
    ("modes", "at"),
    [
        ({"cascade": {"to": ["big:cloud"]}}, "/columns/0/quality/cascade/to/0"),
        ({"consensus": {"voters": ["same", "v-cloud "]}}, "/columns/0/quality/consensus/voters/1"),
        ({"verify": {"by": ["judge:cloud"]}}, "/columns/0/quality/verify/by/0"),
    ],
)
def test_i4_this_computer_refuses_a_cloud_model_in_quality(
    modes: dict[str, Any], at: str, tmp_path: Path
) -> None:
    run = {"models": [SMALL], "machines": "this_computer"}

    assert pointers(with_columns(kind(**modes), run=run), tmp_path) == [at]


def test_i4_a_cloud_tag_with_a_space_after_it_is_still_a_cloud_tag(tmp_path: Path) -> None:
    run = {"models": ["big:cloud "], "machines": "this_computer"}

    assert pointers(plan(run=run), tmp_path) == ["/run/models/0"]


@pytest.mark.parametrize(
    ("gold", "at", "said"),
    [
        (labels((4, "a")), "labels/0/row", "there is no row 4"),
        (labels((1, "a"), (1, "b")), "labels/1/row", "labelled twice"),
        (labels((1, "c")), "labels/0/value", "not an answer of this column"),
        ({"source": "human", "column": "truth"}, "column", "not an input column"),
        ({"source": "human", "column": "note"}, "column", "is shown 'note'"),
    ],
)
def test_gold_that_does_not_fit_the_data_is_refused(
    gold: dict[str, Any], at: str, said: str, tmp_path: Path
) -> None:
    [problem] = validate(with_columns(kind(gold=gold)), tmp_path)

    assert problem.pointer == f"/columns/0/quality/gold/{at}"
    assert said in problem.message


RECORDS = {
    "records": [
        {"note": "first", "answer": "a"},
        {"note": "second", "answer": ""},
        {"note": "third", "answer": "Z"},
    ]
}


def test_an_answer_column_an_earlier_column_is_shown_is_refused(tmp_path: Path) -> None:
    first = column(name="summary", context=["answer"])
    second = column(
        name="kind",
        type="bool",
        context=["summary"],
        quality={"gold": {"source": "human", "column": "answer"}},
    )

    [problem] = validate(with_columns(first, second, data=RECORDS), tmp_path)

    assert "the model that fills 'summary' is shown 'answer'" in problem.message


# --- applying -----------------------------------------------------------------


def _gold(conn: sqlite3.Connection, project_id: str) -> dict[int, tuple[str, str]]:
    [found] = repo_columns.list_columns(conn, project_id)
    dataset = repo_datasets.current_dataset(conn, project_id)
    assert dataset is not None
    return {
        label.row_idx: (label.value, label.source)
        for label in repo_gold.list_labels(conn, found.id, dataset.id)
    }


def test_apply_puts_labels_in_the_gold_set_with_the_files_source(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs, tmp_path: Path
) -> None:
    value = with_columns(kind(gold=labels((1, "a"), (3, "B"))))

    applied = apply(value, conn, tmp_path, create_run=runs)

    assert _gold(conn, applied.project_id) == {0: ("a", "human"), 2: ("b", "human")}
    [done] = applied.gold
    assert (done.column, done.source, done.stored, done.kept_human) == ("kind", "human", 2, 0)


def test_apply_can_record_every_label_as_an_agents_and_never_replaces_a_persons(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs, tmp_path: Path
) -> None:
    first = apply(with_columns(kind(gold=labels((1, "a")))), conn, tmp_path, create_run=runs)
    value = with_columns(kind(gold=labels((1, "b"), (2, "b"))))

    applied = apply(value, conn, tmp_path, create_run=runs, gold_source="agent")

    assert _gold(conn, first.project_id) == {0: ("a", "human"), 1: ("b", "agent")}
    [done] = applied.gold
    assert (done.source, done.stored, done.kept_human) == ("agent", 1, 1)
    assert applied.existing, "gold is not part of the run's configuration"


def test_apply_takes_gold_from_a_column_the_model_is_not_shown(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs, tmp_path: Path
) -> None:
    value = with_columns(
        kind(gold={"source": "human", "column": "answer"}), data=RECORDS, context=["note"]
    )

    applied = apply(value, conn, tmp_path, create_run=runs)

    assert _gold(conn, applied.project_id) == {0: ("a", "human")}
    [done] = applied.gold
    assert (done.stored, done.skipped) == (1, 1)
    assert [(item.row, item.value) for item in done.rejected] == [(3, "Z")]


def test_a_refused_plan_stores_no_label(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs, tmp_path: Path
) -> None:
    value = with_columns(kind(gold=labels((1, "a"), (2, "nope"))))

    with pytest.raises(PlanError):
        apply(value, conn, tmp_path, create_run=runs)

    assert repo_projects.list_projects(conn) == []


# --- what the preview says ----------------------------------------------------


def test_the_preview_counts_every_call_and_says_who_would_answer(
    conn: sqlite3.Connection, fleet: dict[str, str], tmp_path: Path
) -> None:
    value = with_columns(
        kind(cascade={"to": [BIG], "not_sure": True}),
        column(name="b", type="bool", quality={"consensus": {"voters": [BIG, "same"]}}),
        column(name="c", quality={"verify": {"by": ["absent-model"]}}),
        column(name="d"),
    )

    shown = preview(value, tmp_path, conn)

    assert shown.problems == ()
    assert shown.calls == 3 * (2 + 3 + 2 + 1)
    assert shown.columns[0].messages is not None
    assert shown.columns[0].messages[1]["content"].endswith(NOT_SURE)
    assert shown.columns[0].schema["required"] == ["answer", "explanation", "sure"]
    needs = {(n.column, n.role, n.models): [m.name for m in n.machines if m.eligible] for n in shown.needs}
    assert needs[("kind", "escalation", (BIG,))] == ["local/local", "other/other"]
    assert needs[("c", "verdict", ("absent-model",))] == []
    assert ("b", "voter", (SMALL,)) in needs


def test_a_plan_without_quality_needs_nothing_extra(
    conn: sqlite3.Connection, fleet: dict[str, str], tmp_path: Path
) -> None:
    shown = preview(plan(), tmp_path, conn)

    assert (shown.calls, shown.needs) == (3, ())


def test_a_list_checked_item_by_item_counts_its_calls(tmp_path: Path) -> None:
    items = {"verify": {"by": [BIG], "items": True}}
    labels_column = column(name="tags", type="labels", options=["a", "b", "c"], quality=items)
    open_list = column(name="open", type="json", json_schema={"type": "array"}, quality=items)

    shown = preview(with_columns(labels_column, open_list), tmp_path)

    assert shown.problems == ()
    # Three rows; the list without a limit counts one item.
    assert shown.calls == 3 * ((1 + 3) + 2)
    assert shown.columns[0].note == ""
    assert "calls can be more than counted" in shown.columns[1].note
