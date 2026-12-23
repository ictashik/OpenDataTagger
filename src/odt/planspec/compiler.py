"""PLANSPEC §3: a plan becomes project settings, ``ColumnSpec``s and a run
request. Pure and deterministic: no data, no database, no clock."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from odt.contracts import AnswerType, ColumnSpec, Condition, Think
from odt.planspec.problems import PlanError
from odt.planspec.schema import schema_problems

UNSURE = "unsure"
_UNSURE_MEANS = "the record does not say enough to decide"
_EVERY_LABEL = "Choose every option that applies. Answer [] if none does."
_USE_NULL = "Use null for anything the record does not state."
THIS_COMPUTER = "this_computer"


@dataclass(frozen=True)
class RunRequest:
    """The plan's ``run``. ``machines`` is None (no narrowing),
    ``"this_computer"`` or ``("host/machine", …)``. ``models`` is empty only
    when every column makes images. ``start_after`` is the plan's
    ``run.schedule.start_after``, as written (DESIGN §24)."""

    models: tuple[str, ...]
    sample: int | None
    priority: int
    machines: str | tuple[str, ...] | None
    start_after: str | None = None


@dataclass(frozen=True)
class GoldRequest:
    """A column's ``quality.gold``: what goes to the gold set, never into the
    column's spec. Exactly one of ``labels`` and ``data_column`` is set."""

    column: str
    source: str
    """What the file claims; MCP records ``agent`` whatever it says."""
    labels: tuple[tuple[int, str], ...] | None = None
    """``(row index from 0, value)``; the plan's ``row`` counts from 1."""
    data_column: str | None = None


@dataclass(frozen=True)
class ReferenceRequest:
    """The plan's ``references``: the files as written, not yet read."""

    embedding_model: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class Compiled:
    name: str
    description: str
    context_columns: tuple[str, ...] | None
    columns: tuple[ColumnSpec, ...]
    run: RunRequest | None
    gold: tuple[GoldRequest, ...] = ()
    references: ReferenceRequest | None = None
    data_images: tuple[str, ...] = ()
    """``data.images``: the data columns whose values are image files."""


def options_of(column: Mapping[str, Any]) -> list[tuple[str, str]]:
    """``(value, means)`` of a column's options, without ``unsure``."""
    out = []
    for option in column.get("options", []):
        if isinstance(option, str):
            out.append((option, ""))
        else:
            out.append((option["value"], option.get("means", "")))
    return out


def as_text(value: Any) -> str:
    """An example's input value as a row holds it."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def gold_value(column: Mapping[str, Any], value: Any) -> str:
    """A label as the gold set takes it: text as written, anything else as the
    JSON the column answers with."""
    value = example_answer(column, value)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _listed(name: str, means: str) -> str:
    return f"- {name}: {means}" if means else f"- {name}"


def example_answer(column: Mapping[str, Any], answer: Any) -> Any:
    """The answer of an example as the model would give it: a ``bool`` column
    answers ``yes`` or ``no``, so ``true`` and ``false`` are written so."""
    if column["type"] == "bool" and isinstance(answer, bool):
        return "yes" if answer else "no"
    return answer


def added_sections(column: Mapping[str, Any]) -> list[tuple[str, str]]:
    """``(plan key, text)`` of everything added after the prompt, in §3 order."""
    kind = column["type"]
    sections: list[tuple[str, str]] = []
    # a category that takes its options from reference rows lists none
    if kind in ("category", "labels") and column.get("options"):
        lines = ["Options:", *(_listed(value, means) for value, means in options_of(column))]
        if column.get("unsure"):
            lines.append(_listed(UNSURE, _UNSURE_MEANS))
        sections.append(("options", "\n".join(lines)))
    if kind == "labels":
        sections.append(("options", _EVERY_LABEL))
    if column.get("anchors"):
        lines = ["Scale:", *(f"{key}: {text}" for key, text in column["anchors"].items())]
        sections.append(("anchors", "\n".join(lines)))
    if "max_words" in column:
        sections.append(("max_words", f"Use at most {int(column['max_words'])} words."))
    if "fields" in column:
        meant = [
            _listed(name, field["means"])
            for name, field in column["fields"].items()
            if isinstance(field, dict) and field.get("means")
        ]
        if meant:
            sections.append(("fields", "\n".join(["Fields:", *meant])))
        sections.append(("fields", _USE_NULL))
    if column.get("examples"):
        lines = ["Examples:"]
        for example in column["examples"]:
            record = "; ".join(f"{k}: {as_text(v)}" for k, v in example["input"].items())
            answer = example_answer(column, example["answer"])
            lines.append(f"Record: {record}")
            lines.append(
                "Answer: " + json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
            )
            if example.get("why"):
                lines.append(f"Why: {example['why']}")
        sections.append(("examples", "\n".join(lines)))
    return sections


def fields_schema(fields: Mapping[str, Any], many: bool) -> dict[str, Any]:
    """§3: every field required and nullable, nothing else allowed."""
    properties: dict[str, Any] = {}
    for name, field in fields.items():
        kind = field if isinstance(field, str) else field["type"]
        part: dict[str, Any] = {"type": [kind, "null"]}
        if isinstance(field, dict) and "options" in field:
            part["enum"] = [*field["options"], None]
        properties[name] = part
    item: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return {"type": "array", "items": item} if many else item


def labels_schema(values: list[str]) -> dict[str, Any]:
    """``maxItems`` is there for the model server: Ollama accepts
    ``uniqueItems`` but does not enforce it, and a small model can then repeat
    one label until the token limit. It does enforce ``maxItems``."""
    return {
        "type": "array",
        "items": {"type": "string", "enum": values},
        "uniqueItems": True,
        "maxItems": len(values),
    }


def compile_column(column: Mapping[str, Any]) -> ColumnSpec:
    """One column of a schema-valid plan."""
    kind = column["type"]
    prompt = column["prompt"]
    sections = added_sections(column)
    if sections:
        prompt = "\n\n".join([prompt.rstrip(), *(text for _key, text in sections)])

    values = [value for value, _means in options_of(column)]
    if column.get("unsure"):
        values.append(UNSURE)
    answer_type = AnswerType.JSON if kind == "labels" else AnswerType(kind)
    json_schema: dict[str, Any] | None = None
    if kind == "labels":
        json_schema = labels_schema(values)
    elif "fields" in column:
        json_schema = fields_schema(column["fields"], bool(column.get("list")))
    elif "json_schema" in column:
        json_schema = column["json_schema"]

    condition = None
    if "condition" in column:
        raw = column["condition"]
        condition = Condition(
            field=raw["field"],
            op=raw["op"],
            value=raw.get("value", ""),
            default=raw.get("default", "N/A"),
            send_context=raw.get("send_context", False),
        )
    return ColumnSpec(
        name=column["name"],
        prompt=prompt,
        type=answer_type,
        options=tuple(values) if kind == "category" else (),
        minimum=column.get("minimum"),
        maximum=column.get("maximum"),
        json_schema=json_schema,
        context=tuple(column["context"]) if "context" in column else None,
        condition=condition,
        explain=column.get("explain", "image" not in column),
        think=Think(column.get("think", "off")),
        max_tokens=int(column["max_tokens"]) if "max_tokens" in column else None,
        temperature=float(column.get("temperature", 0.0)),
        extra=_extra(column),
    )


def _whole_numbers(values: Mapping[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    """``values`` with ``keys`` as ints: JSON Schema takes ``64.0`` for a whole
    number, the settings do not."""
    return {
        key: int(value) if key in keys and value is not None else value
        for key, value in values.items()
    }


def _extra(column: Mapping[str, Any]) -> dict[str, Any]:
    """§25: what DESIGN §20, §22 and §23 keep in ``ColumnSpec.extra``. The modes
    of ``quality`` become ``extra["quality"]``; ``gold`` is not part of the
    spec."""
    extra: dict[str, Any] = {}
    modes = {key: value for key, value in column.get("quality", {}).items() if key != "gold"}
    if modes:
        extra["quality"] = modes
    if "retrieval" in column:
        extra["retrieval"] = _whole_numbers(column["retrieval"], ("top_k",))
    if "images" in column:
        extra["images"] = list(column["images"])
    if "image" in column:
        image = _whole_numbers(
            column["image"], ("width", "height", "steps", "seed", "num_images")
        )
        if "check" in image:
            image["check"] = _whole_numbers(image["check"], ("max_attempts",))
        extra["image"] = image
    return extra


def _gold(column: Mapping[str, Any]) -> GoldRequest | None:
    raw = column.get("quality", {}).get("gold")
    if raw is None:
        return None
    labels = None
    if "labels" in raw:
        labels = tuple(
            (int(item["row"]) - 1, gold_value(column, item["value"])) for item in raw["labels"]
        )
    return GoldRequest(column["name"], raw["source"], labels, raw.get("column"))


def build(plan: Mapping[str, Any]) -> Compiled:
    """:func:`compile` for a plan already known to fit the schema."""
    run = None
    if "run" in plan:
        raw = plan["run"]
        machines = raw.get("machines")
        run = RunRequest(
            models=tuple(dict.fromkeys(model.strip() for model in raw.get("models", []))),
            sample=int(raw["sample"]) if "sample" in raw else None,
            priority=int(raw.get("priority", 0)),
            machines=tuple(machines) if isinstance(machines, list) else machines,
            start_after=raw.get("schedule", {}).get("start_after"),
        )
    references = None
    if "references" in plan:
        raw = plan["references"]
        references = ReferenceRequest(raw["embedding_model"].strip(), tuple(raw["files"]))
    return Compiled(
        name=plan["name"],
        description=plan.get("description", ""),
        context_columns=tuple(plan["context"]) if "context" in plan else None,
        columns=tuple(compile_column(column) for column in plan["columns"]),
        run=run,
        gold=tuple(found for column in plan["columns"] if (found := _gold(column))),
        references=references,
        data_images=tuple(plan["data"].get("images", ())),
    )


def compile(plan: Any) -> Compiled:
    """Compile a plan (§3). Raises :class:`PlanError` when it does not fit the
    schema; ``validate`` makes the further checks, which need the data."""
    problems = schema_problems(plan)
    if problems:
        raise PlanError(problems)
    return build(plan)
