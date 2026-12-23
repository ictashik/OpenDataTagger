"""Shared contracts: enums, dataclasses and Protocols used across the v2 engine.

This module is DESIGN §8 (docs/v2/DESIGN.md) reproduced as written. It is frozen
after T10: changing a name, type or default here changes every layer at once.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class Think(StrEnum):
    OFF = "off"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AnswerType(StrEnum):
    BOOL = "bool"
    CATEGORY = "category"
    NUMBER = "number"
    TEXT = "text"
    JSON = "json"


class Outcome(StrEnum):
    OK = "ok"
    INVALID = "invalid"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"
    NO_CAPACITY = "no_capacity"
    NO_ELIGIBLE_MACHINE = "no_eligible_machine"
    BAD_REQUEST = "bad_request"
    SERVER_ERROR = "server_error"


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: str = ""
    default: str = "N/A"
    send_context: bool = False


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    prompt: str
    type: AnswerType = AnswerType.TEXT
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    json_schema: dict[str, Any] | None = None
    context: tuple[str, ...] | None = None
    condition: Condition | None = None
    explain: bool = True
    think: Think = Think.OFF
    max_tokens: int | None = None  # None: 1024 if think is off, else 8000
    temperature: float = 0.0
    extra: dict[str, Any] = field(
        default_factory=dict
    )  # kept for M4: image, retrieval, node position


@dataclass(frozen=True)
class RunSnapshot:
    columns: tuple[
        tuple[str, str, ColumnSpec], ...
    ]  # (column_id, column_version_id, spec), by position
    context_columns: tuple[str, ...] | None
    models: tuple[str, ...]  # tags the operator treats as the same model
    machine_ids: tuple[str, ...]  # allowed machines, resolved at start
    timeout_s: float = 300.0
    max_tries: int = 3
    prompt_format: int = 2


@dataclass(frozen=True)
class MachineInfo:
    name: str
    healthy: bool
    models: tuple[str, ...]
    slots: int
    context_length: int | None
    version: str | None


@dataclass(frozen=True)
class CompletionRequest:
    model: str
    messages: tuple[dict[str, str], ...]
    schema: dict[str, Any]
    think: Think
    max_tokens: int
    temperature: float
    timeout_s: float
    allow_machines: tuple[str, ...] | None = None  # machine names; used by router hosts
    allow_models: tuple[str, ...] | None = None
    images: tuple[str, ...] = ()  # data: URIs sent with the user message (§22)


@dataclass(frozen=True)
class CompletionResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    thinking_chars: int
    elapsed_ms: int
    served_by: str  # machine name
    model: str  # tag that actually answered
    finish_reason: str
    thinking: str = ""  # the reasoning, at most 16384 characters of it (§27)


class ProviderError(Exception):
    def __init__(self, outcome: Outcome, message: str) -> None:
        super().__init__(message)
        self.outcome = outcome


class Provider(Protocol):
    async def probe(self) -> list[MachineInfo]: ...
    async def complete(self, request: CompletionRequest) -> CompletionResult: ...


@dataclass(frozen=True)
class ReadyCell:
    cell_id: int
    run_id: str
    priority: int
    row_idx: int
    position: int
    models: tuple[str, ...]
    machine_ids: tuple[str, ...]
    est_tokens: int  # prompt characters / 3.5 + max_tokens
    avoid: tuple[str, ...] = ()  # machine ids that just failed this cell


@dataclass(frozen=True)
class Target:
    host_id: str
    machine_ids: tuple[str, ...]  # one for ollama; the allowed set for a router
    free_slots: int
    in_flight: int
    models: tuple[str, ...]
    context_length: int | None
    busy_model: str | None = None  # ollama only: model its in-flight work uses


@dataclass(frozen=True)
class Assignment:
    cell_id: int
    host_id: str
    model: str
    allow_machine_ids: tuple[str, ...]
