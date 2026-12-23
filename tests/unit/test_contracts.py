"""Pin the shared contracts of ``src/odt/contracts.py`` to DESIGN §8.

Every test here fails if a member, string value, field, default or protocol
signature in contracts.py changes. See docs/v2/DESIGN.md §8 on the ``v2``
branch; synthetic data only.
"""

import dataclasses
import inspect

import pytest

from odt.contracts import (
    AnswerType,
    Assignment,
    ColumnSpec,
    CompletionRequest,
    CompletionResult,
    Condition,
    MachineInfo,
    Outcome,
    Provider,
    ProviderError,
    ReadyCell,
    RunSnapshot,
    Target,
    Think,
)


def _members(enum_cls: type) -> list[tuple[str, str]]:
    return [(member.name, member.value) for member in enum_cls]


# --- enums: exactly the members and string values of §8 ----------------------


def test_think_members():
    assert _members(Think) == [
        ("OFF", "off"),
        ("LOW", "low"),
        ("MEDIUM", "medium"),
        ("HIGH", "high"),
    ]


def test_answer_type_members():
    assert _members(AnswerType) == [
        ("BOOL", "bool"),
        ("CATEGORY", "category"),
        ("NUMBER", "number"),
        ("TEXT", "text"),
        ("JSON", "json"),
    ]


def test_outcome_members():
    assert _members(Outcome) == [
        ("OK", "ok"),
        ("INVALID", "invalid"),
        ("TIMEOUT", "timeout"),
        ("UNREACHABLE", "unreachable"),
        ("NO_CAPACITY", "no_capacity"),
        ("NO_ELIGIBLE_MACHINE", "no_eligible_machine"),
        ("BAD_REQUEST", "bad_request"),
        ("SERVER_ERROR", "server_error"),
    ]


def test_enums_are_str_enums():
    for enum_cls in (Think, AnswerType, Outcome):
        for member in enum_cls:
            assert isinstance(member, str)
            assert str(member) == member.value


# --- dataclasses: frozen, with the §8 field names in order -------------------

FROZEN_DATACLASSES = [
    Condition,
    ColumnSpec,
    RunSnapshot,
    MachineInfo,
    CompletionRequest,
    CompletionResult,
    ReadyCell,
    Target,
    Assignment,
]

EXPECTED_FIELDS = {
    Condition: ["field", "op", "value", "default", "send_context"],
    ColumnSpec: [
        "name",
        "prompt",
        "type",
        "options",
        "minimum",
        "maximum",
        "json_schema",
        "context",
        "condition",
        "explain",
        "think",
        "max_tokens",
        "temperature",
        "extra",
    ],
    RunSnapshot: [
        "columns",
        "context_columns",
        "models",
        "machine_ids",
        "timeout_s",
        "max_tries",
        "prompt_format",
    ],
    MachineInfo: ["name", "healthy", "models", "slots", "context_length", "version"],
    CompletionRequest: [
        "model",
        "messages",
        "schema",
        "think",
        "max_tokens",
        "temperature",
        "timeout_s",
        "allow_machines",
        "allow_models",
        "images",
    ],
    CompletionResult: [
        "text",
        "prompt_tokens",
        "completion_tokens",
        "thinking_chars",
        "elapsed_ms",
        "served_by",
        "model",
        "finish_reason",
        "thinking",
    ],
    ReadyCell: [
        "cell_id",
        "run_id",
        "priority",
        "row_idx",
        "position",
        "models",
        "machine_ids",
        "est_tokens",
        "avoid",
    ],
    Target: [
        "host_id",
        "machine_ids",
        "free_slots",
        "in_flight",
        "models",
        "context_length",
        "busy_model",
    ],
    Assignment: ["cell_id", "host_id", "model", "allow_machine_ids"],
}


def minimal(cls: type) -> object:
    """Build one instance of each dataclass using only required arguments."""
    if cls is Condition:
        return Condition(field="status", op="eq")
    if cls is ColumnSpec:
        return ColumnSpec(name="sentiment", prompt="Answer with one word.")
    if cls is RunSnapshot:
        return RunSnapshot(columns=(), context_columns=None, models=(), machine_ids=())
    if cls is MachineInfo:
        return MachineInfo(
            name="synthetic-1",
            healthy=True,
            models=("synthetic",),
            slots=1,
            context_length=None,
            version=None,
        )
    if cls is CompletionRequest:
        return CompletionRequest(
            model="synthetic",
            messages=({"role": "user", "content": "hello"},),
            schema={},
            think=Think.OFF,
            max_tokens=1024,
            temperature=0.0,
            timeout_s=30.0,
        )
    if cls is CompletionResult:
        return CompletionResult(
            text="yes",
            prompt_tokens=10,
            completion_tokens=2,
            thinking_chars=0,
            elapsed_ms=5,
            served_by="synthetic-1",
            model="synthetic",
            finish_reason="stop",
        )
    if cls is ReadyCell:
        return ReadyCell(
            cell_id=1,
            run_id="run-1",
            priority=0,
            row_idx=0,
            position=0,
            models=("synthetic",),
            machine_ids=("synthetic-1",),
            est_tokens=100,
        )
    if cls is Target:
        return Target(
            host_id="host-1",
            machine_ids=("synthetic-1",),
            free_slots=1,
            in_flight=0,
            models=(),
            context_length=None,
        )
    if cls is Assignment:
        return Assignment(cell_id=1, host_id="host-1", model="synthetic", allow_machine_ids=())
    raise AssertionError(f"unhandled dataclass {cls!r}")


@pytest.mark.parametrize("cls", FROZEN_DATACLASSES, ids=lambda c: c.__name__)
def test_dataclass_is_frozen(cls):
    assert dataclasses.is_dataclass(cls)
    assert cls.__dataclass_params__.frozen is True
    instance = minimal(cls)
    with pytest.raises(dataclasses.FrozenInstanceError):
        instance.replacement = 1  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "cls,expected", sorted(EXPECTED_FIELDS.items(), key=lambda kv: kv[0].__name__)
)
def test_dataclass_field_names(cls, expected):
    assert [f.name for f in dataclasses.fields(cls)] == expected


# --- defaults of §8 -------------------------------------------------------


def test_condition_defaults():
    condition = Condition(field="status", op="eq")
    assert condition.value == ""
    assert condition.default == "N/A"
    assert condition.send_context is False


def test_column_spec_defaults():
    spec = ColumnSpec(name="sentiment", prompt="Answer with one word.")
    assert spec.type is AnswerType.TEXT
    assert spec.think is Think.OFF
    assert spec.explain is True
    assert spec.temperature == 0.0
    assert spec.max_tokens is None
    assert spec.options == ()
    assert spec.minimum is None
    assert spec.maximum is None
    assert spec.json_schema is None
    assert spec.context is None
    assert spec.condition is None
    assert spec.extra == {}


def test_column_spec_extra_default_is_not_shared():
    first = ColumnSpec(name="a", prompt="p")
    second = ColumnSpec(name="b", prompt="p")
    first.extra["image"] = "synthetic.png"
    assert second.extra == {}


def test_run_snapshot_defaults():
    snapshot = RunSnapshot(columns=(), context_columns=None, models=(), machine_ids=())
    assert snapshot.timeout_s == 300.0
    assert snapshot.max_tries == 3
    assert snapshot.prompt_format == 2


def test_completion_request_defaults():
    request = CompletionRequest(
        model="synthetic",
        messages=(),
        schema={},
        think=Think.OFF,
        max_tokens=1024,
        temperature=0.0,
        timeout_s=30.0,
    )
    assert request.allow_machines is None
    assert request.allow_models is None


def test_ready_cell_defaults():
    cell = ReadyCell(
        cell_id=1,
        run_id="run-1",
        priority=0,
        row_idx=0,
        position=0,
        models=("synthetic",),
        machine_ids=("synthetic-1",),
        est_tokens=100,
    )
    assert cell.avoid == ()


def test_target_defaults():
    target = Target(
        host_id="host-1", machine_ids=(), free_slots=0, in_flight=0, models=(), context_length=None
    )
    assert target.busy_model is None


# --- constructions round-trip their field values ------------------------------


def test_condition_round_trip():
    condition = Condition(
        field="status", op="eq", value="yes", default="unknown", send_context=True
    )
    assert condition.field == "status"
    assert condition.op == "eq"
    assert condition.value == "yes"
    assert condition.default == "unknown"
    assert condition.send_context is True


def test_column_spec_round_trip():
    condition = Condition(field="status", op="eq", value="done")
    spec = ColumnSpec(
        name="category",
        prompt="Pick one.",
        type=AnswerType.CATEGORY,
        options=("yes", "no"),
        minimum=None,
        maximum=None,
        json_schema=None,
        context=("input_column",),
        condition=condition,
        explain=False,
        think=Think.HIGH,
        max_tokens=8000,
        temperature=0.7,
        extra={"retrieval": True},
    )
    assert spec.type is AnswerType.CATEGORY
    assert spec.options == ("yes", "no")
    assert spec.context == ("input_column",)
    assert spec.condition is condition
    assert spec.explain is False
    assert spec.think is Think.HIGH
    assert spec.max_tokens == 8000
    assert spec.temperature == 0.7
    assert spec.extra == {"retrieval": True}


def test_run_snapshot_round_trip():
    spec = ColumnSpec(name="sentiment", prompt="Answer.")
    snapshot = RunSnapshot(
        columns=(("col-1", "ver-1", spec),),
        context_columns=("notes",),
        models=("synthetic", "synthetic-q4"),
        machine_ids=("synthetic-1", "synthetic-2"),
        timeout_s=42.0,
        max_tries=5,
        prompt_format=2,
    )
    assert snapshot.columns == (("col-1", "ver-1", spec),)
    assert snapshot.context_columns == ("notes",)
    assert snapshot.models == ("synthetic", "synthetic-q4")
    assert snapshot.machine_ids == ("synthetic-1", "synthetic-2")
    assert snapshot.timeout_s == 42.0
    assert snapshot.max_tries == 5
    assert snapshot.prompt_format == 2


def test_machine_info_round_trip():
    info = MachineInfo(
        name="synthetic-1",
        healthy=False,
        models=("synthetic",),
        slots=4,
        context_length=8192,
        version="0.40.21",
    )
    assert info.name == "synthetic-1"
    assert info.healthy is False
    assert info.models == ("synthetic",)
    assert info.slots == 4
    assert info.context_length == 8192
    assert info.version == "0.40.21"


def test_completion_request_round_trip():
    request = CompletionRequest(
        model="synthetic",
        messages=({"role": "system", "content": "answer"}, {"role": "user", "content": "hello"}),
        schema={"type": "object"},
        think=Think.LOW,
        max_tokens=512,
        temperature=0.2,
        timeout_s=10.0,
        allow_machines=("synthetic-1",),
        allow_models=("synthetic",),
    )
    assert request.messages == (
        {"role": "system", "content": "answer"},
        {"role": "user", "content": "hello"},
    )
    assert request.schema == {"type": "object"}
    assert request.think is Think.LOW
    assert request.max_tokens == 512
    assert request.temperature == 0.2
    assert request.timeout_s == 10.0
    assert request.allow_machines == ("synthetic-1",)
    assert request.allow_models == ("synthetic",)


def test_completion_result_round_trip():
    result = CompletionResult(
        text='{"answer": "yes"}',
        prompt_tokens=100,
        completion_tokens=7,
        thinking_chars=430,
        elapsed_ms=7300,
        served_by="synthetic-1",
        model="synthetic-q4",
        finish_reason="stop",
    )
    assert result.text == '{"answer": "yes"}'
    assert result.prompt_tokens == 100
    assert result.completion_tokens == 7
    assert result.thinking_chars == 430
    assert result.elapsed_ms == 7300
    assert result.served_by == "synthetic-1"
    assert result.model == "synthetic-q4"
    assert result.finish_reason == "stop"


def test_scheduler_dataclasses_round_trip():
    cell = ReadyCell(
        cell_id=7,
        run_id="run-1",
        priority=2,
        row_idx=3,
        position=1,
        models=("synthetic",),
        machine_ids=("synthetic-1", "synthetic-2"),
        est_tokens=1200,
        avoid=("synthetic-2",),
    )
    target = Target(
        host_id="host-1",
        machine_ids=("synthetic-1",),
        free_slots=2,
        in_flight=1,
        models=("synthetic",),
        context_length=8192,
        busy_model="synthetic",
    )
    assignment = Assignment(
        cell_id=7, host_id="host-1", model="synthetic", allow_machine_ids=("synthetic-1",)
    )
    assert (cell.cell_id, cell.priority, cell.row_idx, cell.position) == (7, 2, 3, 1)
    assert cell.est_tokens == 1200
    assert cell.avoid == ("synthetic-2",)
    assert target.free_slots == 2
    assert target.in_flight == 1
    assert target.busy_model == "synthetic"
    assert assignment.cell_id == 7
    assert assignment.host_id == "host-1"
    assert assignment.model == "synthetic"
    assert assignment.allow_machine_ids == ("synthetic-1",)


# --- ProviderError and the Provider protocol --------------------------------


def test_provider_error_carries_outcome_and_message():
    error = ProviderError(Outcome.TIMEOUT, "no reply within 300.0 seconds")
    assert isinstance(error, Exception)
    assert error.outcome is Outcome.TIMEOUT
    assert str(error) == "no reply within 300.0 seconds"
    assert error.args == ("no reply within 300.0 seconds",)


def test_provider_protocol_members():
    assert set(Provider.__protocol_attrs__) == {"probe", "complete"}  # type: ignore[attr-defined]


def test_provider_protocol_signatures():
    probe = inspect.signature(Provider.probe)
    assert list(probe.parameters) == ["self"]
    # list[MachineInfo] builds a fresh GenericAlias on every evaluation: compare, do not identity-check.
    assert probe.return_annotation == list[MachineInfo]
    complete = inspect.signature(Provider.complete)
    assert list(complete.parameters) == ["self", "request"]
    assert complete.parameters["request"].annotation is CompletionRequest
    assert complete.return_annotation is CompletionResult
    assert inspect.iscoroutinefunction(Provider.probe)
    assert inspect.iscoroutinefunction(Provider.complete)
