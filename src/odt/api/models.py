"""Request and response bodies of the HTTP API (DESIGN §11).

The web app's TypeScript types are generated from these (`make api-types`), so
every JSON route names one. Input and output models are separate classes: one
class used for both would appear twice in the OpenAPI document under generated
names. Output fields have no defaults, so they are required in the client types.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from odt.contracts import AnswerType, Think

RunStatus = Literal[
    "draft", "running", "paused", "waiting", "finished", "finished_with_errors", "stopped"
]
CellStatus = Literal["pending", "leased", "done", "skipped", "failed", "cancelled"]
MachineState = Literal["working", "idle", "drained", "down", "not_allowed"]
ReviewAction = Literal["accept", "edit", "reject"]
RowFilter = Literal["all", "failed", "blocked", "flagged"]
ExportFormat = Literal["csv", "xlsx", "jsonl"]
HostKind = Literal["ollama", "router", "sd"]
ProjectMode = Literal["text", "image"]
ConditionOp = Literal["==", "!=", "contains", "not_contains", "is_empty", "is_not_empty"]

#: The longest name of a project, column or host.
NAME_LIMIT = 200


class _Input(BaseModel):
    # A misspelt field is an error, not a setting silently left at its default.
    model_config = ConfigDict(extra="forbid")


# --- signing in -----------------------------------------------------------------


class LoginIn(_Input):
    token: str | None = Field(default=None, max_length=1000)
    code: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _one_of_them(self) -> LoginIn:
        if (self.token is None) == (self.code is None):
            raise ValueError("send either token or code")
        return self


class LoginOut(BaseModel):
    expires_at: str


class PairOut(BaseModel):
    code: str
    expires_at: str


# --- projects, data, columns ------------------------------------------------------


class ProjectIn(_Input):
    name: str = Field(min_length=1, max_length=NAME_LIMIT)
    mode: ProjectMode = "text"
    context_columns: list[str] | None = None
    allowed_machines: list[str] | None = None


class ProjectPatch(_Input):
    """A field left out stays as it is. ``null`` puts a list back to "every
    input column" or "every trusted machine"."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_LIMIT)
    context_columns: list[str] | None = None
    allowed_machines: list[str] | None = None


class DatasetOut(BaseModel):
    id: str
    filename: str
    columns: list[str]
    row_count: int
    sha256: str
    created_at: str


class RunRef(BaseModel):
    id: str
    number: int
    status: RunStatus
    wait_reason: str | None


class ProjectOut(BaseModel):
    id: str
    name: str
    mode: ProjectMode
    context_columns: list[str] | None
    allowed_machines: list[str] | None
    created_at: str
    updated_at: str
    dataset: DatasetOut | None
    column_count: int
    run_count: int
    latest_run: RunRef | None


class ProjectUsage(BaseModel):
    """Tokens in and out over all the project's runs."""

    project_id: str
    prompt_tokens: int | None
    completion_tokens: int | None


class RowOut(BaseModel):
    idx: int
    data: dict[str, str]


class RowsOut(BaseModel):
    total: int
    offset: int
    columns: list[str]
    rows: list[RowOut]


class ConditionIn(_Input):
    field: str = Field(min_length=1, max_length=NAME_LIMIT)
    op: ConditionOp
    value: str = ""
    default: str = "N/A"
    send_context: bool = False


class ConditionOut(BaseModel):
    field: str
    op: str
    value: str
    default: str
    send_context: bool


class ColumnSpecIn(_Input):
    name: str = Field(min_length=1, max_length=NAME_LIMIT)
    prompt: str = Field(min_length=1, max_length=100_000)
    type: AnswerType = AnswerType.TEXT
    options: list[str] = []
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)
    json_schema: dict[str, Any] | None = None
    context: list[str] | None = None
    condition: ConditionIn | None = None
    explain: bool = True
    think: Think = Think.OFF
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0, allow_inf_nan=False)
    extra: dict[str, Any] = {}


class ColumnIn(ColumnSpecIn):
    position: int | None = Field(default=None, ge=0)


class ColumnPatch(_Input):
    """Only the fields sent are changed. ``position`` counts the active columns
    from 0; ``archived`` removes a column from later runs."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_LIMIT)
    prompt: str | None = Field(default=None, min_length=1, max_length=100_000)
    type: AnswerType | None = None
    options: list[str] | None = None
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)
    json_schema: dict[str, Any] | None = None
    context: list[str] | None = None
    condition: ConditionIn | None = None
    explain: bool | None = None
    think: Think | None = None
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0, allow_inf_nan=False)
    extra: dict[str, Any] | None = None
    position: int | None = Field(default=None, ge=0)
    archived: bool | None = None


class ColumnSpec(BaseModel):
    name: str
    prompt: str
    type: AnswerType
    options: list[str]
    minimum: float | None
    maximum: float | None
    json_schema: dict[str, Any] | None
    context: list[str] | None
    condition: ConditionOut | None
    explain: bool
    think: Think
    max_tokens: int | None
    temperature: float
    extra: dict[str, Any]


class ColumnOut(BaseModel):
    id: str
    name: str
    position: int
    archived: bool
    version: int
    version_id: str
    spec: ColumnSpec


class Message(BaseModel):
    role: str
    content: str


class Prompt(BaseModel):
    """What a cell's request carries (§7): the messages and the answer schema."""

    model_config = ConfigDict(populate_by_name=True)

    messages: list[Message]
    answer_schema: dict[str, Any] = Field(alias="schema")


class PreviewIn(_Input):
    column_id: str
    row_idx: int = Field(ge=0)


class PreviewOut(Prompt):
    missing: list[str]
    """Earlier output columns the prompt needs that no run has answered for this
    row yet. The messages show each as ``‹name›``."""
    would_skip: bool | None
    """Whether the column's condition skips this row; None when it depends on a
    missing value."""


# --- runs and cells ---------------------------------------------------------------


class RunIn(_Input):
    models: list[str] = Field(default_factory=list, max_length=50)
    """The chat models. Empty only when every column makes images (§12)."""
    sample_rows: int | None = Field(default=None, ge=1)
    sample_mode: Literal["first", "random"] | None = None
    """Which rows the sample takes: ``first`` (the default) is rows 0…N-1,
    ``random`` is N of them drawn at random."""
    sample_seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    """For a random sample: an earlier run's seed, to take the same rows."""
    priority: int = Field(default=0, ge=-1000, le=1000)
    seeds_from: str | None = None
    """A run of this project whose image seeds are used again (§22)."""
    start_after: str | None = Field(default=None, max_length=50)
    """ISO-8601 with an offset (§24): nothing is leased for the run before it."""
    column_ids: list[str] | None = Field(default=None, max_length=1000)
    """The columns to run, None for all. Those they depend on come too (§6)."""


class MachineChoiceOut(BaseModel):
    """What one machine means for the run being previewed."""

    machine_id: str
    host_name: str
    name: str
    allowed: bool
    """The run may send it row data: trusted, and allowed by the project (I4)."""
    reason: str | None
    """Why it would take no work right now; None when it would."""
    label: str
    """``HOST/MACHINE``, as the CLI names machines."""


class ModelNeedOut(BaseModel):
    """One model a column needs, and who could answer with it now (§20)."""

    column: str
    role: str
    """What its answer is: ``answer``, ``escalation``, ``voter`` or ``verdict``."""
    models: list[str]
    """Tags treated as the same model."""
    machines: list[str]
    """``HOST/MACHINE`` of those that would take the call."""


class AddedColumnOut(BaseModel):
    """A column that runs although it was not chosen: chosen ones depend on it."""

    column_id: str
    column: str
    needed_by: list[str]
    """The columns of the run that depend on it directly."""


class RunPreviewOut(BaseModel):
    """What a run would do, before and without starting it."""

    project_id: str
    dataset_id: str
    columns: list[str]
    rows: int
    cells: int
    models: list[str]
    sample_rows: int | None
    priority: int
    machines: list[MachineChoiceOut]
    unprobed_hosts: list[str]
    """Hosts that have never answered a probe, so their machines are unknown."""
    wait_reason: str | None
    """Set when no machine would take work now."""
    needs: list[ModelNeedOut]
    """Every model each column needs, in column order."""
    added: list[AddedColumnOut]
    """What was added to the columns chosen (§6); none when all were."""


class RunCounts(BaseModel):
    total: int
    pending: int
    leased: int
    done: int
    skipped: int
    failed: int
    blocked: int
    cancelled: int


class MachineSummary(BaseModel):
    id: str
    name: str
    state: MachineState
    in_flight: int
    slots: int
    rate_per_min: float


class CutOffColumn(BaseModel):
    """A column's cells left without an answer, or flagged, because a reply was
    cut off at the token limit: raise max_tokens or lower thinking."""

    column: str
    cells: int


class RunSummary(BaseModel):
    id: str
    project_id: str
    project_name: str
    number: int
    status: RunStatus
    wait_reason: str | None
    counts: RunCounts
    needs_review: int
    cut_off: list[CutOffColumn]
    rate_per_min: float
    eta_seconds: int | None
    started_at: str | None
    finished_at: str | None
    machines: list[MachineSummary]
    last_seq: int
    """The newest change of the run's cells: ``events?since=`` it."""


class RunListItem(RunSummary):
    models: list[str]
    sample_rows: int | None
    sample_seed: int | None
    """The seed of a random sample; null for a full run or the first rows."""
    priority: int
    created_at: str


class RunColumn(BaseModel):
    id: str
    version_id: str
    spec: ColumnSpec


class RunColumnsOut(BaseModel):
    """What the run froze when it started (I2), whatever the project holds now."""

    inputs: list[str]
    """The input columns of the data the run reads."""
    outputs: list[RunColumn]


class RowIndexOut(BaseModel):
    total: int
    row_idx: list[int]


class CellReview(BaseModel):
    action: ReviewAction
    value: str | None


class CellView(BaseModel):
    id: int
    row_idx: int
    column_id: str
    status: CellStatus
    blocked: bool
    value: str | None
    effective_value: str | None
    explanation: str | None
    machine: str | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    elapsed_ms: int | None
    tries: int
    error: str | None
    seq: int
    flag: str | None
    review: CellReview | None


class Attempt(BaseModel):
    id: int
    host_id: str
    served_by: str | None
    model: str
    started_at: str
    elapsed_ms: int | None
    outcome: str
    error: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    thinking: str | None
    """The model's reasoning, at most 16384 characters of it (§27)."""
    thinking_chars: int | None
    """The characters the server sent, which may be more than ``thinking``."""


class Vote(BaseModel):
    """One valid answer the cell collected, and who gave it (§19)."""

    id: int
    role: str
    value: str
    explanation: str | None
    sure: bool | None
    machine: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    elapsed_ms: int
    created_at: str


class CellDetail(CellView):
    run_id: str
    attempts: list[Attempt]
    votes: list[Vote]
    prompt: Prompt | None
    sources: list[str]
    """The reference passages the answer was given with (§23)."""


class CellsEvent(BaseModel):
    """The data of an SSE ``cells`` event."""

    seq: int
    cells: list[CellView]


class RerunIn(_Input):
    same_seed: bool = False
    """An image cell: ask for the seed of the image it holds, not a new one."""


class CellsRerunIn(RerunIn):
    cell_ids: list[Annotated[int, Field(ge=1, le=2**63 - 1)]] = Field(
        min_length=1, max_length=10_000
    )


class CellRefused(BaseModel):
    cell_id: int
    detail: str


class CellsRerunOut(BaseModel):
    rerun: list[int]
    refused: list[CellRefused]


class ReviewIn(_Input):
    action: ReviewAction
    value: str | None = Field(default=None, max_length=1_000_000)


class StatusRun(BaseModel):
    id: str
    project_id: str
    project_name: str
    number: int
    status: RunStatus
    wait_reason: str | None
    counts: RunCounts
    needs_review: int
    rate_per_min: float
    eta_seconds: int | None
    finished_at: str | None
    machines_working: int
    attention: bool
    """The run waits, or has failed cells or cells to review."""


class StatusOut(BaseModel):
    engine_running: bool
    runs: list[StatusRun]


# --- hosts and machines -----------------------------------------------------------


class MachineOut(BaseModel):
    id: str
    host_id: str
    name: str
    trusted: bool
    drained: bool
    healthy: bool
    slots: int
    models: list[str]
    context_length: int | None
    version: str | None
    seen_at: str | None


class HostOut(BaseModel):
    id: str
    name: str
    kind: HostKind
    base_url: str
    max_concurrency: int
    enabled: bool
    created_at: str
    machines: list[MachineOut]


class HostIn(_Input):
    name: str = Field(min_length=1, max_length=NAME_LIMIT)
    kind: HostKind
    base_url: str = Field(min_length=1, max_length=2000)
    max_concurrency: int = Field(default=1, ge=1, le=256)


class HostPatch(_Input):
    base_url: str | None = Field(default=None, min_length=1, max_length=2000)
    max_concurrency: int | None = Field(default=None, ge=1, le=256)
    enabled: bool | None = None


class ProbeOut(BaseModel):
    ok: bool
    error: str | None
    host: HostOut


class WindowIn(_Input):
    """One span of the server's day in which a machine takes new work (§24)."""

    days: list[int] | None = None
    """The days it begins on, Monday = 0; left out or null: every day."""
    start: str = Field(alias="from", max_length=5)
    end: str = Field(alias="to", max_length=5)
    """Earlier than ``from``: the window crosses midnight."""


class MachinePatch(_Input):
    trusted: bool | None = None
    drained: bool | None = None
    hours: list[WindowIn] | None = Field(default=None, max_length=50)
    """Sent as ``null``: any time. Left out: as it is."""
